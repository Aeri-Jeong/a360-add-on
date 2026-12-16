"""끝까지 자동화에 필요한 기능: 값 읽기와 옮기기, 제출 직전 멈춤, 값의 출처, 엑셀 줄 반복과 조건,
과제 다시 열기와 단계 고치기, 파일 내려받기/올리기, 새 창, iframe, 실패 화면, 허용 주소."""
import functools
import http.server
import importlib.util
import json
import threading
from pathlib import Path

import pytest

from a360kit.runner import execute

from a360studio import author
from a360studio.engine import Engine
from a360studio.server import make_server

PAGES = {
    "erp.html": """<html><meta charset="utf-8"><title>ERP 조회</title><body>
<h1>조회</h1>
<table id="t"><tr><th>문서</th><th>금액</th></tr><tr><td id="doc">INV-0042</td><td id="amt">15,000</td></tr><tr><td>INV-0043</td><td>700</td></tr></table>
<a id="dl" href="report.csv" download="report.csv">내려받기</a>
<a id="pop" href="pop.html" target="_blank">상세 새 창</a>
<input type="file" id="up"><span id="upname"></span>
<iframe src="frame.html" width="300" height="80"></iframe>
<script>document.getElementById('up').addEventListener('change', e => { document.getElementById('upname').textContent = e.target.files[0].name; });</script>
</body></html>""",
    "frame.html": """<html><meta charset="utf-8"><body><input id="memo" placeholder="메모"><span id="echo"></span>
<script>document.getElementById('memo').addEventListener('input', e => { document.getElementById('echo').textContent = e.target.value; });</script></body></html>""",
    "pop.html": """<html><meta charset="utf-8"><title>상세</title><body><button id="ok" onclick="document.title='확인됨'">확인</button></body></html>""",
    "report.csv": "a,b\n1,2\n",
    "form.html": """<html><meta charset="utf-8"><title>전표 입력</title><body>
<input id="vendor" placeholder="거래처"><input id="amount" placeholder="금액"><select id="kind"><option>지출</option><option>수입</option></select>
<button id="save" onclick="add()">저장</button><div id="msg"></div><ul id="log"></ul>
<script>function add(){ const li=document.createElement('li'); li.textContent=[vendor.value,amount.value,kind.value].join('|'); log.appendChild(li); msg.textContent='저장되었습니다 '+log.children.length; }</script>
</body></html>""",
}


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "www"
    root.mkdir()
    for name, body in PAGES.items():
        (root / name).write_text(body, encoding="utf-8")
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    h.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def eng(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("A360KIT_HEADLESS", "1")
    e = Engine(headless=True, brain_factory=lambda: None)
    yield e
    e.stop()


def _el(eng, text):
    eng.submit("elements")
    st = eng.wait_idle()
    els = st["elements"]
    hit = next((e for e in els if text in e["text"]), None)
    assert hit is not None, (text, [e["text"] for e in els], st["error"], st["notes"][-2:], st["targets"])
    return hit["idx"]


def _step(eng, body, name, values=None):
    eng.submit("direct", body)
    assert eng.wait_idle()["phase"] == "planned", eng.snapshot()["notes"][-1]
    eng.submit("run_plan", {"values": values or {}})
    st = eng.wait_idle()
    assert st["phase"] == "executed", st["notes"][-1]
    eng.submit("confirm", {"ok": True, "name": name})
    return eng.wait_idle()


def _run(task, tmp_path, inputs=None):
    sample = json.loads((task / "input.sample.json").read_text(encoding="utf-8"))
    sample["inputs"].update(inputs or {})
    sample["artifacts_dir"] = str(tmp_path / "art")
    (tmp_path / "in.json").write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")
    execute(task / "main.py", tmp_path / "in.json", tmp_path / "out.json")
    return json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))


