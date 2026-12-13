"""Fable 점검(여러 대상 수정분)에서 나온 문제들이 다시 생기지 않는지 확인한다."""
import json

import pytest

from a360kit.runner import execute

from a360studio import author, codegen, recording
from a360studio.browser import Session
from a360studio.engine import Engine
from a360studio.session import clean_targets

from test_desktop_studio import ACC_PATH, eng, sites  # noqa: F401  (fixture)


def test_targets_that_would_collide_are_refused():
    with pytest.raises(ValueError, match="겹칩니다"):  # 코드에서 변수 이름이 같아지는 이름
        clean_targets([{"kind": "web", "name": "A-B", "url": "http://a"}, {"kind": "web", "name": "A_B", "url": "http://b"}])
    with pytest.raises(ValueError, match="두 번"):  # 같은 프로그램 두 번
        clean_targets([{"kind": "desktop", "name": "X", "path": r"C:\a\excel.exe"},
                       {"kind": "desktop", "name": "Y", "path": r"D:\b\EXCEL.EXE"}])
    with pytest.raises(ValueError, match="사이트 추가"):  # 브라우저를 프로그램으로 넣으면 스튜디오 창까지 녹화된다
        clean_targets([{"kind": "desktop", "name": "B", "path": r"C:\Program Files\Microsoft\Edge\msedge.exe"}])


def test_closing_one_tab_keeps_the_other_site_alive(sites):
    s = Session(sites[0] + "/index.html", headless=True, name="A")
    try:
        s.open_tab("B", sites[1] + "/index.html")
        s.tabs["B"].close()
        assert not s.closed and s.alive("A") and not s.alive("B")
        assert s.page is s.tabs["A"]  # 남은 탭으로 옮겨서 계속 녹화한다
    finally:
        s.close()


def test_confirm_dialog_is_accepted_and_popup_actions_are_dropped(sites):
    s = Session(sites[0] + "/index.html", headless=True, name="A")
    try:
        got = s.page.evaluate("confirm('저장하시겠습니까?')")
        s.pump(200)
        assert got is True  # 그냥 두면 Playwright가 '취소'로 닫는다
        assert [e["message"] for e in s.events if e["kind"] == "dialog"] == ["저장하시겠습니까?"]
        with s.context.expect_page() as info:
            s.page.evaluate("window.open(location.href)")
        pop = info.value
        pop.wait_for_load_state()
        pop.fill("#user-name", "x")
        s.pump(300)
        assert not [e for e in s.events if e.get("kind") == "input"]  # 새 창 안의 조작은 섞이지 않는다
        assert any(e["kind"] == "popup" for e in s.events)
    finally:
        s.close()


def test_late_navigation_goes_to_its_own_target_and_query_is_not_kept():
    el = lambda i: {"tag": "button", "id": i, "css": "#" + i, "text": i}  # noqa: E731
    evs = [{"kind": "nav", "url": "http://a/", "target": "A", "t": 0}, {"kind": "nav", "url": "http://b/", "target": "B", "t": 0},
           {"kind": "click", "el": el("go"), "url": "http://a/", "target": "A", "t": 1000},
           {"kind": "click", "el": el("x"), "url": "http://b/", "target": "B", "t": 1500},
           {"kind": "nav", "url": "http://a/result?id=77&name=kim", "target": "A", "t": 2500},
           {"kind": "dialog", "message": "저장했습니다", "target": "A", "t": 2600}]
    targets = [{"kind": "web", "name": "A", "url": "http://a/"}, {"kind": "web", "name": "B", "url": "http://b/"}]
    b = recording.build(evs, None, targets)
    assert [a["do"] for a in b.actions] == ["click", "click"] and b.actions[0]["url_after"].startswith("http://a/result")
    code, _, _ = codegen.render(b, mode="record", task_name="t", targets=targets)
    assert "goto(" not in code and "expect(url='/result')" in code and "id=77" not in code
    assert "알림/확인 창" in code
    assert "kim" not in author.draft_prompt("", b, code, "A", targets)
    # 들어온 순서가 뒤섞여도 시각 순서로 다시 놓는다
    mixed = [evs[0], evs[1], evs[3], evs[2], evs[4]]
    assert [e.get("t") for e in Engine._by_time(mixed)] == [0, 0, 1000, 1500, 2500]


