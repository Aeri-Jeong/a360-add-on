"""Recorder 캡처 -> 셀렉터 저장소 키와 자동 복구 지문 (공개 샘플: A360-MCP 레포의 캡처 조각)."""
import json
import re
from pathlib import Path

from a360convert.generate import convert_bot, convert_file

FIX = Path(__file__).parent / "fixtures" / "recorder"
KEY_RE = re.compile(r"^[A-Za-z][\w-]*\.[\w-]+\.[\w-]+$")  # selector_api.store.KEY_RE 와 같은 규칙


def _bot(name):
    return {"nodes": json.loads((FIX / name).read_text(encoding="utf-8"))["sample"], "variables": []}


def test_web_capture_keys_and_fingerprint(tmp_path):
    src = tmp_path / "web.json"
    src.write_text(json.dumps(_bot("a360mcp_recorder_web_fragment.json")), encoding="utf-8")
    convert_file(src, tmp_path / "out", system="ACME")
    sel = json.loads((tmp_path / "out" / "selectors.json").read_text(encoding="utf-8"))
    assert list(sel)[:2] == ["ACME.login.email", "ACME.login.password"]
    assert all(KEY_RE.match(k) for k in sel)
    email = sel["ACME.login.email"]
    assert {"type": "css", "value": "#email"} in email["candidates"]
    assert {"type": "xpath", "value": "//input[@id='email']"} in email["candidates"]
    fp = email["fingerprint"]
    assert fp["tag"] == "input" and fp["name"] == "email" and fp["role"] == "textbox" and fp["type"] == "email"
    main = (tmp_path / "out" / "main.py").read_text(encoding="utf-8")
    assert "page.fill('ACME.login.email'" in main and "page.click('ACME.login." in main


def test_fingerprint_is_usable_by_healing():
    healing = __import__("pytest").importorskip("a360kit.healing")
    _, _, targets = convert_bot(_bot("a360mcp_recorder_web_fragment.json"), system="ACME")
    fp = targets[0]["fingerprint"]
    # id가 바뀐 같은 입력칸과, 다른 입력칸이 있는 화면
    screen = [{"idx": 0, "tag": "input", "type": "email", "role": "textbox", "name": "email", "id": "em_v2"},
              {"idx": 1, "tag": "input", "type": "password", "role": "textbox", "name": "password", "id": "pw"}]
    res = healing.decide(fp, screen)
    assert res.healed and res.selector.endswith('"0"]')


def test_desktop_capture_uses_uia_and_window_as_screen():
    _, report, targets = convert_bot(_bot("a360mcp_recorder_desktop_fragment.json"), system="ACME")
    first = targets[0]
    assert first["key"] == "ACME.System_Credentials.textBox1"
    assert json.loads(first["candidates"][0]["value"]) == {"auto_id": "textBox1"}
    assert all(c["type"] == "uia" for t in targets for c in t["candidates"])
    assert report["syntax_ok"]


def test_system_name_guessed_with_warning():
    _, report, targets = convert_bot(_bot("a360mcp_recorder_web_fragment.json"))
    assert targets[0]["key"].startswith("acme-test.login.")
    assert any("--system" in w for w in report["warnings"])
