"""단계마다 정하는 것: 언제 진행하나(읽은 값 조건), 반복하나(최대 건수), 문제가 생기면(다시 시도, 다음 건으로),
표에서 줄을 찾아 읽기."""
from test_e2e_features import PAGES, _el, _run, _step, eng, site  # noqa: F401  (같은 가짜 사이트와 엔진을 쓴다)

PAGES["check.html"] = """<html><meta charset="utf-8"><title>검사 결과</title><body>
<table id="t"><tr><th>문서번호</th><th>결과</th></tr>
<tr><td>A-1</td><td id="r1">FAIL</td></tr><tr><td>A-2</td><td>PASS</td></tr><tr><td>A-3</td><td>PASS</td></tr></table>
</body></html>"""


def test_value_condition_row_lookup_retry_and_max_rows(eng, site, tmp_path, monkeypatch):
    monkeypatch.setenv("A360KIT_RETRY_WAIT_S", "0")
    task = tmp_path / "task"
    eng.submit("start", {"name": "검사", "mode": "guide", "out": str(task), "targets": [
        {"kind": "web", "name": "CHK", "url": site + "/check.html"}, {"kind": "web", "name": "ACC", "url": site + "/form.html"}]})
    eng.wait_idle()
    eng.submit("use_target", {"name": "CHK"}); eng.wait_idle()
    _step(eng, {"do": "read", "el": _el(eng, "FAIL"), "name": "결과"}, "결과 읽기")
    eng.submit("use_target", {"name": "ACC"}); eng.wait_idle()
    _step(eng, {"do": "fill", "el": _el(eng, "거래처"), "value": "x"}, "전표 입력")
    _step(eng, {"do": "click", "el": _el(eng, "저장")}, "전표 입력")
    eng.submit("save")
    res = eng.wait_idle()["result"]
    blob = "".join((task / n).read_text(encoding="utf-8") for n in ("main.py", "recording.json", "selectors.json"))
    assert "FAIL" not in blob  # 녹화 때 보인 값은 남기지 않는다: 자리만 기억한다

    csv = tmp_path / "문서.csv"
    csv.write_text("문서\nA-2\nA-1\nA-9\nA-3\n", encoding="utf-8-sig")
    read = next(a for a in res["actions"] if a["do"] == "read")
    vendor = next(a for a in res["actions"] if a["do"] == "fill")
    save = next(a for a in res["actions"] if a["do"] == "click")
    eng.submit("set_edit", {"id": read["id"], "match": {"col": "문서번호", "src": {"type": "row", "name": "문서"}}})
    eng.submit("set_edit", {"id": vendor["id"], "src": {"type": "row", "name": "문서"}})
    eng.submit("set_edit", {"id": save["id"], "critical": False})
    eng.submit("set_plan", {
        "loop": {"from": "결과 읽기", "to": "전표 입력", "input": "excel_path", "sample": str(csv), "max": 3},
        "conds": {"전표 입력": {"when": "value", "var": "결과", "op": "eq", "value": "PASS", "else": "next"}},
        "errors": {"결과 읽기": {"retries": 1, "action": "next"}, "전표 입력": {"retries": 2, "action": "stop"}}})
    eng.wait_idle()
    eng.submit("save")
    st = eng.wait_idle()
    code = st["result"]["files"]["main.py"]
    assert "from a360kit import SkipItem, data, step, task, web" in code
    assert "rows = data.read_rows(inputs['excel_path'])[:3]" in code and "    try:" in code and "except SkipItem:" in code
    assert "values['결과'] = page_chk.cell('CHK.check.r1', '문서번호', row['문서'])" in code
    assert "for attempt in step.attempts(f'1. 결과 읽기 (줄 {n})', retries=1, on_fail='next'):" in code
    assert "if not (str(values.get('결과', '')).strip() == 'PASS'):" in code and "continue" in code
    assert "for attempt in step.attempts(f'2. 전표 입력 (줄 {n})', retries=2, on_fail='stop'):" in code
    assert st["result"]["plan"]["errors"]["결과 읽기"] == {"retries": 1, "action": "next"}
    compile(code, "main.py", "exec")

    out = _run(task, tmp_path)
    assert out["status"] == "success", out["error"]
    # 1줄 A-2 PASS: 저장. 2줄 A-1 FAIL: 조건에 안 맞아 다음 건으로. 3줄 A-9: 표에 없어 다음 건으로. 4줄은 최대 3줄이라 안 함
    assert out["result"]["건너뛴_줄"] == [2, 3] and out["result"]["줄_수"] == 3 and out["result"]["결과"] == "FAIL"
    names = [(s["name"], s["status"]) for s in out["steps"] if "줄" in s["name"]]
    assert names == [("1. 결과 읽기 (줄 1)", "success"), ("2. 전표 입력 (줄 1)", "success"),
                     ("1. 결과 읽기 (줄 2)", "success"), ("1. 결과 읽기 (줄 3)", "skipped")]

    # 조건에 안 맞으면 멈추기: 업무 오류로 끝난다. 숫자 비교도 된다
    eng.submit("set_plan", {"loop": None, "errors": {},
                            "conds": {"전표 입력": {"when": "value", "var": "결과", "op": "eq", "value": "PASS", "else": "stop"}}})
    eng.submit("set_edit", {"id": read["id"], "match": None})
    eng.submit("set_edit", {"id": vendor["id"], "src": {"type": "fixed", "value": "한빛"}})
    eng.wait_idle()
    eng.submit("save")
    code = eng.wait_idle()["result"]["files"]["main.py"]
    assert "raise BusinessError('조건에 맞지 않아 멈춤: 전표 입력', code=\"CONDITION\")" in code and "values['결과'] = page_chk.text('CHK.check.r1')" in code
    out = _run(task, tmp_path)
    assert out["status"] == "error" and "조건에 맞지 않아 멈춤" in out["error"]["message"], out
    eng.submit("set_plan", {"conds": {"전표 입력": {"when": "value", "var": "결과", "op": "ge", "value": "1,000"}}})
    eng.wait_idle()
    eng.submit("save")
    assert "if data.number(values.get('결과')) >= 1000:" in eng.wait_idle()["result"]["files"]["main.py"]


