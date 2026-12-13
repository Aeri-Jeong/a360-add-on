"""녹화기가 심어진 브라우저 세션. 시연 녹화(record)와 말로 지시하기(guide)가 같이 쓴다."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from a360kit.healing import COLLECT_JS

_JS = (Path(__file__).with_name("recorder.js").read_text(encoding="utf-8")
       .replace("/*COLLECT_JS*/", COLLECT_JS.strip()))


def launch_options(headless: bool = False, channel: str | None = None) -> dict[str, Any]:
    """a360kit.web.open과 같은 규칙으로 브라우저를 고른다 (Windows는 Edge, 환경 변수로 덮어쓰기)."""
    env_headless = os.environ.get("A360KIT_HEADLESS")
    if env_headless is not None:
        headless = env_headless.lower() in ("1", "true", "yes", "on")
    opts: dict[str, Any] = {"headless": headless}
    exe = os.environ.get("A360KIT_BROWSER_EXECUTABLE")
    channel = os.environ.get("A360KIT_BROWSER_CHANNEL") or channel
    if exe:
        opts["executable_path"] = exe
    elif channel:
        opts["channel"] = channel
    elif os.name == "nt":
        opts["channel"] = "msedge"
    return opts


class Session:
    """브라우저 하나 + 녹화 이벤트 목록.

    events 항목 kind: click | input | select | press (화면에서 온 것), nav (주소 바뀜), popup (새 창),
    expect (guide에서 넣은 확인)
    """

    kind = "web"

    def __init__(self, url: str | None = None, *, headless: bool = False, channel: str | None = None,
                 events: list[dict[str, Any]] | None = None, name: str | None = None):
        from playwright.sync_api import sync_playwright

        self.events: list[dict[str, Any]] = [] if events is None else events
        self.tabs: dict[str, Any] = {}  # 대상 이름 -> 탭. 여러 사이트를 한 브라우저의 탭으로 연다 (로그인 상태를 같이 씀)
        self._names: dict[Any, str] = {}
        self._opening = False
        self.front: str | None = name  # 사람이 마지막으로 만진 탭
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(**launch_options(headless, channel))
        self.context = self._browser.new_context()
        self.context.expose_binding("__a360rec", self._on_event)
        self.context.add_init_script(_JS)
        self.page = self.context.new_page()
        self.context.on("page", self._on_page)
        self.page.on("framenavigated", self._on_nav)
        if name:
            self.tabs[name] = self.page
            self._names[self.page] = name
        if url:
            self.page.goto(url)

    def open_tab(self, name: str, url: str) -> None:
        """새 탭으로 다른 사이트를 연다. 그 탭에서 한 조작에는 target=name이 붙는다."""
        self._opening = True
        try:
            page = self.context.new_page()
        finally:
            self._opening = False
        self.tabs[name] = page
        self._names[page] = name
        page.on("framenavigated", self._on_nav)
        self.page = page
        page.goto(url)

    def use(self, name: str) -> None:
        """이 탭을 앞으로 가져와서 지금부터의 조작 대상으로 삼는다."""
        self.page = self.tabs[name]
        try:
            self.page.bring_to_front()
        except Exception:
            pass

    # ---- 이벤트 수신 -------------------------------------------------------
    def _on_event(self, source: dict[str, Any], ev: dict[str, Any]) -> None:
        frame = source.get("frame")
        if not ev.get("top") and frame is not None:
            ev["frame_url"] = frame.url
        name = self._names.get(source.get("page"))
        if name:
            ev["target"] = name
            self.front = name
        ev["seq"] = len(self.events)
        self.events.append(ev)

    def _on_nav(self, frame: Any) -> None:
        page = frame.page
        if (page == self.page or page in self._names) and frame == page.main_frame and frame.url not in ("about:blank", ""):
            ev = {"kind": "nav", "url": frame.url, "t": int(time.time() * 1000), "seq": len(self.events)}
            if page in self._names:
                ev["target"] = self._names[page]
            self.events.append(ev)

    def _on_page(self, page: Any) -> None:
        if page != getattr(self, "page", None) and not self._opening:
            self.events.append({"kind": "popup", "url": page.url, "t": int(time.time() * 1000), "seq": len(self.events)})

    # ---- 도우미 -----------------------------------------------------------
    @property
    def closed(self) -> bool:
        try:
            return self.page.is_closed() or not self._browser.is_connected()
        except Exception:
            return True

    def pump(self, ms: int = 200) -> None:
        """Playwright 동기 API는 다른 호출을 하는 동안에만 이벤트를 받는다. 기다리는 동안 계속 불러 준다."""
        if not self.closed:
            try:
                self.page.wait_for_timeout(ms)
            except Exception:
                pass

    def settle(self) -> None:
        """조작 직후 화면 이동과 녹화 이벤트가 다 들어오도록 잠깐 기다린다."""
        self.pump(300)
        try:
            self.page.wait_for_load_state("load", timeout=10000)
        except Exception:
            pass
        self.pump(300)

    def elements(self) -> list[dict[str, Any]]:
        """지금 화면의 조작 가능한 요소 목록 (a360kit 자동 복구와 같은 수집). 각 요소에 data-a360kit-idx 표식이 달린다."""
        return self.page.evaluate(COLLECT_JS)

    def location(self) -> str:
        return self.page.url

    def screenshot(self) -> bytes | None:
        return self.page.screenshot(type="png")

    def title(self) -> str:
        try:
            return self.page.title()
        except Exception:
            return ""

    def close(self) -> None:
        try:
            self._browser.close()
        except Exception:
            pass
        try:
            self._pw.stop()
        except Exception:
            pass
