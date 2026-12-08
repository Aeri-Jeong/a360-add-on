"""launcher: 최신 Release 자동 선택, 실행 기록 공용 폴더 업로드 (가짜 GitHub 서버)."""
import http.server
import importlib.util
import json
import os
import threading
import time
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("launcher", Path(__file__).parents[1] / "launcher.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

RELEASES = [
    {"tag_name": "release/1.2.0", "draft": False, "prerelease": False},
    {"tag_name": "release/1.10.0", "draft": False, "prerelease": False},   # 문자열 비교면 1.2.0보다 작게 나온다
    {"tag_name": "release/2.0.0", "draft": True, "prerelease": False},     # 초안은 제외
    {"tag_name": "release/1.11.0", "draft": False, "prerelease": True},    # 시험판은 제외
    {"tag_name": "v9.9.9", "draft": False, "prerelease": False},           # 형식이 다른 태그는 제외
]


@pytest.fixture()
def gh():
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/repos/org/task/releases?"):
                body = json.dumps(RELEASES).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _cfg(tmp_path, **kw):
    return {**L.DEFAULTS, "home": str(tmp_path / "home"), **kw}


def test_latest_picks_highest_approved_release(gh, tmp_path):
    assert L.resolve_tag(_cfg(tmp_path, github_api=gh), "org/task", "latest", None) == "release/1.10.0"


def test_pinned_tag_is_kept(tmp_path):
    assert L.resolve_tag(_cfg(tmp_path), "org/task", "release/1.2.0", None) == "release/1.2.0"


def test_latest_falls_back_to_cache_when_github_down(tmp_path):
    cfg = _cfg(tmp_path, github_api="http://127.0.0.1:9")
    for t in ("release__1.2.0", "release__1.3.0"):
        d = Path(cfg["home"]) / "src" / "org__task" / t
        d.mkdir(parents=True)
        (d / ".complete").write_text("x")
    (Path(cfg["home"]) / "src" / "org__task" / "release__9.0.0").mkdir()  # 받다 만 폴더는 제외
    assert L.resolve_tag(cfg, "org/task", "latest", None) == "release/1.3.0"
    with pytest.raises(L.LaunchError):
        L.resolve_tag(cfg, "org/other", "latest", None)


def _run_dir(tmp_path):
    rd = tmp_path / "runs" / "r1"
    (rd / "artifacts").mkdir(parents=True)
    (rd / "artifacts" / "fail_login.png").write_bytes(b"png")
    (rd / "output.json").write_text("{}")
    (rd / "input.json").write_text('{"secrets": "x"}')
    return rd


def test_failure_records_are_copied_to_share_without_input(tmp_path):
    rd, share = _run_dir(tmp_path), tmp_path / "share"
    cfg = _cfg(tmp_path, artifact_share=str(share))
    res = {"status": "error", "run_id": "r1", "repo": "org/task", "run_dir": str(rd)}
    dest = Path(L.share_run(cfg, res))
    assert dest == share / "org__task" / "r1"
    assert (dest / "artifacts" / "fail_login.png").is_file() and (dest / "output.json").is_file()
    assert not (dest / "input.json").exists()


def test_share_modes_and_retention(tmp_path):
    rd, share = _run_dir(tmp_path), tmp_path / "share"
    ok = {"status": "success", "run_id": "r1", "repo": "org/task", "run_dir": str(rd)}
    assert L.share_run(_cfg(tmp_path, artifact_share=str(share)), ok) is None           # 기본: 실패만
    assert L.share_run(_cfg(tmp_path), {**ok, "status": "error"}) is None                # 공용 폴더 없음
    old = share / "org__task" / "old"
    old.mkdir(parents=True)
    t = time.time() - 40 * 86400
    os.utime(old, (t, t))
    assert L.share_run(_cfg(tmp_path, artifact_share=str(share), share_on="always"), ok)
    assert not old.exists()


def test_task_env_from_environment_is_json(monkeypatch):
    monkeypatch.setenv("A360PY_TASK_ENV", '{"A360KIT_HEADLESS": "1"}')
    assert L._config()["task_env"] == {"A360KIT_HEADLESS": "1"}


def test_baseline_saved_on_success_and_attached_on_failure(tmp_path):
    cfg = _cfg(tmp_path)
    steps = [{"name": "메뉴 선택", "status": "success", "screen": {"web": {"title": "청구서 조회"}}}]
    ok_dir, bad_dir = tmp_path / "runs" / "ok", tmp_path / "runs" / "bad"
    ok_dir.mkdir(parents=True)
    bad_dir.mkdir(parents=True)
    L.keep_baseline(cfg, {"status": "success", "repo": "org/task", "tag": "release/1.0.0", "run_id": "ok",
                          "run_dir": str(ok_dir), "steps": steps})
    L.keep_baseline(cfg, {"status": "error", "repo": "org/task", "run_id": "bad", "run_dir": str(bad_dir)})
    saved = json.loads((bad_dir / "baseline.json").read_text(encoding="utf-8"))
    assert saved["run_id"] == "ok" and saved["tag"] == "release/1.0.0" and saved["steps"] == steps


def test_stdin_mode_writes_result_file(tmp_path):
    """자체 A360 패키지 방식: 입력은 표준 입력, 결과는 A360PY_OUT 파일 (한글·긴 입력 그대로)."""
    import subprocess
    import sys
    out = tmp_path / "out.json"
    env = {**os.environ, "A360PY_OUT": str(out), "A360PY_HOME": str(tmp_path / "home"),
           "A360PY_GITHUB_API": "http://127.0.0.1:9"}
    arg = {"repo": "org/없는과제", "tag": "latest", "entry": "main.py", "inputs": {"메모": "가" * 100000}}
    p = subprocess.run([sys.executable, "-X", "utf8", str(Path(L.__file__)), "--stdin"],
                       input=json.dumps(arg, ensure_ascii=False).encode("utf-8"), env=env, capture_output=True,
                       timeout=120)
    assert p.returncode == 1
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["status"] == "error" and res["summary"].startswith("error")
    assert p.stdout.strip() == b""  # 결과는 파일로만

    bad = subprocess.run([sys.executable, str(Path(L.__file__)), "--stdin"], input=b"not json",
                         env=env, capture_output=True, timeout=60)
    assert bad.returncode == 1
    assert "JSON" in json.loads(out.read_text(encoding="utf-8"))["error"]["message"]
