import json
from pathlib import Path

from a360kit.runner import EXIT_CONTRACT_ERROR, EXIT_OK, EXIT_TASK_ERROR, execute


def _write(p: Path, text: str) -> Path:
    p.write_text(text, encoding="utf-8")
    return p


def _input(tmp: Path, **extra) -> Path:
    data = {"run_id": "t1", "task": "demo", "inputs": {"n": 3},
            "secrets": {"ERP": {"user": "u1", "password": "pw"}},
            "artifacts_dir": str(tmp / "art")}
    data.update(extra)
    return _write(tmp / "in.json", json.dumps(data))


def test_success(tmp_path):
    script = _write(tmp_path / "main.py", """
from a360kit import task, step

@task
def run(ctx, inputs):
    with step("계산"):
        total = inputs["n"] * 2
    return {"total": total, "user": ctx.secret("ERP").user}
""")
    out = tmp_path / "out.json"
    assert execute(script, _input(tmp_path), out) == EXIT_OK
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["status"] == "success"
    assert res["result"] == {"total": 6, "user": "u1"}
    assert res["steps"][0]["name"] == "계산" and res["steps"][0]["status"] == "success"


def test_failure_records_step_line_and_artifacts(tmp_path):
    script = _write(tmp_path / "main.py", """
from a360kit import task, step

def snap(ctx, step_name):
    p = ctx.artifact_path("snap.txt")
    p.write_text(step_name, encoding="utf-8")
    return [p]

@task
def run(ctx, inputs):
    ctx.add_capturer(snap)
    with step("로그인"):
        pass
    with step("조회"):
        raise RuntimeError("검색 버튼 없음")
""")
    out = tmp_path / "out.json"
    assert execute(script, _input(tmp_path), out) == EXIT_TASK_ERROR
    res = json.loads(out.read_text(encoding="utf-8"))
    err = res["error"]
    assert err["kind"] == "task" and err["step"] == "조회"
    assert err["line"] == 15 and err["file"].endswith("main.py")
    assert any(a.endswith("snap.txt") for a in res["artifacts"])
    assert (tmp_path / "art" / "snap.txt").read_text(encoding="utf-8") == "조회"
    assert [s["status"] for s in res["steps"]] == ["success", "failed"]


def test_business_error(tmp_path):
    script = _write(tmp_path / "main.py", """
from a360kit import task, BusinessError

@task
def run(ctx, inputs):
    raise BusinessError("조회 결과 없음", code="NO_DATA")
""")
    out = tmp_path / "out.json"
    assert execute(script, _input(tmp_path), out) == EXIT_TASK_ERROR
    err = json.loads(out.read_text(encoding="utf-8"))["error"]
    assert err["kind"] == "business" and err["code"] == "NO_DATA"


def test_contract_errors(tmp_path):
    out = tmp_path / "out.json"
    assert execute(tmp_path / "missing.py", _input(tmp_path), out) == EXIT_CONTRACT_ERROR
    script = _write(tmp_path / "two.py", """
from a360kit import task
@task
def a(ctx, i): pass
@task
def b(ctx, i): pass
""")
    assert execute(script, _input(tmp_path), out) == EXIT_CONTRACT_ERROR
    assert json.loads(out.read_text(encoding="utf-8"))["error"]["kind"] == "contract"


def test_secret_not_in_repr(tmp_path):
    script = _write(tmp_path / "main.py", """
from a360kit import task
@task
def run(ctx, inputs):
    return {"r": repr(ctx.secret("ERP"))}
""")
    out = tmp_path / "out.json"
    execute(script, _input(tmp_path), out)
    assert "pw" not in json.loads(out.read_text(encoding="utf-8"))["result"]["r"]