def test_read_on_one_site_and_type_into_another_then_loop_and_reopen(eng, site, tmp_path):
    task = tmp_path / "task"
    eng.submit("start", {"name": "전표", "mode": "guide", "out": str(task), "targets": [
        {"kind": "web", "name": "ERP", "url": site + "/erp.html"}, {"kind": "web", "name": "ACC", "url": site + "/form.html"}]})
    eng.wait_idle()
    eng.submit("use_target", {"name": "ERP"}); eng.wait_idle()
    st = _step(eng, {"do": "read", "el": _el(eng, "15,000"), "name": "금액"}, "금액 읽기")
    assert any("읽은 값 '금액': '15,000'" in n["text"] for n in st["notes"])  # 읽은 값은 화면에만 보여 준다
    eng.submit("use_target", {"name": "ACC"}); eng.wait_idle()
    _step(eng, {"do": "fill", "el": _el(eng, "거래처"), "value": "한빛상사"}, "전표 입력")
    _step(eng, {"do": "fill", "el": _el(eng, "금액"), "value": "{{var:금액}}"}, "전표 입력")  # 읽어 둔 값을 넣는다
    _step(eng, {"do": "click", "el": _el(eng, "저장")}, "전표 입력")
    assert eng.call(lambda e: e.session.web.tabs["ACC"].inner_text("#log")) == "한빛상사|15000|지출".replace("15000", "15,000")
    st = eng.snapshot()
    assert [s["name"] for s in st["steps"]] == ["금액 읽기", "전표 입력"]
    eng.submit("save")
    res = eng.wait_idle()["result"]
    code = res["files"]["main.py"]
    assert "values['금액'] = page_erp.text('ERP.erp.amt')" in code and "page_acc.fill('ACC.form.amount', values['금액'])" in code
    assert 'return {"status": "done", **values}' in code and "critical=True" in code
    blob = "".join((task / n).read_text(encoding="utf-8") for n in ("main.py", "recording.json", "input.sample.json"))
    assert "15,000" not in blob  # 읽은 값 자체는 어디에도 남기지 않는다
    assert res["vars"] == ["금액"] and res["groups"] == ["금액 읽기", "전표 입력"]

    # TEST 실행: 저장(되돌릴 수 없는 버튼) 직전에 멈춘다. 체크를 켜면 끝까지 간다
    eng.submit("test", {"inputs": {"vendor": "한빛상사"}})
    t = eng.wait_idle(180)["test"]
    assert t["ok"] and t["stopped"] and t["stopped_at"] == "2. 전표 입력" and not t["can_repair"]
    video = task / "TEST_영상.avi"
    assert not t["videos"] and not video.exists()  # 제출 직전에 멈춘 TEST는 영상을 남기지 않는다
    eng.submit("test", {"inputs": {"vendor": "한빛상사"}, "real": True})
    t = eng.wait_idle(180)["test"]
    assert t["ok"] and not t["stopped"] and t["result"]["금액"] == "15,000"
    assert t["videos"] == ["TEST_영상.avi"] and video.stat().st_size > 0  # 끝까지 성공한 TEST만 과제 폴더에 영상이 남는다
    assert not (task / ".studio" / "video").exists()

    # 과제 설명서: 단계, 필요한 값이 쉬운 말로 적힌다. 만들 때 넣은 값과 읽은 값은 적지 않는다
    doc = (task / "과제_설명서.md").read_text(encoding="utf-8")
    assert "### 2. 전표 입력" in doc and "읽은 값 `금액`" in doc and "되돌릴 수 없는 버튼" in doc and "입력 값 `vendor`" in doc
    assert "한빛상사" not in doc and "15,000" not in doc

    # 성공 기준: 맨 끝에서 확인한다. 안 맞으면 실패로 끝나고 영상도 지운다
    eng.submit("set_plan", {"about": "전날 금액을 읽어 전표를 넣는다", "done": {"when": "value", "var": "금액", "op": "eq", "value": "0"}})
    eng.wait_idle()
    eng.submit("save")
    bad = eng.wait_idle()["result"]["files"]
    assert "with step('끝났는지 확인'):" in bad["main.py"] and 'code="NOT_DONE"' in bad["main.py"]
    assert "전날 금액을 읽어 전표를 넣는다" in bad["과제_설명서.md"] and "맨 끝에서 읽은 값 '금액'이(가) '0'와 같을 때만 성공" in bad["과제_설명서.md"]
    eng.submit("test", {"inputs": {"vendor": "한빛상사"}, "real": True})
    t = eng.wait_idle(180)["test"]
    assert not t["ok"] and t["failed_step"] == "끝났는지 확인" and not t["videos"] and not video.exists()
    eng.submit("set_plan", {"done": {"when": "text", "text": "한빛상사|15,000", "target": "ACC"}})
    eng.wait_idle()
    eng.submit("save")
    assert "page_acc.expect(text='한빛상사|15,000')" in eng.wait_idle()["result"]["files"]["main.py"]
    eng.submit("test", {"inputs": {"vendor": "한빛상사"}, "real": True})
    t = eng.wait_idle(180)["test"]
    assert t["ok"] and t["steps"][-1]["name"] == "끝났는지 확인" and video.exists()
    eng.submit("set_plan", {"about": "", "done": None})
    eng.wait_idle()
    eng.submit("save")
    assert eng.wait_idle()["result"]["files"]["main.py"] == code

    # 값 정하기: 거래처는 엑셀 열에서, 구분은 없음. 반복: 전표 입력 단계를 CSV 줄마다. 조건: 저장 버튼이 보일 때만
    csv = tmp_path / "거래처.csv"
    csv.write_text("거래처,비고\n한빛상사,a\n두리전자,b\n", encoding="utf-8-sig")
    eng.submit("excel_headers", {"path": str(csv)})
    assert eng.wait_idle()["excel"]["columns"] == ["거래처", "비고"]
    vendor = next(a for a in res["actions"] if a["do"] == "fill" and "거래처" in a["text"])
    eng.submit("set_edit", {"id": vendor["id"], "src": {"type": "row", "name": "거래처"}})
    eng.submit("set_plan", {"loop": {"from": "전표 입력", "to": "전표 입력", "input": "excel_path", "sample": str(csv)},
                            "conds": {"전표 입력": {"when": "exists", "key": "ACC.form.save"}}})
    st = eng.wait_idle()
    assert st["result"]["dirty"] and st["result"]["files"]["main.py"] == code  # 다시 만들기 전에는 코드가 그대로
    eng.submit("save")
    code2 = eng.wait_idle()["result"]["files"]["main.py"]
    assert "from a360kit import data, step, task, web" in code2
    assert "for n, row in enumerate(rows, 1):" in code2 and "if page_acc.exists('ACC.form.save'):" in code2
    assert "with step(f'2. 전표 입력 (줄 {n})'):" in code2 and "page_acc.fill('ACC.form.vendor', row['거래처'])" in code2
    assert "page_acc = page_erp.new_tab(ACC_URL)" in code2.split("for n, row")[0]  # 대상은 반복 전에 한 번만 연다
    assert list((task / ".studio" / "history").glob("main_*_before_rebuild.py"))  # 이전 코드는 남는다
    out = _run(task, tmp_path)
    assert out["status"] == "success", out["error"]
    assert [s["name"] for s in out["steps"]][-2:] == ["2. 전표 입력 (줄 1)", "2. 전표 입력 (줄 2)"] and out["result"]["줄_수"] == 2

    # 닫았다가 다시 열기: 단계, 값 설정, 반복이 그대로. 단계를 빼고 다시 만들 수 있다
    eng.submit("close"); eng.wait_idle()
    eng.submit("open", {"dir": str(task)})
    st = eng.wait_idle()
    assert st["phase"] == "done" and [s["name"] for s in st["steps"]] == ["금액 읽기", "전표 입력"]
    assert st["result"]["plan"]["loop"]["from"] == "전표 입력" and st["result"]["files"]["main.py"] == code2
    eng.submit("step_op", {"op": "rename", "name": "금액 읽기", "new": "ERP 금액"}); eng.wait_idle()
    eng.submit("step_op", {"op": "down", "name": "ERP 금액"})
    st = eng.wait_idle()
    assert [s["name"] for s in st["steps"]] == ["전표 입력", "ERP 금액"] and st["result"]["dirty"]
    eng.submit("step_op", {"op": "drop", "name": "ERP 금액"}); eng.wait_idle()
    amount = next(a for a in eng.snapshot()["result"]["actions"] if a["do"] == "fill" and "금액" in a["text"])
    eng.submit("set_edit", {"id": amount["id"], "src": {"type": "fixed", "value": "999"}})
    eng.submit("save")
    code3 = eng.wait_idle()["result"]["files"]["main.py"]
    assert "page_erp =" not in code3 and "page_acc.fill('ACC.form.amount', '999')" in code3 and "values['금액']" not in code3

    # 이어서 만들기: 대상을 다시 열고 단계를 더한다
    eng.submit("resume")
    st = eng.wait_idle()
    assert st["phase"] == "guiding" and [s["name"] for s in st["steps"]] == ["전표 입력"]
    eng.submit("use_target", {"name": "ACC"}); eng.wait_idle()
    eng.submit("direct", {"do": "select", "el": _el(eng, "지출"), "value": "수입"})
    eng.wait_idle(); eng.submit("run_plan", {}); eng.wait_idle()
    eng.submit("confirm", {"ok": True, "name": "구분 고르기"})
    assert [s["name"] for s in eng.wait_idle()["steps"]] == ["전표 입력", "구분 고르기"]


