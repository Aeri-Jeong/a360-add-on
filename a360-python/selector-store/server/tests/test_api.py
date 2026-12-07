"""조회 API 테스트. 기본은 SQLite, SELECTOR_TEST_PG_URL이 있으면 PostgreSQL로도 같은 시나리오를 돈다."""
import json
import os
import threading
import urllib.error
import urllib.request

import pytest

from selector_api.app import make_server
from selector_api.db import DB

TOKEN, ADMIN = "read-token", "admin-token"
BACKENDS = ["sqlite"] + (["postgres"] if os.environ.get("SELECTOR_TEST_PG_URL") else [])


@pytest.fixture(params=BACKENDS)
def api(request, tmp_path):
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path / 's.db'}"
        DB(url).init_schema()
    else:
        url = os.environ["SELECTOR_TEST_PG_URL"]
        db = DB(url)
        with db.tx() as tx:
            tx.q("DROP TABLE IF EXISTS selector_event, proposal, selector_candidate, element, screen, system CASCADE")
        db.init_schema()
    srv = make_server(url, "127.0.0.1", 0, TOKEN, ADMIN)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(method, path, body=None, token=TOKEN):
        req = urllib.request.Request(base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    call.base = base
    yield call
    srv.shutdown()
    srv.server_close()


KEY = "ERP.login.user_id"
CANDS = [{"type": "css", "value": "#userId"}, {"type": "xpath", "value": "//input[@name='userId']"}]
FP = {"label": "아이디", "tag": "input", "name": "userId"}


def _seed(api):
    s, r = api("POST", "/v1/proposals", {"element_key": KEY, "source": "converter",
                                         "change": {"candidates": CANDS, "fingerprint": FP}})
    assert s == 201
    s, r2 = api("POST", f"/v1/proposals/{r['id']}/approve", {"decided_by": "tester"}, token=ADMIN)
    assert s == 200 and r2["entry"]["version"] == 1
    return r["id"]


def test_auth(api):
    assert api("GET", "/healthz", token=None)[0] == 200
    assert api("GET", f"/v1/selectors/{KEY}", token=None)[0] == 401
    assert api("GET", f"/v1/selectors/{KEY}", token="wrong")[0] == 401
    assert api("GET", "/v1/proposals")[0] == 403           # 조회 토큰으로 관리자 기능 불가
    assert api("GET", "/v1/proposals", token=ADMIN)[0] == 200


def test_propose_approve_get(api):
    assert api("GET", f"/v1/selectors/{KEY}")[0] == 404
    _seed(api)
    s, e = api("GET", f"/v1/selectors/{KEY}")
    assert s == 200 and e["candidates"] == CANDS and e["fingerprint"] == FP and e["version"] == 1
    s, lst = api("GET", "/v1/selectors?prefix=ERP.login")
    assert [i["key"] for i in lst["items"]] == [KEY]
    assert api("GET", "/v1/selectors?prefix=E_P")[1]["items"] == []   # LIKE 특수문자는 글자 그대로


def test_proposal_not_applied_until_approved(api):
    _seed(api)
    s, r = api("POST", "/v1/proposals", {"element_key": KEY, "source": "manual",
                                         "change": {"add_candidate": {"type": "css", "value": "#new"}}})
    assert api("GET", f"/v1/selectors/{KEY}")[1]["candidates"] == CANDS
    s, d = api("POST", f"/v1/proposals/{r['id']}/reject", {"decided_by": "tester"}, token=ADMIN)
    assert d["status"] == "rejected"
    assert api("GET", f"/v1/selectors/{KEY}")[1]["candidates"] == CANDS
    assert api("POST", f"/v1/proposals/{r['id']}/approve", {"decided_by": "t"}, token=ADMIN)[0] == 400  # 이미 처리됨


def test_healed_event_becomes_proposal(api):
    _seed(api)
    ev = {"element_key": KEY, "run_id": "r1", "repo": "rpa/task-a", "tag": "release/1.0.0", "event": "healed",
          "detail": {"confidence": 0.93, "reasons": ["label 일치"], "suggested": {"type": "css", "value": "#ipt_0931"}}}
    s, r = api("POST", "/v1/events", ev)
    assert s == 201 and r["proposal_id"]
    assert api("POST", "/v1/events", dict(ev, run_id="r2"))[1]["proposal_id"] == r["proposal_id"]  # 중복 제안 없음
    s, lst = api("GET", "/v1/proposals", token=ADMIN)
    assert len(lst["items"]) == 1 and lst["items"][0]["current"]["candidates"] == CANDS
    assert lst["items"][0]["evidence"]["confidence"] == 0.93
    s, d = api("POST", f"/v1/proposals/{r['proposal_id']}/approve", {"decided_by": "tester"}, token=ADMIN)
    assert d["entry"]["version"] == 2
    assert d["entry"]["candidates"] == [{"type": "css", "value": "#ipt_0931"}] + CANDS
    assert d["entry"]["fingerprint"] == FP


def test_validation(api):
    bad = [{"element_key": "nokey", "change": {"candidates": CANDS}},
           {"element_key": KEY, "change": {"candidates": []}},
           {"element_key": KEY, "change": {"candidates": [{"type": "js", "value": "x"}]}},
           {"element_key": KEY, "change": {}},
           {"element_key": KEY, "change": {"candidates": CANDS}, "source": "robot"}]
    for body in bad:
        assert api("POST", "/v1/proposals", body)[0] == 400, body
    assert api("POST", "/v1/events", {"element_key": KEY, "run_id": "r", "event": "boom"})[0] == 400
    assert api("POST", "/v1/events", {"element_key": KEY, "event": "fallback"})[0] == 400
    # 저장소에 없는 키에 후보 하나만 추가하는 제안은 승인 불가
    s, r = api("POST", "/v1/proposals", {"element_key": "HR.x.y", "change": {"add_candidate": CANDS[0]}})
    assert api("POST", f"/v1/proposals/{r['id']}/approve", {"decided_by": "t"}, token=ADMIN)[0] == 400
    assert api("POST", "/v1/proposals/abc/approve", {"decided_by": "t"}, token=ADMIN)[0] == 400
    assert api("POST", "/v1/proposals/999/approve", {"decided_by": "t"}, token=ADMIN)[0] == 404
    assert api("POST", "/v1/proposals/1/approve", {}, token=ADMIN)[0] == 400


def test_sql_injection_is_data(api):
    _seed(api)
    s, _ = api("GET", "/v1/selectors/ERP.login.x'%20OR%20'1'='1")
    assert s == 400
    s, lst = api("GET", "/v1/selectors?prefix=' OR 1=1 --".replace(" ", "%20"))
    assert s == 200 and lst["items"] == []
