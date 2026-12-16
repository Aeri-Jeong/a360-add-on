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
from .errors import BusinessError, ScreenMismatchError, stop_before_critical
from .selectors import SelectorProvider, to_playwright

# 셀렉터 저장소 키 형식: 시스템.화면.요소 (예: ERP.login.user_id)
_STORE_KEY = re.compile(r"^[A-Za-z][\w-]*\.[\w-]+\.[\w-]+$")


def default_timeout_ms() -> int:
    """요소나 화면을 기다리는 기본 시간. 느린 사내 시스템이면 Runner 환경 변수 A360KIT_TIMEOUT_MS로 늘린다."""
    try:
        return max(500, int(os.environ.get("A360KIT_TIMEOUT_MS", "15000")))
    except ValueError:
        return 15000


def _watch_dialogs(ctx: TaskContext, raw: Any) -> None:
    """사이트가 띄우는 알림/확인 창(alert, confirm)에 답한다.

    아무것도 안 하면 Playwright가 '취소'로 닫아서 "저장하시겠습니까?"가 조용히 취소된다.
    기본은 '확인'. 환경 변수 A360KIT_DIALOGS=dismiss면 '취소'. 뜬 창의 글은 로그(dialog)에 남는다.
    """
    def on_dialog(dialog: Any) -> None:
        accept = os.environ.get("A360KIT_DIALOGS", "accept").lower() != "dismiss"
        try:
            ctx.log.info("dialog", type=dialog.type, message=dialog.message, answer="accept" if accept else "dismiss")
            dialog.accept() if accept else dialog.dismiss()
        except Exception:
            pass

    raw.on("dialog", on_dialog)


def _tab_capturer(raw: Any, n: int) -> Any:
    def capture(c: TaskContext, step_name: str) -> list[Path]:
        safe = "".join(ch if ch.isalnum() else "_" for ch in step_name)[:40]
        out: list[Path] = []
        try:
            if raw.is_closed():
                return out
            shot = c.artifact_path(f"fail_{safe}_tab{n}.png")
            raw.screenshot(path=str(shot), full_page=True)
            out.append(shot)
            html = c.artifact_path(f"fail_{safe}_tab{n}.html")
            html.write_text(raw.content(), encoding="utf-8")
            out.append(html)
        except Exception as exc:
            c.log.warning("tab_capture_failed", error=str(exc))
        return out

    return capture