def test_record_read_download_upload_popup_iframe(eng, site, tmp_path, monkeypatch):
    monkeypatch.setenv("A360STUDIO_DOWNLOAD_DIR", str(tmp_path / "받은 파일"))
    task = tmp_path / "task"
    eng.submit("start", {"name": "조회", "mode": "record", "out": str(task),
                         "targets": [{"kind": "web", "name": "ERP", "url": site + "/erp.html"}]})
    eng.wait_idle()
    up = tmp_path / "증빙.txt"
    up.write_text("x", encoding="utf-8")

    def demo(e):
        s = e.session.web
        p = s.tabs["ERP"]
        p.click("#doc", modifiers=["Alt"])           # Alt+클릭: 값 읽기
        p.click("#amt", modifiers=["Alt", "Shift"])  # Alt+Shift+클릭: 표 전체
        s.pump(200)
        with p.expect_download() as d:
            p.click("#dl")
        d.value.path()
        s.pump(200)
        assert (tmp_path / "받은 파일" / "report.csv").is_file(), "내려받은 파일은 원래 이름으로 저장돼야 한다"
        p.set_input_files("#up", str(up))
        s.pump(200)
        p.frame_locator("iframe").locator("#memo").fill("확인함")
        s.pump(200)
        with p.expect_popup() as pop:
            p.click("#pop")
        pop.value.wait_for_load_state()
        s.pump(300)
        pop.value.click("#ok")
        s.pump(400)

    eng.call(demo, timeout=120)
    eng.submit("save")
    st = eng.wait_idle()
    code = st["result"]["files"]["main.py"]
    assert "values['값1'] = page.text('ERP.erp.doc')" in code and "values['값2'] = page.table('ERP.erp.amt')" in code
    assert "values['내려받은_파일'] = page.download('ERP.erp.dl', inputs.get('save_dir'))" in code
    assert "page.upload('ERP.erp.up', inputs['upload_file'])" in code
    assert "page_pop1 = page.click_popup('ERP.erp.pop')" in code and "page_pop1.click('ERP.pop.ok')" in code
    assert "# TODO(studio): " not in code and "INV-0042" not in code
    sel = json.loads(st["result"]["files"]["selectors.json"])
    assert sel["ERP.frame.memo"]["frame"] == "/frame.html"
    # 읽은 값 이름을 바꾸고 다시 만든다
    doc = next(a for a in st["result"]["actions"] if a["do"] == "read" and a["var"] == "값1")
    eng.submit("set_edit", {"id": doc["id"], "var": "문서번호"})
    eng.submit("save")
    code = eng.wait_idle()["result"]["files"]["main.py"]
    assert "values['문서번호'] = page.text('ERP.erp.doc')" in code
    out = _run(task, tmp_path, {"upload_file": str(up), "save_dir": str(tmp_path / "받은파일"), "memo": "확인함"})
    assert out["status"] == "success", out["error"]
    r = out["result"]
    assert r["문서번호"] == "INV-0042" and r["값2"][1] == ["INV-0042", "15,000"] and Path(r["내려받은_파일"]).read_text() == "a,b\n1,2\n"
    # 녹화로 만든 과제도 단계가 생겨서 빼거나 옮길 수 있다
    assert st["steps"] and all(s["actions"] for s in st["steps"])


