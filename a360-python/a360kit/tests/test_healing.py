"""self-healing 테스트. 점수 계산은 브라우저 없이, 실제 재탐색은 로컬 HTML로 검증한다."""
import json
from pathlib import Path

import pytest

from a360kit import healing

FP = {"tag": "input", "type": "text", "role": "textbox", "label": "아이디", "name": "userId",
      "next_text": "비밀번호", "nth_of_type": 1, "total_of_type": 1}


def _el(idx, **kw):
    base = {"idx": idx, "tag": "input", "type": "text", "role": "textbox", "label": "", "text": "", "placeholder": "",
            "name": "", "id": "", "prev_text": "", "next_text": "", "nth_of_type": idx + 1, "total_of_type": 2, "css": ""}
    base.update(kw)
    return base


def test_score_prefers_same_label():
    same, _ = healing.score(FP, _el(0, label="아이디", name="usr", next_text="비밀번호", total_of_type=1))
    other, _ = healing.score(FP, _el(1, label="부서코드", name="dept"))
    assert same > 0.75 > other


def test_tag_mismatch_is_zero():
    assert healing.score(FP, _el(0, tag="button", label="아이디"))[0] == 0.0


def test_fingerprint_without_identifying_fields_is_not_trusted():
    assert healing.score({"tag": "input", "role": "textbox", "nth_of_type": 1}, _el(0))[0] == 0.0


def test_decide_refuses_ambiguous():
    els = [_el(0, label="아이디", name="userId"), _el(1, label="아이디", name="userId")]
    res = healing.decide({"tag": "input", "label": "아이디", "name": "userId"}, els)
    assert not res.healed and "애매" in res.why_not


def test_decide_critical_needs_higher_score():
    # 라벨이 조금 바뀌고 name도 바뀐 경우: 일반 단계는 통과, 중요 단계는 거부
    fp = {"tag": "button", "text": "결재 승인", "role": "button", "name": "btnApprove",
          "prev_text": "결재 의견", "next_text": "취소"}
    els = [dict(_el(0, tag="button", role="button", text="결재 승인", name="btnOk"), type="",
                prev_text="결재 의견", next_text="취소"),
           dict(_el(1, tag="button", role="button", text="취소", name="btnCancel"), type="")]
    assert healing.decide(fp, els).healed
    res = healing.decide(fp, els, critical=True)
    assert not res.healed and "기준" in res.why_not


# ---- 브라우저로 실제 재탐색 -------------------------------------------------
pw = pytest.importorskip("playwright.sync_api")

V1 = """<html><body><h3>로그인</h3><form>
<label for="userId">아이디</label><input id="userId" name="userId" type="text">
<label for="userPw">비밀번호</label><input id="userPw" name="userPw" type="password">
<button id="btnLogin" type="button" onclick="document.title='ok:'+document.querySelector('[name=userId]').value">로그인</button>
</form></body></html>"""
# 개편: id가 전부 바뀌고 구조도 표 형태로 바뀜. 라벨과 name은 유지
V2 = """<html><body><h3>로그인</h3><table><tr><td>아이디</td><td><input id="ipt_0931" name="userId" type="text"></td></tr>
<tr><td>비밀번호</td><td><input id="ipt_0932" name="userPw" type="password"></td></tr></table>
<button id="btn_77" type="button" onclick="document.title='ok:'+document.querySelector('[name=userId]').value">로그인</button>
</body></html>"""
# 애매한 화면: 같은 라벨의 입력칸이 두 개
V3 = """<html><body><label>아이디 <input id="a1" type="text"></label><label>아이디 <input id="a2" type="text"></label></body></html>"""


@pytest.fixture()
def page_ctx(tmp_path, monkeypatch):
    from a360kit import web
    from a360kit.context import TaskContext

    monkeypatch.setenv("A360KIT_HEADLESS", "1")
    ctx = TaskContext("t", "heal", tmp_path / "art")
    ctx.activate()
    yield ctx, web, tmp_path
    ctx.run_cleanups()
    ctx.log.close()


def _store(tmp_path, entries):
    from a360kit.selectors import FileSelectorProvider
    p = tmp_path / "selectors.json"
    p.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
    return FileSelectorProvider(p)


def test_capture_then_heal_after_redesign(page_ctx):
    ctx, web, tmp = page_ctx
    (tmp / "v1.html").write_text(V1, encoding="utf-8")
    (tmp / "v2.html").write_text(V2, encoding="utf-8")
    page = web.open(ctx, (tmp / "v1.html").as_uri(), trace=False)
    # 1) 시연 시점: v1 화면에서 지문 수집
    fp_id = healing.capture_fingerprint(page.raw, page.raw.locator("#userId"))
    fp_btn = healing.capture_fingerprint(page.raw, page.raw.locator("#btnLogin"))
    assert fp_id["label"] == "아이디" and fp_btn["text"] == "로그인"
    page.selectors = _store(tmp, {
        "ERP.login.user_id": {"candidates": [{"type": "css", "value": "#userId"}], "fingerprint": fp_id},
        "ERP.login.submit": {"candidates": [{"type": "css", "value": "#btnLogin"}], "fingerprint": fp_btn}})
    # 2) 화면 개편 후: 저장된 셀렉터는 전부 실패하지만 지문으로 다시 찾는다
    page.raw.goto((tmp / "v2.html").as_uri())
    page.fill("ERP.login.user_id", "kim")
    page.click("ERP.login.submit")
    assert page.raw.title() == "ok:kim"
    assert [e["key"] for e in ctx.healing_events] == ["ERP.login.user_id", "ERP.login.submit"]
    first = ctx.healing_events[0]
    assert first["healed"] and first["confidence"] >= 0.75
    assert first["suggested"] == {"type": "css", "value": "#ipt_0931"}


def test_ambiguous_screen_fails_instead_of_guessing(page_ctx):
    ctx, web, tmp = page_ctx
    (tmp / "v3.html").write_text(V3, encoding="utf-8")
    page = web.open(ctx, (tmp / "v3.html").as_uri(), trace=False)
    page.selectors = _store(tmp, {"ERP.login.user_id": {
        "candidates": [{"type": "css", "value": "#userId"}], "fingerprint": {"tag": "input", "type": "text", "label": "아이디"}}})
    with pytest.raises(LookupError, match="자동 복구도 하지 않았습니다"):
        page.locate("ERP.login.user_id", timeout_ms=500)
    assert ctx.healing_events[0]["healed"] is False


def test_healing_can_be_turned_off(page_ctx, monkeypatch):
    ctx, web, tmp = page_ctx
    monkeypatch.setenv("A360KIT_HEALING", "off")
    (tmp / "v2.html").write_text(V2, encoding="utf-8")
    page = web.open(ctx, (tmp / "v2.html").as_uri(), trace=False)
    page.selectors = _store(tmp, {"ERP.login.user_id": {
        "candidates": [{"type": "css", "value": "#userId"}], "fingerprint": {"tag": "input", "label": "아이디", "name": "userId"}}})
    with pytest.raises(LookupError):
        page.locate("ERP.login.user_id", timeout_ms=500)
    assert ctx.healing_events == []