def test_plan_runs_on_the_target_it_was_made_for(eng, sites, tmp_path):
    eng.submit("start", {"name": "t", "mode": "guide", "out": str(tmp_path / "task"), "targets": [
        {"kind": "web", "name": "A", "url": sites[0] + "/index.html"}, {"kind": "web", "name": "B", "url": sites[1] + "/index.html"}]})
    eng.wait_idle()
    eng.submit("use_target", {"name": "A"}); eng.wait_idle()
    eng.submit("elements")
    els = eng.wait_idle()["elements"]
    user = next(e for e in els if "Username" in e["text"])
    eng.submit("direct", {"do": "fill", "el": user["idx"], "value": "kim"})
    assert eng.wait_idle()["phase"] == "planned"
    eng.submit("use_target", {"name": "B"})  # 계획을 본 뒤에는 대상을 못 바꾼다
    st = eng.wait_idle()
    assert "먼저 끝낸 뒤" in (st["error"] or "") and next(t["name"] for t in st["targets"] if t["active"]) == "A"
    # 그래도 바뀌었다면(엔진 밖에서) 실행은 계획을 세운 대상에서 한다
    eng.call(lambda e: e.session.use("B"))
    eng.submit("run_plan", {}); eng.wait_idle()
    vals = eng.call(lambda e: (e.session.web.tabs["A"].input_value("#user-name"), e.session.web.tabs["B"].input_value("#user-name")))
    assert vals == ("kim", "")
    eng.submit("confirm", {"ok": True}); eng.wait_idle()
    assert eng.call(lambda e: [ev["target"] for ev in e.work.kept_events() if ev.get("kind") == "input"]) == ["A"]


def test_secret_value_on_plain_field_is_not_stored(eng, sites, tmp_path):
    eng.submit("start", {"name": "t", "mode": "guide", "out": str(tmp_path / "task"),
                         "targets": [{"kind": "web", "name": "A", "url": sites[0] + "/index.html"}]})
    eng.wait_idle()
    eng.submit("elements")
    user = next(e for e in eng.wait_idle()["elements"] if "Username" in e["text"])
    eng.submit("direct", {"do": "fill", "el": user["idx"], "secret": True}); eng.wait_idle()
    eng.submit("run_plan", {"values": {"0": "900101-1234567"}}); eng.wait_idle()
    eng.submit("confirm", {"ok": True}); eng.wait_idle()
    eng.submit("save"); eng.wait_idle()
    task = tmp_path / "task"
    blob = "".join((task / n).read_text(encoding="utf-8") for n in ("main.py", "input.sample.json", "recording.json"))
    assert "900101" not in blob and "ctx.secret('A').password" in blob


def test_kit_fill_error_hides_value_and_waits_for_slow_elements(sites, tmp_path):
    task = tmp_path / "t"
    task.mkdir()
    (task / "selectors.json").write_text(json.dumps({
        "A.login.pw": {"candidates": [{"type": "css", "value": "#password"}]},
        "A.login.late": {"candidates": [{"type": "css", "value": "#nope"}, {"type": "css", "value": "#late"}]}}), encoding="utf-8")
    (task / "main.py").write_text(f'''from pathlib import Path
from a360kit import step, task, web
from a360kit.selectors import FileSelectorProvider

@task
def run(ctx, inputs):
    page = web.open(ctx, {sites[0] + "/index.html"!r}, selectors=FileSelectorProvider(Path(__file__).with_name("selectors.json")))
    with step("확인 창"):
        ok = page.evaluate("confirm('저장?')")
    with step("늦게 뜨는 요소"):
        page.evaluate("setTimeout(() => {{ const b = document.createElement('button'); b.id = 'late'; b.textContent = 'L'; document.body.appendChild(b); }}, 2500)")
        seen_before = page.exists("A.login.late", timeout_ms=300)
        page.click("A.login.late")
    with step("못 넣는 칸"):
        page.evaluate("document.querySelector('#password').readOnly = true")
        page.fill("A.login.pw", ctx.secret("A").password, timeout_ms=3000, timeout=1500)
    return {{"ok": ok, "seen_before": seen_before}}
''', encoding="utf-8")
    (task / "in.json").write_text(json.dumps({"inputs": {}, "secrets": {"A": {"user": "kim", "password": "Zx9!secretpw"}},
                                              "artifacts_dir": str(tmp_path / "art")}), encoding="utf-8")
    execute(task / "main.py", task / "in.json", task / "out.json")
    out_text = (task / "out.json").read_text(encoding="utf-8")
    out = json.loads(out_text)
    assert [s["status"] for s in out["steps"]] == ["success", "success", "failed"], out["error"]
    assert out["error"]["step"] == "못 넣는 칸" and "Zx9!secretpw" not in out_text
    assert "Zx9!secretpw" not in (tmp_path / "art" / "run.log.jsonl").read_text(encoding="utf-8")
