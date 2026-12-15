"""실패 진단 TEST. 진짜 실패 실행을 만들고, 가짜 사내 LLM(OpenAI 호환 서버)으로 끝까지 돌려 본다."""
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from a360kit import diagnose
from a360kit.llm import LLMClient
from a360kit.runner import execute

from test_healing import V2

TASK = '''from a360kit import task, step, web
from a360kit.selectors import FileSelectorProvider


@task
def run(ctx, inputs):
    page = web.open(ctx, inputs["url"], selectors=FileSelectorProvider("selectors.json"), trace=False)
    with step("로그인"):
        page.locate("ERP.login.user_id", timeout_ms=600).fill("kim")
        page.click("#btn_77")
    return {"title": page.raw.title()}
'''


@pytest.fixture()
def failed_run(tmp_path, monkeypatch):
    pytest.importorskip("playwright.sync_api")
    monkeypatch.setenv("A360KIT_HEADLESS", "1")
    src, run = tmp_path / "src", tmp_path / "runs" / "r1"
    src.mkdir()
    run.mkdir(parents=True)
    (src / "main.py").write_text(TASK, encoding="utf-8")
    # 개편 전 셀렉터만 있고 지문이 없어 자동 복구도 안 되는 상태
    (src / "selectors.json").write_text(json.dumps(
        {"ERP.login.user_id": {"candidates": [{"type": "css", "value": "#userId"}]}}), encoding="utf-8")
    page = tmp_path / "v2.html"
    page.write_text(V2.replace("</body>", "<p>문의: kim@example.com 010-1234-5678</p></body>"), encoding="utf-8")
    (run / "input.json").write_text(json.dumps({"run_id": "r1", "task": "rpa/login", "inputs": {"url": page.as_uri()},
                                                "artifacts_dir": str(run / "artifacts")}), encoding="utf-8")
    monkeypatch.chdir(src)
    assert execute(src / "main.py", run / "input.json", run / "output.json") == 1
    return src, run


def test_bundle_and_rules(failed_run):
    src, run = failed_run
    b = diagnose.build_bundle(run, src)
    assert b["error"]["type"] == "LookupError" and b["error"]["step"] == "로그인"
    assert b["error"]["file"] == "main.py" and ">>   9:" in b["code_excerpt"]
    assert "ERP.login.user_id" in b["selectors"]
    els = b["failure_screen"]["elements"]
    assert {"tag": "input", "id": "ipt_0931", "name": "userId", "type": "text"} in els
    assert any(e.get("text") == "로그인" and e["tag"] == "button" for e in els)
    assert diagnose.rule_based(b)["category"] == "selector"
    assert "kim@example.com" not in json.dumps(b, ensure_ascii=False)


def test_redact():
    t = diagnose.redact('주민 900101-1234567, 카드 1234-5678-9012-3456, password="hunter2", a.b@corp.co.kr, 010-1234-5678')
    for leaked in ("900101-1234567", "9012-3456", "hunter2", "a.b@corp.co.kr", "010-1234-5678"):
        assert leaked not in t


class _FakeLLM(BaseHTTPRequestHandler):
    answer: dict = {}
    seen: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append(body)
        data = json.dumps({"choices": [{"message": {"content": json.dumps(type(self).answer, ensure_ascii=False)}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture()
def llm(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeLLM)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _FakeLLM.seen = []
    yield LLMClient(f"http://127.0.0.1:{srv.server_address[1]}/v1", "internal-chat")
    srv.shutdown()
    srv.server_close()


def test_full_diagnosis_with_llm(failed_run, llm):
    src, run = failed_run
    _FakeLLM.answer = {
        "category": "selector", "summary": "아이디 입력칸의 id가 바뀜", "root_cause": "#userId가 #ipt_0931로 바뀜",
        "confidence": 0.9, "fix_type": "selector",
        "code_edits": [
            {"file": "main.py", "old": 'page.click("#btn_77")', "new": 'page.click("ERP.login.submit")'},
            {"file": "../outside.py", "old": "x", "new": "y"},                       # 소스 밖: 버려야 함
            {"file": "main.py", "old": "없는 문장", "new": "y"},                       # 원문 불일치: 버려야 함
        ],
        "selector_proposals": [
            {"key": "ERP.login.user_id", "candidates": [{"type": "css", "value": "input[name='userId']"}]},
            {"key": "bad key", "candidates": [{"type": "css", "value": "x"}]},
        ],
        "verification": "개편된 화면에서 로그인 단계 재실행"}
    res = diagnose.diagnose(run, src, llm)
    d = res["diagnosis"]
    assert d["category"] == "selector" and len(d["code_edits"]) == 1 and len(d["rejected"]) == 3
    out = Path(res["dir"])
    assert json.loads((out / "selector_proposals.json").read_text(encoding="utf-8")) == {
        "ERP.login.user_id": {"candidates": [{"type": "css", "value": "input[name='userId']"}], "fingerprint": {}}}
    # 패치는 git이 실제로 적용할 수 있어야 하고, 도구는 소스를 건드리지 않아야 한다
    assert 'page.click("#btn_77")' in (src / "main.py").read_text(encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=src, check=True)
    subprocess.run(["git", "apply", "--check", str(out / "fix.patch")], cwd=src, check=True)
    assert "ERP.login.submit" in (out / "fix.patch").read_text(encoding="utf-8")
    assert "버린 수정안" in (out / "diagnosis.md").read_text(encoding="utf-8")
    sent = json.dumps(_FakeLLM.seen[0], ensure_ascii=False)
    assert "ipt_0931" in sent and "kim@example.com" not in sent and "010-1234-5678" not in sent


def test_no_llm_mode_and_business_error(failed_run, llm):
    src, run = failed_run
    res = diagnose.diagnose(run, src, None)
    assert res["diagnosis"] is None and (Path(res["dir"]) / "prompt.txt").is_file()
    # 업무 규칙 중단은 LLM을 부르지 않는다
    out = json.loads((run / "output.json").read_text(encoding="utf-8"))
    out["error"]["kind"] = "business"
    (run / "output.json").write_text(json.dumps(out), encoding="utf-8")
    res = diagnose.diagnose(run, src, llm)
    assert res["hint"]["category"] == "business" and res["diagnosis"] is None and _FakeLLM.seen == []