class Page:
    def __init__(self, ctx: TaskContext, raw: Any, selectors: SelectorProvider | None):
        self.ctx, self.raw, self.selectors = ctx, raw, selectors

    def locate(self, key_or_selector: str, timeout_ms: int | None = None, critical: bool = False):
        """저장소 키면 후보 중 화면에 보이는 것을 고르고, 아니면 Playwright 셀렉터로 그대로 쓴다.

        timeout_ms를 안 주면 기본 대기 시간(환경 변수 A360KIT_TIMEOUT_MS, 기본 15초)만큼 기다린다.
        후보를 차례로 나눠 기다리지 않고, 전체 시간 동안 모든 후보를 같이 지켜본다 (느린 화면에서 헛되이 실패하지 않게).
        """
        _focus_video(self.raw)
        import time as _t

        if self.selectors is None or not _STORE_KEY.match(key_or_selector):
            return self.raw.locator(key_or_selector)
        if timeout_ms is None:
            timeout_ms = default_timeout_ms()
        entry = self.selectors.get(key_or_selector)
        deadline = _t.monotonic() + timeout_ms / 1000
        locs: list[Any] = []

        def seen() -> int | None:
            nonlocal locs
            locs = self._locs(entry)  # iframe은 늦게 뜰 수 있어 볼 때마다 다시 찾는다
            for i, loc in enumerate(locs):
                try:
                    if loc is not None and loc.is_visible():
                        return i
                except Exception:
                    continue
            return None

        while True:
            i = seen()
            if i is not None and i > 0:  # 화면이 그려지는 중일 수 있다. 잠깐 뒤 1순위가 보이는지 한 번 더 본다
                _t.sleep(0.3)
                i = seen() or i
            if i is not None:
                if i > 0:  # 1순위 셀렉터가 깨졌다는 신호. 셀렉터 저장소 갱신 후보로 기록
                    cand = entry.candidates[i]
                    self.ctx.log.warning("selector_fallback", key=entry.key, used=cand, rank=i)
                    self._report(entry.key, "fallback", {"rank": i, "used": cand, "url": self.raw.url})
                return locs[i]
            if _t.monotonic() >= deadline:
                break
            _t.sleep(0.1)
        if entry.frame:
            raise LookupError(f"셀렉터 '{entry.key}'를 iframe({entry.frame}) 안에서 찾지 못했습니다.")
        return self._heal(entry, critical)

    def _locs(self, entry: Any) -> list[Any]:
        """후보마다 Locator 하나. 요소가 iframe 안에 있으면(entry.frame) 주소가 맞는 iframe 안에서 찾는다."""
        root: Any = self.raw
        if getattr(entry, "frame", ""):
            root = next((f for f in self.raw.frames if f != self.raw.main_frame and entry.frame in f.url), None)
            if root is None:
                return [None for _ in entry.candidates]
        return [root.locator(to_playwright(c)).first for c in entry.candidates]

    def _entry(self, key: str) -> Any:
        if self.selectors is None or not _STORE_KEY.match(key):
            return None
        return self.selectors.get(key)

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
               visible: str | None = None, value: tuple[str, str] | None = None, timeout_ms: int | None = None) -> None:
        """지금 화면이 기대한 화면인지 확인한다. 아니면 ScreenMismatchError로 그 자리에서 멈춘다.

        앞 단계에서 잘못 선택해 엉뚱한 화면으로 들어온 채 몇 줄 뒤에서 엉뚱한 오류가 나는 것을 막는다.
        LLM을 쓰지 않는 일반 검사다. 주어진 조건만 확인한다.
            url     주소에 이 글자가 들어 있어야 함 (re: 로 시작하면 정규식)
            title   탭 제목에 이 글자가 들어 있어야 함 (re: 로 시작하면 정규식)
            text    화면 어딘가에 이 글자가 보여야 함
            visible 이 셀렉터 키(또는 셀렉터)의 요소가 보여야 함
            value   (셀렉터 키, 값): 입력칸이나 선택 상자의 현재 값이 이것이어야 함. 예: 회사 코드를 제대로 골랐는지
        """
        _focus_video(self.raw)
        import time as _t

        def match(want: str, got: str) -> bool:
            return bool(re.search(want[3:], got)) if want.startswith("re:") else want in got

        if timeout_ms is None:
            timeout_ms = default_timeout_ms()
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

    def click(self, key: str, critical: bool = False, timeout_ms: int | None = None, **kw: Any) -> None:
        """critical=True: 제출, 승인처럼 되돌릴 수 없는 클릭. 자동 복구 기준이 더 엄격해진다."""
        loc = self.locate(key, timeout_ms=timeout_ms, critical=critical)
        if critical:
            stop_before_critical(key)  # TEST 실행에서는 여기서 멈춘다 (요소가 있는 것까지는 확인됨)
        loc.click(**kw)

    def fill(self, key: str, value: str, timeout_ms: int | None = None, **kw: Any) -> None:
        loc = self.locate(key, timeout_ms=timeout_ms)
        try:
            loc.fill(value, **kw)
        except Exception as exc:
            # Playwright 오류 글에는 넣으려던 값이 그대로 들어간다 (비밀번호일 수 있다). 값은 빼고 다시 알린다.
            first = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            if value:
                first = first.replace(str(value), "***")
            raise RuntimeError(f"'{key}' 칸에 값을 넣지 못했습니다: {first}") from None

    def text(self, key: str, timeout_ms: int | None = None) -> str:
        return self.locate(key, timeout_ms=timeout_ms).inner_text()

    def exists(self, key: str, timeout_ms: int = 2000) -> bool:
        """이 요소가 화면에 보이는지 (없어도 오류를 내지 않는다). '결과가 없으면 ...' 같은 갈림에 쓴다."""
        import time as _t

        entry = self._entry(key)
        deadline = _t.monotonic() + timeout_ms / 1000
        while True:
            for loc in ([self.raw.locator(key).first] if entry is None else self._locs(entry)):
                try:
                    if loc is not None and loc.is_visible():
                        return True
                except Exception:
                    pass
            if _t.monotonic() >= deadline:
                return False
            _t.sleep(0.1)

    def table(self, key: str, timeout_ms: int | None = None) -> list[list[str]]:
        """이 요소가 들어 있는 표 전체를 읽는다: 줄마다 칸 글자의 목록. (표가 아니면 그 요소의 글자 한 칸)"""
        return self.locate(key, timeout_ms=timeout_ms).evaluate(
            """el => { const t = el.closest('table');
                      if (!t) return [[(el.innerText || '').trim()]];
                      return Array.from(t.rows).map(r => Array.from(r.cells).map(c => (c.innerText || '').trim())); }""")

    def cell(self, key: str, match_col: str | int, match_value: str, timeout_ms: int | None = None) -> str:
        """표에서 줄을 찾아 읽는다: match_col 열(제목 글자 또는 왼쪽부터 번호)이 match_value인 줄의, key와 같은 열의 칸.

        key는 읽고 싶은 열의 아무 칸이면 된다 (녹화 때 누른 칸). 줄 순서가 바뀌어도 내용으로 찾는다.
        맞는 줄이 없으면 BusinessError(ROW_NOT_FOUND).
        """
        got = self.locate(key, timeout_ms=timeout_ms).evaluate(
            """(el, a) => { const td = el.closest('td,th'); const t = el.closest('table');
                  if (!td || !t) return {err: 'table'};
                  const rows = Array.from(t.rows); const ci = td.cellIndex;
                  const norm = (c) => ((c && c.innerText) || '').trim();
                  let mi = -1;
                  if (typeof a.col === 'number') mi = a.col - 1;
                  else for (const r of rows) { const i = Array.from(r.cells).findIndex(c => norm(c) === a.col); if (i >= 0) { mi = i; break; } }
                  if (mi < 0) return {err: 'col'};
                  for (const r of rows) { if (r.cells[mi] && norm(r.cells[mi]) === a.value && r.cells[ci]) return {text: norm(r.cells[ci])}; }
                  return {err: 'row'}; }""",
            {"col": match_col if isinstance(match_col, int) else str(match_col).strip(), "value": str(match_value).strip()})
        if got.get("err") == "table":
            raise ScreenMismatchError(f"표 안의 칸이 아닙니다: {key}")
        if got.get("err") == "col":
            raise ScreenMismatchError(f"표에 '{match_col}' 열이 없습니다: {key}")
        if got.get("err"):
            raise BusinessError(f"표에서 '{match_col}' 열이 찾는 값과 같은 줄이 없습니다: {key}", code="ROW_NOT_FOUND")
        return got["text"]

    def download(self, key: str, save_dir: str | Path | None = None, timeout_ms: int | None = None,
                 critical: bool = False) -> str:
        """이 요소를 눌러 파일을 내려받고, 저장한 파일 경로를 돌려준다. save_dir을 안 주면 실행 기록 폴더의 downloads."""
        loc = self.locate(key, timeout_ms=timeout_ms, critical=critical)
        if critical:
            stop_before_critical(key)
        with self.raw.expect_download(timeout=max(timeout_ms or 0, 60000)) as info:
            loc.click()
        d = info.value
        folder = Path(save_dir) if save_dir else self.ctx.artifacts_dir / "downloads"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (d.suggested_filename or "download")
        d.save_as(str(path))
        self.ctx.log.info("download", key=key, path=str(path))
        return str(path)

    def upload(self, key: str, path: str | Path | list[str], timeout_ms: int | None = None) -> None:
        """파일 선택 칸(input type=file)에 파일을 넣는다. 파일 고르기 창을 띄우지 않는다."""
        import time as _t

        from .data import latest  # 파일 이름에 *가 있으면 이름이 맞는 가장 최근 파일

        files = [str(latest(p)) for p in path] if isinstance(path, (list, tuple)) else str(latest(path))
        for f in ([files] if isinstance(files, str) else files):
            if not Path(f).is_file():
                raise FileNotFoundError(f"올릴 파일이 없습니다: {f}")
        entry = self._entry(key)
        deadline = _t.monotonic() + (timeout_ms or default_timeout_ms()) / 1000
        while True:  # 파일 칸은 보통 화면에 숨겨져 있다. 보이는지가 아니라 있는지만 본다
            for loc in ([self.raw.locator(key).first] if entry is None else self._locs(entry)):
                try:
                    if loc is not None and loc.count():
                        loc.set_input_files(files)
                        return
                except Exception:
                    continue
            if _t.monotonic() >= deadline:
                raise LookupError(f"파일 선택 칸 '{key}'를 화면에서 찾지 못했습니다.")
            _t.sleep(0.2)

    def click_popup(self, key: str, timeout_ms: int | None = None, critical: bool = False) -> "Page":
        """이 요소를 누르면 새 창(팝업, 새 탭)이 열릴 때: 누르고, 열린 창을 Page로 돌려준다."""
        loc = self.locate(key, timeout_ms=timeout_ms, critical=critical)
        if critical:
            stop_before_critical(key)
        with self.raw.expect_popup(timeout=timeout_ms or default_timeout_ms()) as info:
            loc.click()
        raw = info.value
        page = Page(self.ctx, raw, self.selectors)
        _watch_dialogs(self.ctx, raw)
        n = sum(1 for k in self.ctx._probes if k.startswith("web")) + 1
        self.ctx.add_capturer(_tab_capturer(raw, n))
        self.ctx.add_probe(f"web{n}", lambda: {"url": raw.url, "title": page._title()})
        return page

    def new_tab(self, url: str | None = None) -> "Page":
        """같은 브라우저에 새 탭을 연다 (로그인 상태를 같이 쓴다). 여러 사이트를 오가는 과제에서 사이트마다 탭 하나."""
        raw = self.raw.context.new_page()
        page = Page(self.ctx, raw, self.selectors)
        _watch_dialogs(self.ctx, raw)
        n = sum(1 for k in self.ctx._probes if k.startswith("web")) + 1

        self.ctx.add_capturer(_tab_capturer(raw, n))
        self.ctx.add_probe(f"web{n}", lambda: {"url": raw.url, "title": page._title()})
        if url:
            raw.goto(url)
        return page

    def __getattr__(self, name: str) -> Any:  # goto, wait_for_load_state 등은 원래 Page로 위임
        return getattr(self.raw, name)


def _focus_video(raw: Any) -> None:
    """TEST 영상: 지금 조작하는 탭의 화면을 담게 한다 (영상을 안 찍을 때는 아무 일도 하지 않는다)."""
    rec = getattr(raw.context, "_a360_recorder", None)
    if rec is not None:
        rec.focus(raw)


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
    # 스튜디오의 TEST 실행: 브라우저 화면을 영상으로 남긴다 (끝까지 성공한 TEST만 과제 폴더에 둔다). 브라우저를 닫을 때 파일이 완성된다
    recorder = None
    video_dir = os.environ.get("A360KIT_RECORD_VIDEO_DIR")
    if video_dir and browser == "chromium":
        from .video import ScreenRecorder

        n_video = len(list(Path(video_dir).glob("*.avi"))) + 1 if Path(video_dir).is_dir() else 1
        recorder = ScreenRecorder(bctx, Path(video_dir) / f"screen_{n_video}.avi")
        bctx._a360_recorder = recorder
    if trace:
        bctx.tracing.start(screenshots=True, snapshots=True, sources=False)
    raw = bctx.new_page()
    page = Page(ctx, raw, selectors)
    _watch_dialogs(ctx, raw)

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
            if recorder is not None:
                recorder.close()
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
