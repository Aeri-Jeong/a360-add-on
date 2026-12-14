"""스튜디오 앱 서버. 사용자 PC 안에서만 열린다 (127.0.0.1). 화면은 web/ 폴더의 HTML 한 장.

    python -m a360studio            앱 창 열기 (Edge 앱 모드)
    python -m a360studio app --port 8765 --no-window

보안: 이 PC의 다른 웹 페이지가 몰래 명령을 보내지 못하도록, 실행할 때마다 새 열쇠(token)를 만들어
화면에만 넣어 주고 모든 /api 요청에서 확인한다.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from . import __version__, brains
from .engine import Engine

WEB = Path(__file__).with_name("web")
_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
          ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}
CONFIG_KEYS = {"llm", "order", "inhouse", "api", "claude", "opencode"}


def user_config_path() -> Path:
    return Path.home() / ".a360studio.json"


def make_server(engine: Engine, host: str = "127.0.0.1", port: int = 0) -> tuple[http.server.ThreadingHTTPServer, str]:
    token = secrets.token_urlsafe(24)

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj: Any, code: int = 200) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

        def _authorized(self) -> bool:
            if self.headers.get("X-Studio-Token") != token:
                self._json({"error": "열쇠가 맞지 않습니다. 앱을 다시 여세요."}, 403)
                return False
            return True

        def _body(self) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 5_000_000:
                raise ValueError("요청이 너무 큽니다")
            return json.loads(self.rfile.read(n) or b"{}") if n else {}

        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                html = (WEB / "index.html").read_text(encoding="utf-8")
                html = html.replace("__TOKEN__", token).replace("__VERSION__", __version__)
                self._send(200, html.encode("utf-8"), _TYPES[".html"])
                return
            if not path.startswith("/api/"):
                f = (WEB / path.lstrip("/")).resolve()
                if f.parent == WEB.resolve() and f.is_file() and f.suffix in _TYPES:
                    self._send(200, f.read_bytes(), _TYPES[f.suffix])
                else:
                    self._send(404, b"not found", "text/plain")
                return
            if not self._authorized():
                return
            if path == "/api/state":
                srv.last_seen = time.monotonic()  # 화면이 열려 있다는 신호 (창을 닫으면 끊긴다)
                self._json(engine.snapshot())
            elif path == "/api/shot":
                png = engine.shot()
                self._send(200, png, "image/png") if png else self._send(404, b"", "image/png")
            elif path == "/api/fail_shot":
                png = engine.fail_shot()
                self._send(200, png, "image/png") if png else self._send(404, b"", "image/png")
            elif path == "/api/hosts":
                from . import author

                self._json({"hosts": author.read_hosts(), "path": str(author.hosts_path())})
            elif path == "/api/config":
                cfg, where = brains.load_config()
                self._json({"config": {k: v for k, v in cfg.items() if k in CONFIG_KEYS}, "path": str(where or ""),
                            "save_path": str(user_config_path()), "found": [n for n, _ in brains.candidates(cfg)],
                            "env_api": bool(os.environ.get("A360KIT_LLM_BASE_URL"))})
            else:
                self._json({"error": "없는 주소"}, 404)

        def do_POST(self) -> None:
            if not self._authorized():
                return
            path = self.path.split("?")[0]
            try:
                body = self._body()
                if path.startswith("/api/cmd/"):
                    engine.submit(path.rsplit("/", 1)[-1], body)
                    self._json({"ok": True})
                elif path == "/api/config":
                    cfg = {k: v for k, v in (body.get("config") or {}).items() if k in CONFIG_KEYS}
                    p = user_config_path()
                    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
                    engine.brain = None
                    self._json({"ok": True, "path": str(p)})
                elif path == "/api/hosts":
                    from . import author

                    hosts = [str(h).strip() for h in (body.get("hosts") or []) if str(h).strip()]
                    bad = [h for h in hosts if not re.fullmatch(r"[A-Za-z0-9*?._-]+", h)]
                    if bad:
                        raise ValueError(f"주소 표기가 맞지 않습니다: {', '.join(bad)} (예: *.aeri.net, erp.aeri.net, 10.20.*.*)")
                    p = author.hosts_path()
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text("\n".join(hosts) + ("\n" if hosts else ""), encoding="utf-8")
                    self._json({"ok": True, "path": str(p), "hosts": hosts})
                elif path == "/api/open_folder":
                    st = engine.snapshot()
                    folder = (st.get("project") or {}).get("out")
                    if folder and Path(folder).is_dir():
                        _open_folder(Path(folder))
                    self._json({"ok": True})
                else:
                    self._json({"error": "없는 주소"}, 404)
            except KeyError as exc:
                self._json({"error": f"없는 명령: {exc}"}, 404)
            except Exception as exc:
                self._json({"error": f"{type(exc).__name__}: {exc}"}, 400)

    srv = http.server.ThreadingHTTPServer((host, port), H)
    srv.daemon_threads = True
    srv.last_seen = 0.0  # type: ignore[attr-defined]
    return srv, token


def _open_folder(p: Path) -> None:
    if os.name == "nt":
        os.startfile(str(p))  # type: ignore[attr-defined]
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", str(p)])


def _free_port(prefer: int) -> int:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", prefer))
            return prefer
        except OSError:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]


def _edge() -> str | None:
    for c in ("msedge", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        p = shutil.which(c) or (c if Path(c).is_file() else None)
        if p:
            return p
    return None


def open_window(url: str) -> None:
    """Edge 앱 모드: 주소창 없는 앱 창으로 연다. Edge가 없으면 기본 브라우저."""
    edge = _edge()
    if edge:
        subprocess.Popen([edge, f"--app={url}", "--window-size=1400,900"])
    else:
        webbrowser.open(url)


def run_app(port: int = 8765, window: bool = True, headless: bool = False, channel: str | None = None) -> int:
    engine = Engine(headless=headless, channel=channel)
    srv, _ = make_server(engine, port=_free_port(port))
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"A360 스튜디오 {__version__}: {url}", flush=True)
    print("이 창을 닫으면 스튜디오가 꺼집니다.", flush=True)
    if window:
        threading.Timer(0.5, open_window, args=(url,)).start()

        def watchdog() -> None:
            # 아이콘으로 켜면 검은 창이 없으므로, 앱 창을 닫고 1분이 지나면 스스로 꺼진다
            while True:
                time.sleep(5)
                seen = srv.last_seen  # type: ignore[attr-defined]
                if seen and time.monotonic() - seen > 60:
                    srv.shutdown()
                    return

        threading.Thread(target=watchdog, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
    return 0


def make_shortcut() -> int:
    """바탕화면에 'A360 스튜디오' 아이콘을 만든다 (Windows)."""
    if os.name != "nt":
        print("바탕화면 아이콘은 Windows에서만 만듭니다.")
        return 1
    desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
    lnk = desktop / "A360 스튜디오.lnk"
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = pyw if pyw.exists() else Path(sys.executable)
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
          f"$s.TargetPath='{exe}';$s.Arguments='-m a360studio app';"
          f"$s.WorkingDirectory='{Path.home()}';$s.Description='A360 새 과제 개발 도구';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    print(f"바탕화면에 아이콘을 만들었습니다: {lnk}")
    return 0
