"""a360kit <-> 셀렉터 조회 API 연결 TEST. 조회 API 패키지(selector-store/server)가 설치돼 있어야 돈다.

시나리오: 화면 개편 -> 자동 복구 -> 저장소에 제안이 쌓임 -> 사람이 승인 -> 다음 실행은 1순위로 바로 찾음
"""
import json
import threading
import urllib.request

import pytest

selector_api = pytest.importorskip("selector_api.app")
pytest.importorskip("playwright.sync_api")

from a360kit import healing, web  # noqa: E402
from a360kit.context import TaskContext  # noqa: E402
from a360kit.selectors import ApiSelectorProvider  # noqa: E402
from selector_api.db import DB  # noqa: E402

from test_healing import V1, V2  # noqa: E402

TOKEN, ADMIN = "read-token", "admin-token"


@pytest.fixture()
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("A360KIT_HEADLESS", "1")
    url = f"sqlite:///{tmp_path / 's.db'}"
    DB(url).init_schema()
    srv = selector_api.make_server(url, "127.0.0.1", 0, TOKEN, ADMIN)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", srv
    srv.shutdown()
    srv.server_close()


def _admin(base, method, path, body=None):
    req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {ADMIN}"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
        return json.loads(r.read())


def _run(tmp_path, name, base, html, action):
    ctx = TaskContext(name, "rpa/login-task", tmp_path / name)
    ctx.activate()
    try:
        provider = ApiSelectorProvider(base, TOKEN, cache_path=tmp_path / "cache.json")
        page = web.open(ctx, html.as_uri(), selectors=provider, trace=False)
        return action(page), ctx.healing_events, provider
    finally:
        ctx.run_cleanups()
        ctx.log.close()


def test_heal_propose_approve_roundtrip(server, tmp_path):
    base, srv = server
    v1, v2 = tmp_path / "v1.html", tmp_path / "v2.html"
    v1.write_text(V1, encoding="utf-8")
    v2.write_text(V2, encoding="utf-8")

    # 0) 시연 시점: v1 화면에서 지문을 떠서 저장소에 등록하고 승인
    def capture(page):
        return healing.capture_fingerprint(page.raw, page.raw.locator("#userId"))

    ctx0 = TaskContext("seed", "seed", tmp_path / "seed")
    ctx0.activate()
    page0 = web.open(ctx0, v1.as_uri(), trace=False)
    fp = capture(page0)
    ctx0.run_cleanups()
    ctx0.log.close()
    pid = _admin(base, "POST", "/v1/proposals", {"element_key": "ERP.login.user_id", "source": "demo_tool", "change": {
        "candidates": [{"type": "css", "value": "#userId"}], "fingerprint": fp}})["id"]
    _admin(base, "POST", f"/v1/proposals/{pid}/approve", {"decided_by": "tester"})

    def fill(page):
        page.fill("ERP.login.user_id", "kim")
        return page.raw.locator("[name=userId]").input_value()

    # 1) 개편 전: 그대로 동작, 이벤트 없음
    val, events, _ = _run(tmp_path, "run1", base, v1, fill)
    assert val == "kim" and events == []
    # 2) 개편 후: 자동 복구로 통과하고 저장소에 제안이 쌓인다. 저장소 값은 아직 그대로
    val, events, _ = _run(tmp_path, "run2", base, v2, fill)
    assert val == "kim" and events[0]["healed"]
    pending = _admin(base, "GET", "/v1/proposals?status=pending")["items"]
    assert len(pending) == 1 and pending[0]["source"] == "healing"
    assert pending[0]["change"]["add_candidate"] == {"type": "css", "value": "#ipt_0931"}
    assert pending[0]["evidence"]["run_id"] == "run2" and pending[0]["evidence"]["repo"] == "rpa/login-task"
    # 3) 사람이 승인하면 다음 실행은 복구 없이 1순위로 찾는다
    _admin(base, "POST", f"/v1/proposals/{pending[0]['id']}/approve", {"decided_by": "tester"})
    val, events, _ = _run(tmp_path, "run3", base, v2, fill)
    assert val == "kim" and events == []
    # 4) API가 죽어도 마지막으로 받은 값으로 계속 돈다
    srv.shutdown()
    srv.server_close()
    val, events, provider = _run(tmp_path, "run4", base, v2, fill)
    assert val == "kim" and provider.used_stale == ["ERP.login.user_id"]


def test_missing_key_and_no_cache(server, tmp_path):
    base, srv = server
    p = ApiSelectorProvider(base, TOKEN, cache_path=tmp_path / "c.json")
    with pytest.raises(KeyError):
        p.get("ERP.none.none")
    with pytest.raises(RuntimeError, match="오류 401"):
        ApiSelectorProvider(base, "wrong", cache_path=tmp_path / "c.json").get("ERP.none.none")
    srv.shutdown()
    srv.server_close()
    with pytest.raises(RuntimeError, match="연결할 수 없고"):
        p.get("ERP.other.key")