def test_insert_step_in_the_middle_and_newest_file_by_pattern(eng, site, tmp_path):
    """새 단계를 어느 단계 뒤에 넣을지 고른다. 반복 파일 이름에 *가 있으면 이름이 맞는 가장 최근 파일을 읽는다."""
    import os

    task = tmp_path / "task"
    eng.submit("start", {"name": "전표", "mode": "guide", "out": str(task), "targets": [{"kind": "web", "name": "ACC", "url": site + "/form.html"}]})
    eng.wait_idle()
    _step(eng, {"do": "fill", "el": _el(eng, "거래처"), "value": "x"}, "거래처 입력")
    _step(eng, {"do": "click", "el": _el(eng, "저장")}, "저장")

    def add(body, name, after):
        eng.submit("direct", body); eng.wait_idle()
        eng.submit("run_plan", {"values": {}}); eng.wait_idle()
        eng.submit("confirm", {"ok": True, "name": name, "after": after})
        return [s["name"] for s in eng.wait_idle()["steps"]]

    assert add({"do": "fill", "el": _el(eng, "금액"), "value": "5"}, "금액 입력", "거래처 입력") == ["거래처 입력", "금액 입력", "저장"]
    # 같은 이름으로 그 단계 뒤에 넣으면 그 단계에 이어 붙는다. 맨 앞에도 넣을 수 있다
    assert add({"do": "select", "el": _el(eng, "지출"), "value": "수입"}, "금액 입력", "금액 입력") == ["거래처 입력", "금액 입력", "저장"]
    assert add({"do": "read", "el": _el(eng, "저장"), "name": "버튼"}, "먼저 읽기", "") == ["먼저 읽기", "거래처 입력", "금액 입력", "저장"]
    eng.submit("save")
    res = eng.wait_idle()["result"]
    code = res["files"]["main.py"]
    order = [code.index(x) for x in ("page.text('ACC.form.save')", "page.fill('ACC.form.vendor'", "page.fill('ACC.form.amount'", "select_option(", "page.click('ACC.form.save'")]
    assert order == sorted(order), code

    for i, name in enumerate(["거래처_1212.csv", "거래처_1214.csv", "거래처_1213.csv"]):
        f = tmp_path / name
        f.write_text("거래처\n" + "\n".join(f"{name[4:8]}-{k}" for k in range(i + 1)) + "\n", encoding="utf-8-sig")
        os.utime(f, (1_800_000_000 + i, 1_800_000_000 + i))
    os.utime(tmp_path / "거래처_1214.csv", (1_900_000_000, 1_900_000_000))
    pattern = str(tmp_path / "거래처_*.csv")
    eng.submit("excel_headers", {"path": pattern})
    ex = eng.wait_idle()["excel"]
    assert ex["columns"] == ["거래처"] and ex["file"] == "거래처_1214.csv" and ex["error"] is None
    vendor = next(a for a in res["actions"] if a["do"] == "fill" and "거래처" in a["text"])
    save = next(a for a in res["actions"] if a["do"] == "click")
    eng.submit("set_edit", {"id": vendor["id"], "src": {"type": "row", "name": "거래처"}})
    eng.submit("set_edit", {"id": save["id"], "critical": False})
    eng.submit("set_plan", {"loop": {"from": "거래처 입력", "to": "저장", "input": "excel_path", "sample": pattern}})
    eng.wait_idle()
    eng.submit("save"); eng.wait_idle()
    out = _run(task, tmp_path)
    assert out["status"] == "success", out["error"]
    assert out["result"]["줄_수"] == 2  # 가장 최근 파일(1214)의 두 줄
