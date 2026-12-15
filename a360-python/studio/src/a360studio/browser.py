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
        self._dl_wait: list[Any] = []
        self.saved_downloads: list[str] = []  # 사람이 내려받아 저장된 파일 경로 (화면에 알려 주려고)
        self._pops: dict[Any, int] = {}  # 링크나 버튼으로 열린 새 창 -> 번호 (그 창을 연 대상의 조작으로 기록한다)
        self.front: str | None = name  # 사람이 마지막으로 만진 탭
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(**launch_options(headless, channel))
        self.context = self._browser.new_context()
        self.context.expose_binding("__a360rec", self._on_event)
        self.context.add_init_script(_JS)
        self.page = self.context.new_page()
        self.context.on("page", self._on_page)
        self.context.on("dialog", self._on_dialog)
        self.page.on("framenavigated", self._on_nav)
        self._watch_download(self.page)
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
        self._watch_download(page)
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
            if source.get("page") in self._pops:
                ev["popup"] = self._pops[source.get("page")]
        elif self._names:
            return  # 링크로 열린 새 창(팝업) 안의 조작: 아직 코드로 만들지 못하니 섞이지 않게 버린다 (경고는 따로 남는다)
        ev["seq"] = len(self.events)
        self.events.append(ev)

    def _on_nav(self, frame: Any) -> None:
        page = frame.page
        if page in self._pops:
            return  # 새 창 안의 화면 이동은 본 화면의 이동으로 치지 않는다
        if (page == self.page or page in self._names) and frame == page.main_frame and frame.url not in ("about:blank", ""):
            ev = {"kind": "nav", "url": frame.url, "t": int(time.time() * 1000), "seq": len(self.events)}
            if page in self._names:
                ev["target"] = self._names[page]
            self.events.append(ev)

    def _on_dialog(self, dialog: Any) -> None:
        """사이트의 알림/확인 창(alert, confirm). 그냥 두면 Playwright가 '취소'로 닫아 버려 저장이 안 된다.

        '확인'으로 답하고 기록한다. 만든 스크립트도 실행 때 '확인'으로 답한다 (a360kit.web).
        """
        ev = {"kind": "dialog", "type": dialog.type, "message": dialog.message, "t": int(time.time() * 1000),
              "seq": len(self.events)}
        try:
            name = self._names.get(dialog.page)
            if name:
                ev["target"] = name
        except Exception:
            pass
        try:
            dialog.accept()
        except Exception:
            pass
        self.events.append(ev)

    def _on_page(self, page: Any) -> None:
        if page != getattr(self, "page", None) and not self._opening:
            ev = {"kind": "popup", "url": page.url, "t": int(time.time() * 1000), "seq": len(self.events)}
            try:
                name = self._names.get(page.opener())
            except Exception:
                name = None
            if name:  # 어느 대상에서 열린 창인지 안다: 그 대상의 새 창으로 기록한다
                self._pops[page] = len(self._pops) + 1
                self._names[page] = name
                ev.update(target=name, popup=self._pops[page])
                self._watch_download(page)
            self.events.append(ev)

    def _watch_download(self, page: Any) -> None:
        def on_download(d: Any) -> None:
            ev = {"kind": "download", "name": d.suggested_filename, "t": int(time.time() * 1000), "seq": len(self.events)}
            if page in self._names:
                ev["target"] = self._names[page]
            if page in self._pops:
                ev["popup"] = self._pops[page]
            self.events.append(ev)
            self._dl_wait.append(d)  # 저장은 pump에서 한다 (이벤트 처리 중에는 기다리는 호출을 못 한다)

        page.on("download", on_download)

    def _save_downloads(self) -> None:
        """사람이 내려받은 파일을 원래 이름으로 내려받기 폴더에 저장한다.

        그냥 두면 Playwright가 임시 폴더에 이름도 확장자도 없는 파일로 두어서 엑셀 같은 프로그램으로 열 수 없다."""
        while self._dl_wait:
            d = self._dl_wait.pop(0)
            try:
                folder = Path(os.environ.get("A360STUDIO_DOWNLOAD_DIR") or Path.home() / "Downloads")
                folder.mkdir(parents=True, exist_ok=True)
                name = Path(d.suggested_filename or "download").name
                path, n = folder / name, 1
                while path.exists():
                    path = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
                    n += 1
                d.save_as(str(path))
                self.saved_downloads.append(str(path))
            except Exception:
                pass  # 취소했거나 실패한 내려받기

    # ---- 도우미 -----------------------------------------------------------
    def alive(self, name: str) -> bool:
        """이 대상의 탭이 아직 열려 있는지."""
        try:
            page = self.tabs.get(name)
            return page is not None and not page.is_closed() and self._browser.is_connected()
        except Exception:
            return False

    @property
    def closed(self) -> bool:
        """브라우저가 닫혔거나 탭이 하나도 안 남았을 때만 닫힌 것이다. 탭 하나만 닫았으면 남은 탭으로 옮긴다."""
        try:
            if not self._browser.is_connected():
                return True
            if self.page.is_closed():
                live = [p for p in (list(self.tabs.values()) or self.context.pages) if not p.is_closed()]
                if not live:
                    return True
                self.page = live[0]
            return False
        except Exception:
            return True

    def pump(self, ms: int = 200) -> None:
        """Playwright 동기 API는 다른 호출을 하는 동안에만 이벤트를 받는다. 기다리는 동안 계속 불러 준다."""
        if not self.closed:
            try:
                self.page.wait_for_timeout(ms)
            except Exception:
                pass
            self._save_downloads()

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
