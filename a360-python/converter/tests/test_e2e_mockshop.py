"""변환된 Python을 실제 브라우저로 실행해 본다 (로컬 모의 쇼핑몰).

필요: a360kit[web], Playwright가 쓸 수 있는 Chromium 계열 브라우저.
브라우저 경로는 A360KIT_BROWSER_EXECUTABLE 또는 A360KIT_BROWSER_CHANNEL(msedge/chrome)로 지정할 수 있다.
"""
import functools
import http.server
import json
import threading
from pathlib import Path

import pytest

pytest.importorskip("playwright")
pytest.importorskip("a360kit")

from a360kit.runner import execute  # noqa: E402

from a360convert.generate import convert_file  # noqa: E402

HERE = Path(__file__).parent


@pytest.fixture(scope="module")
def shop_url():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(HERE / "fixtures" / "mockshop"))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _run(tmp_path, shop_url, inputs, monkeypatch):
    monkeypatch.setenv("A360KIT_HEADLESS", "1")
    out_dir = tmp_path / "task"
    convert_file(HERE / "samples" / "uwa_saucedemo_lowlevel.json", out_dir)
    main = out_dir / "main.py"
    src = main.read_text(encoding="utf-8")
    src = src.replace("https://www.saucedemo.com/inventory.html", shop_url + "/inventory.html")
    src = src.replace("https://www.saucedemo.com", shop_url + "/index.html")
    main.write_text(src, encoding="utf-8")
    (tmp_path / "in.json").write_text(json.dumps({"run_id": "e2e", "inputs": inputs, "artifacts_dir": str(tmp_path / "art")}), encoding="utf-8")
    code = execute(main, tmp_path / "in.json", tmp_path / "out.json")
    return code, json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))


def test_converted_bot_runs_whole_flow(tmp_path, shop_url, monkeypatch):
    code, out = _run(tmp_path, shop_url, {"bSlowForDemo": False}, monkeypatch)
    assert code == 0, out.get("error")
    r = out["result"]
    assert r["bSuccess"] is True
    assert r["sPageHeading"] == "Products"
    assert (r["sFirstProductName"], r["sFirstProductPrice"]) == ("Onesie", "$7.99")  # lohi 정렬
    assert r["sProductCount"] == "6" and r["sCartCount"] == "1"
    assert r["sOrderTotal"] == "Total: $8.63"
    assert r["sConfirmation"] == "Thank you for your order!"
    assert r["sFinalUrl"].endswith("/inventory.html")
    assert [s["status"] for s in out["steps"]] == ["success"] * 8


def test_converted_bot_handles_failure_like_original(tmp_path, shop_url, monkeypatch):
    """원본 bot은 Try/Catch로 실패를 잡아 bSuccess=false를 돌려준다. 변환본도 같아야 하고, 실패 화면이 남아야 한다."""
    code, out = _run(tmp_path, shop_url, {"bSlowForDemo": False, "sPassword": "wrong"}, monkeypatch)
    assert code == 0
    assert out["result"]["bSuccess"] is False and out["result"]["sErrorMessage"]
    failed = [s for s in out["steps"] if s["status"] == "failed"]
    assert failed and failed[0]["name"].startswith("2. Log in")
    names = [Path(a).name for a in out["artifacts"]]
    assert any(n.endswith(".png") for n in names) and any(n.endswith(".html") for n in names)
