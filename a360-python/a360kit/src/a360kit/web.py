"""Playwright 브라우저 헬퍼. 실패 시 스크린샷, HTML, trace를 자동으로 남긴다.

    from a360kit import web
    page = web.open(ctx, "https://erp.internal", selectors=FileSelectorProvider("selectors.json"))
    page.fill("ERP.login.user_id", ctx.secret("ERP").user)
    page.click("ERP.login.submit")

설치: pip install "a360kit[web]" && python -m playwright install chromium
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from .context import TaskContext
from .errors import ScreenMismatchError
from .selectors import SelectorProvider, to_playwright

# 셀렉터 저장소 키 형식: 시스템.화면.요소 (예: ERP.login.user_id)
_STORE_KEY = re.compile(r"^[A-Za-z][\w-]*\.[\w-]+\.[\w-]+$")


class Page:
    def __init__(self, ctx: TaskContext, raw: Any, selectors: SelectorProvider | None):
        self.ctx, self.raw, self.selectors = ctx, raw, selectors

    def locate(self, key_or_selector: str, timeout_ms: int = 5000, critical: bool = False):
        """저장소 키면 후보를 순서대로 시도하고, 아니면 Playwright 셀렉터로 그대로 쓴다."""
        if self.selectors is None or not _STORE_KEY.match(key_or_selector):
            return self.raw.locator(key_or_selector)
        entry = self.selectors.get(key_or_selector)
        per_try = max(500, timeout_ms // max(1, len(entry.candidates)))
        for i, cand in enumerate(entry.candidates):
            loc = self.raw.locator(to_playwright(cand))
            try:
                loc.first.wait_for(state="visible", timeout=per_try)
            except Exception:
                continue
            if i > 0:  # 1순위 셀렉터가 깨졌다는 신호. 셀렉터 저장소 갱신 후보로 기록
                self.ctx.log.warning("selector_fallback", key=entry.key, used=cand, rank=i)
                self._report(entry.key, "fallback", {"rank": i, "used": cand, "url": self.raw.url})
            return loc.first
        return self._heal(entry, critical)

    def _heal(self, entry: Any, critical: bool):
        from . import healing

        n = len(entry.candidates)
        mode = os.environ.get("A360KIT_HEALING", "on").lower()
        if mode in ("off", "0", "false") or not entry.fingerprint:
            raise LookupError(f"셀렉터 '{entry.key}'의 후보 {n}개가 모두 화면에서 찾히지 않습니다.")
        res = healing.decide(entry.fingerprint, healing.collect(self.raw), critical=critical)
        event = {"key": entry.key, "critical": critical, "url": self.raw.url, **res.to_dict()}
        self.ctx.healing_events.append(event)
        if not res.healed:
            self.ctx.log.error("selector_heal_failed", **event)
            self._report(entry.key, "not_found", event)
            raise LookupError(f"셀렉터 '{entry.key}'의 후보 {n}개가 모두 실패했고 자동 복구도 하지 않았습니다: {res.why_not}")
        self.ctx.log.warning("selector_healed", **event)
        self._report(entry.key, "healed", event)
        return self.raw.locator(res.selector)

    def _report(self, key: str, event: str, detail: dict[str, Any]) -> None:
        """셀렉터 저장소가 이벤트를 받는 Provider(ApiSelectorProvider)면 알려 준다."""
        report = getattr(self.selectors, "report", None)
        if report is None:
            return
        report({"element_key": key, "run_id": self.ctx.run_id, "event": event, "detail": detail,
                "repo": os.environ.get("A360KIT_REPO") or self.ctx.task_name, "tag": os.environ.get("A360KIT_TAG")})

    def expect(self, *, url: str | None = None, title: str | None = None, text: str | None = None,
               visible: str | None = None, value: tuple[str, str] | None = None, timeout_ms: int = 5000) -> None:
        """지금 화면이 기대한 화면인지 확인한다. 아니면 ScreenMismatchError로 그 자리에서 멈춘다.

        앞 단계에서 잘못 선택해 엉뚱한 화면으로 들어온 채 몇 줄 뒤에서 엉뚱한 오류가 나는 것을 막는다.
        LLM을 쓰지 않는 일반 검사다. 주어진 조건만 확인한다.
            url     주소에 이 글자가 들어 있어야 함 (re: 로 시작하면 정규식)
            title   탭 제목에 이 글자가 들어 있어야 함 (re: 로 시작하면 정규식)
            text    화면 어딘가에 이 글자가 보여야 함
            visible 이 셀렉터 키(또는 셀렉터)의 요소가 보여야 함
            value   (셀렉터 키, 값): 입력칸이나 선택 상자의 현재 값이 이것이어야 함. 예: 회사 코드를 제대로 골랐는지
        """
        import time as _t

        def match(want: str, got: str) -> bool:
            return bool(re.search(want[3:], got)) if want.startswith("re:") else want in got

        deadline = _t.monotonic() + timeout_ms / 1000
        while True:
            problems: list[str] = []
            actual: dict[str, Any] = {"url": self.raw.url, "title": self._title()}
            if url is not None and not match(url, actual["url"]):
                problems.append(f"주소에 '{url}'가 없음")
            if title is not None and not match(title, actual["title"]):
                problems.append(f"제목에 '{title}'가 없음")
            if text is not None:
                try:
                    self.raw.get_by_text(text).first.wait_for(state="visible", timeout=200)
                except Exception:
                    problems.append(f"화면에 '{text}' 글자가 보이지 않음")
            if visible is not None:
                try:
                    loc = self.locate(visible, timeout_ms=500)
                    getattr(loc, "first", loc).wait_for(state="visible", timeout=200)
                except Exception:
                    problems.append(f"'{visible}' 요소가 보이지 않음")
            if value is not None:
                try:
                    got = self.locate(value[0], timeout_ms=500).input_value()
                except Exception as exc:
                    got = f"(읽기 실패: {exc})"
                actual["value"] = got
                if got != value[1]:
                    problems.append(f"'{value[0]}' 값이 '{value[1]}'가 아니라 '{got}'")
            if not problems or _t.monotonic() >= deadline:
                break
            _t.sleep(0.25)
        expected = {k: v for k, v in (("url", url), ("title", title), ("text", text), ("visible", visible),
                                      ("value", list(value) if value else None)) if v is not None}
        if problems:
            self.ctx.log.error("screen_mismatch", expected=expected, actual=actual, problems=problems)
            raise ScreenMismatchError("기대한 화면이 아닙니다: " + "; ".join(problems) +
                                      f" (현재 주소 {actual['url']}, 제목 '{actual['title']}')", expected, actual)
        self.ctx.log.info("screen_ok", expected=expected)

    def _title(self) -> str:
        try:
            return self.raw.title()
        except Exception:
            return ""

    def click(self, key: str, critical: bool = False, **kw: Any) -> None:
        """critical=True: 제출, 승인처럼 되돌릴 수 없는 클릭. 자동 복구 기준이 더 엄격해진다."""
        self.locate(key, critical=critical).click(**kw)

    def fill(self, key: str, value: str, **kw: Any) -> None:
        self.locate(key).fill(value, **kw)

    def text(self, key: str) -> str:
        return self.locate(key).inner_text()

    def new_tab(self, url: str | None = None) -> "Page":
        """같은 브라우저에 새 탭을 연다 (로그인 상태를 같이 쓴다). 여러 사이트를 오가는 과제에서 사이트마다 탭 하나."""
        raw = self.raw.context.new_page()
        page = Page(self.ctx, raw, self.selectors)
        n = sum(1 for k in self.ctx._probes if k.startswith("web")) + 1

        def capture(c: TaskContext, step_name: str) -> list[Path]:
            safe = "".join(ch if ch.isalnum() else "_" for ch in step_name)[:40]
            out: list[Path] = []
            try:
                shot = c.artifact_path(f"fail_{safe}_tab{n}.png")
                raw.screenshot(path=str(shot), full_page=True)
                out.append(shot)
                html = c.artifact_path(f"fail_{safe}_tab{n}.html")
                html.write_text(raw.content(), encoding="utf-8")
                out.append(html)
            except Exception as exc:
                c.log.warning("tab_capture_failed", error=str(exc))
            return out

        self.ctx.add_capturer(capture)
        self.ctx.add_probe(f"web{n}", lambda: {"url": raw.url, "title": page._title()})
        if url:
            raw.goto(url)
        return page

    def __getattr__(self, name: str) -> Any:  # goto, wait_for_load_state 등은 원래 Page로 위임
        return getattr(self.raw, name)


def open(ctx: TaskContext, url: str | None = None, *, selectors: SelectorProvider | None = None,
         headless: bool = False, browser: str = "chromium", channel: str | None = None,
         trace: bool = True) -> Page:
    """channel="msedge"면 설치된 Edge, "chrome"이면 설치된 Chrome을 쓴다. browser="msedge"도 같은 뜻."""
    from playwright.sync_api import sync_playwright  # 선택 의존성

    pw = sync_playwright().start()
    if browser in ("msedge", "edge", "chrome"):
        channel, browser = ("msedge" if browser != "chrome" else "chrome"), "chromium"
    # Runner 환경 변수로 덮어쓰기: 무인 VDI에서 창 없이 돌리거나 사내 표준 브라우저를 강제할 때
    env_headless = os.environ.get("A360KIT_HEADLESS")
    if env_headless is not None:
        headless = env_headless.lower() in ("1", "true", "yes", "on")
    channel = os.environ.get("A360KIT_BROWSER_CHANNEL") or channel
    if not channel and browser == "chromium" and os.name == "nt" and not os.environ.get("A360KIT_BROWSER_EXECUTABLE"):
        channel = "msedge"  # Windows Runner에는 Playwright 내장 Chromium이 없고 Edge는 항상 있다
    opts: dict[str, Any] = {"headless": headless}
    if channel:
        opts["channel"] = channel
    if os.environ.get("A360KIT_BROWSER_EXECUTABLE"):
        opts.pop("channel", None)
        opts["executable_path"] = os.environ["A360KIT_BROWSER_EXECUTABLE"]
    br = getattr(pw, browser).launch(**opts)
    bctx = br.new_context()
    if trace:
        bctx.tracing.start(screenshots=True, snapshots=True, sources=False)
    raw = bctx.new_page()
    page = Page(ctx, raw, selectors)

    def capture(c: TaskContext, step_name: str) -> list[Path]:
        safe = "".join(ch if ch.isalnum() else "_" for ch in step_name)[:40]
        out: list[Path] = []
        shot = c.artifact_path(f"fail_{safe}.png")
        raw.screenshot(path=str(shot), full_page=True)
        out.append(shot)
        html = c.artifact_path(f"fail_{safe}.html")
        html.write_text(raw.content(), encoding="utf-8")
        out.append(html)
        if trace:
            tr = c.artifact_path("trace.zip")
            bctx.tracing.stop(path=str(tr))
            out.append(tr)
        return out

    def cleanup() -> None:
        try:
            br.close()
        finally:
            pw.stop()

    ctx.add_capturer(capture)
    ctx.add_cleanup(cleanup)
    n = sum(1 for k in ctx._probes if k.startswith("web"))  # 브라우저를 여러 개 열면 web, web2 ...
    ctx.add_probe("web" if n == 0 else f"web{n + 1}", lambda: {"url": raw.url, "title": page._title()})
    if url:
        raw.goto(url)
    return page