def test_failure_gives_plain_cause_and_screenshot(eng, site, tmp_path):
    task = tmp_path / "task"
    eng.submit("start", {"name": "t", "mode": "guide", "out": str(task),
                         "targets": [{"kind": "web", "name": "ACC", "url": site + "/form.html"}]})
    eng.wait_idle()
    _step(eng, {"do": "fill", "el": _el(eng, "거래처"), "value": "x"}, "입력")
    eng.submit("save"); eng.wait_idle()
    sel = json.loads((task / "selectors.json").read_text(encoding="utf-8"))
    sel["ACC.form.vendor"] = {"candidates": [{"type": "css", "value": "#gone"}]}  # 화면이 바뀌어 요소가 없어진 상황
    (task / "selectors.json").write_text(json.dumps(sel), encoding="utf-8")
    srv, token = make_server(eng)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        import os
        os.environ["A360KIT_TIMEOUT_MS"] = "1500"
        eng.submit("test", {})
        t = eng.wait_idle(180)["test"]
        assert not t["ok"] and t["failed_step"] == "1. 입력" and "찾지 못했습니다" in t["cause"] and t["hint"] and t["shot"]
        import urllib.request
        req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/api/fail_shot", headers={"X-Studio-Token": token})
        assert urllib.request.urlopen(req).read()[:4] == b"\x89PNG"
    finally:
        os.environ.pop("A360KIT_TIMEOUT_MS", None)
        srv.shutdown()


