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


def test_step_attempts_retry_skip_and_next_item(tmp_path, monkeypatch):
    """실패하면 다시 시도, 그래도 안 되면 건너뛰기 / 다음 건으로. 업무 오류는 다시 시도하지 않는다."""
    monkeypatch.setenv("A360KIT_RETRY_WAIT_S", "0")
    script = _write(tmp_path / "main.py", """
from a360kit import BusinessError, SkipItem, data, step, task

@task
def run(ctx, inputs):
    calls = {"flaky": 0, "biz": 0}
    for attempt in step.attempts("1. 가끔 실패", retries=2, on_fail="stop"):
        with attempt:
            calls["flaky"] += 1
            if calls["flaky"] < 3:
                raise RuntimeError("일시 오류")
    for attempt in step.attempts("2. 늘 실패", retries=1, on_fail="skip"):
        with attempt:
            raise RuntimeError("안 됨")
    skipped = []
    for n in (1, 2, 3):
        try:
            for attempt in step.attempts(f"3. 건마다 (줄 {n})", retries=3, on_fail="next"):
                with attempt:
                    calls["biz"] += 1
                    if n == 2:
                        raise BusinessError("조회 결과 없음")
        except SkipItem:
            skipped.append(n)
    return {"calls": calls, "skipped": skipped, "num": data.number("1,250,000원")}
""")
    out = tmp_path / "out.json"
    assert execute(script, _input(tmp_path), out) == EXIT_OK
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["result"] == {"calls": {"flaky": 3, "biz": 3}, "skipped": [2], "num": 1250000.0}
    got = [(s["name"], s["status"]) for s in res["steps"]]
    assert got == [("1. 가끔 실패", "failed"), ("1. 가끔 실패 (다시 시도 1)", "failed"), ("1. 가끔 실패 (다시 시도 2)", "success"),
                   ("2. 늘 실패", "failed"), ("2. 늘 실패 (다시 시도 1)", "skipped"),
                   ("3. 건마다 (줄 1)", "success"), ("3. 건마다 (줄 2)", "skipped"), ("3. 건마다 (줄 3)", "success")]


def test_data_latest_picks_newest_matching_file(tmp_path):
    """파일 이름에 *가 있으면 이름이 맞는 가장 최근 파일을 읽는다."""
    import os

    import pytest

    from a360kit import data

    for i, name in enumerate(["거래처_20261212.csv", "거래처_20261214.csv", "거래처_20261213.csv", "다른_20261215.csv", "~$거래처_x.csv"]):
        f = tmp_path / name
        f.write_text(f"이름\n{name}\n", encoding="utf-8-sig")
        os.utime(f, (1_800_000_000 + i * 100, 1_800_000_000 + i * 100))
    os.utime(tmp_path / "거래처_20261214.csv", (1_900_000_000, 1_900_000_000))
    assert data.latest(tmp_path / "거래처_*.csv").name == "거래처_20261214.csv"
    assert data.read_rows(str(tmp_path / "거래처_*.CSV")) == [{"이름": "거래처_20261214.csv"}]
    assert data.headers(tmp_path / "거래처_2026121?.csv") == ["이름"]
    assert data.latest(tmp_path / "거래처_20261212.csv").name == "거래처_20261212.csv"  # *가 없으면 그대로
    with pytest.raises(FileNotFoundError, match="이름이 맞는 파일이 없습니다"):
        data.latest(tmp_path / "없음_*.csv")


def test_avi_writer_keeps_timing_and_last_frame_per_slot(tmp_path):
    """TEST 영상: JPEG 그림을 고정 속도 AVI로 쓴다. 그림이 없던 동안은 빈 조각, 같은 칸에는 마지막 그림."""
    import struct

    from a360kit.video import AviWriter

    def jpeg(tag: bytes) -> bytes:  # 크기 정보(SOF0)만 있는 가짜 JPEG. 64x48
        return b"\xff\xd8\xff\xc0\x00\x11\x08" + struct.pack(">HH", 48, 64) + b"\x03" + b"\0" * 9 + tag + b"\xff\xd9"

    w = AviWriter(tmp_path / "a.avi", fps=5)
    assert not w.close()  # 그림이 없으면 파일도 없다
    w.add(jpeg(b"A"), 100.0)
    w.add(jpeg(b"B"), 100.05)   # 같은 칸: B가 남는다
    w.add(jpeg(b"C"), 101.0)    # 1초 뒤: 사이 4칸은 빈 조각
    assert w.close(101.5)
    raw = (tmp_path / "a.avi").read_bytes()
    assert raw[:4] == b"RIFF" and raw[8:12] == b"AVI " and struct.unpack("<I", raw[4:8])[0] == len(raw) - 8
    assert struct.unpack("<I", raw[48:52])[0] == 8 and struct.unpack("<II", raw[64:72]) == (64, 48)  # 칸 수, 크기
    sizes = [n for n, in struct.iter_unpack("<I", b"".join(raw[i + 12:i + 16] for i in range(raw.index(b"idx1") + 8, len(raw), 16)))]
    assert [bool(n) for n in sizes] == [True, False, False, False, False, True, False, False]
    assert b"B\xff\xd9" in raw and b"A\xff\xd9" not in raw