def test_allowed_hosts_by_domain_pattern(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    tpl = Path(__file__).resolve().parents[2] / "task-template"
    spec = importlib.util.spec_from_file_location("regcheck", tpl / "regulation" / "check.py")
    chk = importlib.util.module_from_spec(spec)
    import sys
    sys.modules["regcheck"] = chk
    spec.loader.exec_module(chk)
    ok = chk._host_allowed
    assert ok("erp.aeri.net", ["*.aeri.net"]) and ok("a.b.aeri.net", ["*.aeri.net"]) and ok("aeri.net", ["*.aeri.net"])
    assert not ok("aeri.net.evil.com", ["*.aeri.net"]) and not ok("xaeri.net", ["*.aeri.net"])
    assert ok("erp-dev.aeri.net", ["erp-*.aeri.net"]) and not ok("hr.aeri.net", ["erp-*.aeri.net"])
    assert ok("10.20.3.4", ["10.20.*.*"]) and ok("sub.corp.kr", ["corp.kr"]) and not ok("other.kr", ["corp.kr"])

    import shutil
    task = tmp_path / "task"
    shutil.copytree(tpl, task)
    code = ('from a360kit import step, task, web\n\nURL = "https://erp.aeri.net/login"\n\n@task\ndef run(ctx, inputs):\n'
            '    with step("열기"):\n        page = web.open(ctx, URL)\n        page.expect(url="/login")\n    return {}\n')
    errs, _ = author.validate(code, set(), task, ["ERP"])
    assert any("허용되지 않은 호스트: erp.aeri.net" in e for e in errs)
    eng = Engine(headless=True, brain_factory=lambda: None)
    srv, token = make_server(eng)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        import urllib.request
        base = f"http://127.0.0.1:{srv.server_address[1]}/api/hosts"
        post = urllib.request.Request(base, data=json.dumps({"hosts": ["*.aeri.net", "10.20.*.*"]}).encode(),
                                      headers={"X-Studio-Token": token, "Content-Type": "application/json"})
        assert json.loads(urllib.request.urlopen(post).read())["hosts"] == ["*.aeri.net", "10.20.*.*"]
        got = json.loads(urllib.request.urlopen(urllib.request.Request(base, headers={"X-Studio-Token": token})).read())
        assert got["hosts"] == ["*.aeri.net", "10.20.*.*"]
    finally:
        srv.shutdown()
        eng.stop()
    errs, _ = author.validate(code, set(), task, ["ERP"])
    assert not errs, errs
    errs, _ = author.validate(code.replace("erp.aeri.net", "evil.example.com"), set(), task, ["ERP"])
    assert any("허용되지 않은 호스트" in e for e in errs)


def test_values_plan_steps_and_hosts_in_app_screen(eng, site, tmp_path):
    """앱 화면에서: 값 정하기, 반복과 조건, 코드 다시 만들기, 단계 고치기, 허용 주소, 과제 다시 열기."""
    import os

    from playwright.sync_api import sync_playwright

    task = tmp_path / "task"
    eng.submit("start", {"name": "전표", "mode": "guide", "out": str(task), "targets": [
        {"kind": "web", "name": "ERP", "url": site + "/erp.html"}, {"kind": "web", "name": "ACC", "url": site + "/form.html"}]})
    eng.wait_idle()
    eng.submit("use_target", {"name": "ERP"}); eng.wait_idle()
    _step(eng, {"do": "read", "el": _el(eng, "15,000"), "name": "금액"}, "금액 읽기")
    eng.submit("use_target", {"name": "ACC"}); eng.wait_idle()
    _step(eng, {"do": "fill", "el": _el(eng, "거래처"), "value": "한빛상사"}, "전표 입력")
    _step(eng, {"do": "fill", "el": _el(eng, "금액"), "value": "100"}, "전표 입력")
    _step(eng, {"do": "click", "el": _el(eng, "저장")}, "전표 입력")
    eng.submit("save"); eng.wait_idle()
    csv = tmp_path / "list.csv"
    csv.write_text("거래처,메모\n가,1\n나,2\n", encoding="utf-8-sig")
    shots = Path(os.environ.get("A360STUDIO_SHOTS") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    srv, token = make_server(eng)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    pw = sync_playwright().start()
    opts = {"headless": True}
    if os.environ.get("A360KIT_BROWSER_EXECUTABLE"):
        opts["executable_path"] = os.environ["A360KIT_BROWSER_EXECUTABLE"]
    br = pw.chromium.launch(**opts)
    try:
        page = br.new_page(viewport={"width": 1400, "height": 1000}, device_scale_factor=2)
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/")
        page.wait_for_selector("#viewResult:not([hidden])")
        # 값 정하기: 금액 칸에 '화면에서 읽은 값'을 넣게 한다
        row = page.locator("#valueRows .vrow", has_text="금액 <-")
        row.locator("select[data-src]").select_option("var")
        page.wait_for_function("document.querySelector('#fileView') && !document.querySelector('#cardRebuild').hidden")
        assert page.locator("#valueRows .vrow", has_text="읽은 값 '금액'").count() == 1  # 읽은 값이 하나면 바로 그것으로
        # 저장 버튼은 '되돌릴 수 없는 버튼'으로 표시돼 있다
        assert page.locator("#valueRows .vrow", has_text="클릭").locator("input[type=checkbox]").is_checked()
        # 반복: 전표 입력 단계를 CSV 줄마다, 거래처는 엑셀 열
        page.fill("#loopPath", str(csv))
        page.click("#btnHeaders")
        page.wait_for_function("document.querySelector('#loopCols').textContent.includes('거래처')")
        # 단계를 누르면 세 가지 질문이 나온다: 언제 진행하나요 / 반복하나요 / 문제가 생기면
        box = page.locator("#stepRules details.stepq[data-group='전표 입력']")
        box.locator("select[data-loop]").select_option("rows")
        page.wait_for_function("document.querySelector(\"#stepRules details[data-group='전표 입력'] summary\").textContent.includes('반복 시작')")
        box.locator("input[data-loopmax]").fill("50")
        box.locator("input[data-loopmax]").press("Tab")
        page.wait_for_function("document.querySelector(\"#stepRules details[data-group='전표 입력'] input[data-loopmax]\").value === '50'")
        box.locator("select[data-when]").select_option("value")
        box.locator("select[data-var]").select_option("금액")
        box.locator("input[data-val]").fill("1,000")
        box.locator("input[data-val]").press("Tab")
        box.locator("select[data-op]").select_option("ge")
        box.locator("select[data-else]").select_option("next")
        box.locator("select[data-retries]").select_option("2")
        page.wait_for_function("document.querySelector(\"#stepRules details[data-group='전표 입력'] summary\").textContent.includes('다시 시도 2번')")
        assert box.locator(".warn-line").count() == 1  # 되돌릴 수 없는 버튼이 있는 단계에 다시 시도를 걸면 알려 준다
        plan = eng.snapshot()["result"]["plan"]
        assert plan["loop"]["max"] == 50 and plan["conds"]["전표 입력"] == {"when": "value", "var": "금액", "op": "ge", "value": "1,000", "else": "next"}
        assert plan["errors"]["전표 입력"] == {"retries": 2, "action": "stop"}
        page.screenshot(path=str(shots / "13_단계마다_정하기.png"), full_page=True)
        box.locator("select[data-retries]").select_option("0")
        box.locator("select[data-when]").select_option("")
        page.wait_for_function("!document.querySelector(\"#stepRules details[data-group='전표 입력'] summary\").textContent.includes('조건')")
        # 값 읽기를 '표에서 줄을 찾아서'로
        rrow = page.locator("#valueRows .vrow", has_text="값 읽기").first
        rrow.locator("select[data-what]").select_option("row")
        page.wait_for_selector("#valueRows .vrow.sub input[data-mcol]")
        page.fill("#valueRows .vrow.sub input[data-mcol]", "문서")
        page.press("#valueRows .vrow.sub input[data-mcol]", "Tab")  # 칸을 벗어나면 저장된다
        read_match = lambda: next(a for a in eng.snapshot()["result"]["actions"] if a["do"] == "read")["match"]  # noqa: E731
        for _ in range(100):
            if read_match() == {"col": "문서", "src": {"type": "input"}}:
                break
            page.wait_for_timeout(50)
        assert read_match() == {"col": "문서", "src": {"type": "input"}}
        page.locator("#valueRows .vrow", has_text="값 읽기").first.locator("select[data-what]").select_option("text")
        page.wait_for_function("!document.querySelector('#valueRows .vrow.sub')")
        row = page.locator("#valueRows .vrow", has_text="거래처 <-")
        row.locator("select[data-src]").select_option("row")
        row.locator("select[data-srcname]").select_option("거래처")
        page.wait_for_function("document.querySelector('#valueRows').textContent.includes(\"엑셀 열 '거래처'\")")
        page.screenshot(path=str(shots / "9_값정하기_반복.png"))
        page.click("#btnToTest")  # 다음으로 가면 바꾼 내용이 코드에 들어간다
        page.wait_for_function("document.querySelector('#fileView').textContent.includes('for n, row in enumerate(rows, 1):')")
        code = page.text_content("#fileView")
        assert "page_acc.fill('ACC.form.vendor', row['거래처'])" in code and "page_acc.fill('ACC.form.amount', values['금액'])" in code
        # TEST 실행: 제출 직전에 멈춘다
        page.wait_for_selector("#btnTest", state="visible")
        page.click("#btnTest")
        page.wait_for_function("document.querySelector('#testList').textContent.includes('제출 직전까지 성공')", timeout=120000)
        page.screenshot(path=str(shots / "10_TEST_제출직전멈춤.png"))
        # 단계 화면: 이름 바꾸기, 순서 바꾸기
        page.click("#flow [data-flow='2']")  # 위쪽 진행 순서에서 2. 단계 만들기로
        page.wait_for_selector("#stepList li[data-step]")
        page.locator("#stepList li[data-step='금액 읽기'] button[data-sop=down]").click()
        page.wait_for_function("document.querySelector('#stepList li[data-step]').dataset.step === '전표 입력'")
        page.locator("#stepList li[data-step='금액 읽기'] button[data-sop=up]").click()
        page.wait_for_function("document.querySelector('#stepList li[data-step]').dataset.step === '금액 읽기'")
        page.screenshot(path=str(shots / "11_단계_고치기.png"))
        # 허용 주소
        page.click("#btnHosts")
        page.fill("#hostsText", "*.aeri.net\n10.20.*.*")
        page.screenshot(path=str(shots / "12_허용주소.png"))
        page.click("#btnHostsSave")
        page.wait_for_selector("#dlgHosts", state="hidden")
        assert author.read_hosts() == ["*.aeri.net", "10.20.*.*"]
        # 새 과제 화면에서 만들어 둔 과제 다시 열기
        page.on("dialog", lambda d: d.accept())
        page.click("#btnNew")
        page.wait_for_selector("#viewHome:not([hidden])")
        page.fill("#openForm input[name=dir]", str(task))
        page.click("#openForm button")
        page.wait_for_selector("#viewResult:not([hidden])")
        assert "for n, row in enumerate(rows, 1):" in page.text_content("#fileView")
    finally:
        br.close()
        pw.stop()
        srv.shutdown()
