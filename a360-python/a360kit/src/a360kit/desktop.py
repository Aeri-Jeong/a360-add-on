"""데스크톱 프로그램(Windows) 헬퍼. pywinauto의 UI Automation(UIA) 백엔드를 감싼다.

    from a360kit import desktop
    win = desktop.attach(ctx, title_re=".*전표 입력.*", selectors=provider)
    win.type("SAPGUI.voucher.amount", "15000")
    win.click("SAPGUI.voucher.save", critical=True)

셀렉터 저장소의 후보 형식 (type이 "uia", value는 JSON 문자열):
    {"type": "uia", "value": "{\\"auto_id\\": \\"btnSave\\", \\"control_type\\": \\"Button\\"}"}
    쓸 수 있는 조건: title, title_re, auto_id, control_type, class_name, found_index, best_match

설치: pip install "a360kit[desktop]"  (Windows 전용)
주의: 이 모듈의 후보 선택 로직은 자동 테스트로 확인했지만, 실제 Windows 화면 조작은 사내 PC에서 확인이 필요하다.
      UIA로 요소가 보이지 않는 화면(Curl 런타임 등)은 Accessibility Insights로 먼저 확인하고,
      안 보이면 이미지/OCR 방식으로 가야 한다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .context import TaskContext
from .errors import ScreenMismatchError
from .selectors import SelectorProvider

_STORE_KEY = re.compile(r"^[A-Za-z][\w-]*\.[\w-]+\.[\w-]+$")
def literal_keys(text: str) -> str:
    """type_keys에 글자 그대로 넣기. + ^ % ~ ( ) { } 는 특수 키로 읽히므로 감싼다."""
    return re.sub(r"[+^%~(){}]", lambda m: "{" + m.group(0) + "}", text or "")


ALLOWED = {"title", "title_re", "auto_id", "control_type", "class_name", "found_index", "best_match"}


def parse_criteria(value: str | dict[str, Any]) -> dict[str, Any]:
    """후보 값(JSON 문자열)을 pywinauto child_window 조건으로 바꾼다. 허용하지 않은 조건은 거부한다."""
    crit = json.loads(value) if isinstance(value, str) else dict(value)
    if not isinstance(crit, dict) or not crit:
        raise ValueError(f"uia 후보는 비어 있지 않은 JSON 객체여야 합니다: {value!r}")
    bad = set(crit) - ALLOWED
    if bad:
        raise ValueError(f"uia 후보에 쓸 수 없는 조건: {sorted(bad)} (허용: {sorted(ALLOWED)})")
    return crit


class Window:
    def __init__(self, ctx: TaskContext, spec: Any, selectors: SelectorProvider | None = None):
        self.ctx, self.spec, self.selectors = ctx, spec, selectors

    def locate(self, key_or_criteria: str | dict[str, Any], timeout_s: float = 5.0) -> Any:
        """저장소 키면 uia 후보를 순서대로 시도한다. dict나 JSON 문자열이면 조건으로 그대로 쓴다."""
        if isinstance(key_or_criteria, dict) or not (self.selectors and _STORE_KEY.match(key_or_criteria)):
            spec = self.spec.child_window(**parse_criteria(key_or_criteria))
            if not spec.exists(timeout=timeout_s):
                raise LookupError(f"화면에서 요소를 찾지 못했습니다: {key_or_criteria}")
            return spec.wrapper_object()
        entry = self.selectors.get(key_or_criteria)
        cands = [c for c in entry.candidates if c.get("type") == "uia"]
        if not cands:
            raise LookupError(f"셀렉터 '{entry.key}'에 데스크톱(uia) 후보가 없습니다.")
        per_try = max(0.5, timeout_s / len(cands))
        for i, cand in enumerate(cands):
            try:
                spec = self.spec.child_window(**parse_criteria(cand["value"]))
                found = spec.exists(timeout=per_try)
            except ValueError:
                raise
            except Exception:  # 조건에 맞는 요소가 여러 개인 경우 등: 다음 후보로
                found = False
            if not found:
                continue
            if i > 0:
                self.ctx.log.warning("selector_fallback", key=entry.key, used=cand, rank=i)
                report = getattr(self.selectors, "report", None)
                if report:
                    report({"element_key": entry.key, "run_id": self.ctx.run_id, "event": "fallback",
                            "repo": self.ctx.task_name, "detail": {"rank": i, "used": cand}})
            return spec.wrapper_object()
        # 데스크톱은 자동 복구를 하지 않는다. 틀린 버튼을 누르는 것보다 멈추는 편이 안전하다
        raise LookupError(f"셀렉터 '{entry.key}'의 uia 후보 {len(cands)}개가 모두 화면에서 찾히지 않습니다.")

    def front(self) -> None:
        """이 창을 맨 앞으로 가져온다. 여러 프로그램을 오가는 과제에서 클릭이 다른 창에 떨어지지 않게 한다."""
        try:
            self.spec.wrapper_object().set_focus()
        except Exception:
            pass

    def click(self, key: str | dict[str, Any], critical: bool = False, **kw: Any) -> None:
        el = self.locate(key)
        if critical:
            self.ctx.log.info("critical_click", target=str(key))
        self.front()
        el.click_input(**kw)

    def type(self, key: str | dict[str, Any], text: str, clear: bool = True) -> None:
        """값을 통째로 넣는다. 입력칸이 값 설정을 지원하지 않으면 키 입력으로 넣는다."""
        el = self.locate(key)
        try:
            if not clear:
                raise AttributeError
            el.set_edit_text(text)
        except Exception:
            self.front()
            el.set_focus()
            if clear:
                el.type_keys("^a{DELETE}")
            el.type_keys(literal_keys(text), with_spaces=True, with_tabs=True, with_newlines=True, pause=0.02)

    def text(self, key: str | dict[str, Any]) -> str:
        el = self.locate(key)
        try:
            v = el.get_value()
            if v:
                return str(v)
        except Exception:
            pass
        return el.window_text()

    def expect(self, *, title: str | None = None, visible: str | dict[str, Any] | None = None,
               value: tuple[str | dict[str, Any], str] | None = None, timeout_s: float = 5.0) -> None:
        """지금 창이 기대한 화면인지 확인한다. 아니면 ScreenMismatchError. (web.Page.expect와 같은 뜻)"""
        problems: list[str] = []
        actual: dict[str, Any] = {"window": self._title()}
        if title is not None:
            ok = bool(re.search(title[3:], actual["window"])) if title.startswith("re:") else title in actual["window"]
            if not ok:
                problems.append(f"창 제목에 '{title}'가 없음")
        if visible is not None:
            try:
                self.locate(visible, timeout_s=timeout_s)
            except Exception:
                problems.append(f"'{visible}' 요소가 보이지 않음")
        if value is not None:
            got = self.text(value[0])
            actual["value"] = got
            if got != value[1]:
                problems.append(f"'{value[0]}' 값이 '{value[1]}'가 아니라 '{got}'")
        if problems:
            self.ctx.log.error("screen_mismatch", actual=actual, problems=problems)
            raise ScreenMismatchError("기대한 화면이 아닙니다: " + "; ".join(problems), {"title": title}, actual)

    def _title(self) -> str:
        try:
            return self.spec.wrapper_object().window_text()
        except Exception:
            return ""

    def keys(self, keys: str) -> None:
        """창 전체에 단축키를 보낸다. 예: win.keys("^s")"""
        self.spec.wrapper_object().type_keys(keys)

    def dump(self, path: str | Path, depth: int = 6) -> Path:
        """화면의 요소 트리를 파일로 남긴다. 셀렉터를 새로 잡을 때와 실패 진단에 쓴다."""
        path = Path(path)
        self.spec.print_control_identifiers(depth=depth, filename=str(path))
        return path

    def __getattr__(self, name: str) -> Any:
        return getattr(self.spec, name)


def attach(ctx: TaskContext, *, title: str | None = None, title_re: str | None = None,
           process: int | None = None, path: str | None = None, start: str | None = None,
           selectors: SelectorProvider | None = None, backend: str = "uia", timeout_s: float = 20.0,
           launch: bool = True) -> Window:
    """이미 떠 있는 창에 붙는다. start를 주면 그 명령으로 프로그램을 먼저 실행한다.

    path(실행 파일 경로)를 주면 그 프로그램이 떠 있으면 붙고, 없으면 실행한다 (launch=False면 실행하지 않음).
    title, title_re를 같이 주면 그 프로그램의 창 가운데 제목이 맞는 창을 잡는다.
    """
    from pywinauto import Application, Desktop  # 선택 의존성 (Windows 전용)

    crit = {k: v for k, v in (("title", title), ("title_re", title_re)) if v}
    if not crit and process is None and not path and not start:
        raise ValueError("title, title_re, process, path, start 중 하나는 있어야 합니다.")
    if start:
        app = Application(backend=backend).start(start, timeout=timeout_s)
        # 제목을 줬으면 화면 전체에서 찾는다 (실행 파일이 다른 프로세스로 창을 띄우는 프로그램이 있다)
        spec = Desktop(backend=backend).window(**crit) if crit else app.top_window()
    elif process is not None:
        app = Application(backend=backend).connect(timeout=timeout_s, process=process)
        spec = app.window(**crit) if crit else app.top_window()
    elif path:
        try:
            app = Application(backend=backend).connect(path=path, timeout=min(3.0, timeout_s) if launch else timeout_s)
        except Exception:
            if not launch:
                raise
            ctx.log.info("desktop_launch", path=str(path))
            app = Application(backend=backend).start(f'"{path}"' if " " in str(path) and not str(path).startswith('"')
                                                     else str(path), timeout=timeout_s)
        spec = app.window(**crit) if crit else app.top_window()
        if not spec.exists(timeout=min(8.0, timeout_s)):
            # 실행 파일이 다른 프로세스로 창을 띄우는 프로그램: 제목이 있으면 화면 전체에서, 없으면 다시 붙어 본다
            if crit:
                spec = Desktop(backend=backend).window(**crit)
            else:
                app = Application(backend=backend).connect(path=path, timeout=timeout_s)
                spec = app.top_window()
    else:
        spec = Desktop(backend=backend).window(**crit)
    if crit and not spec.exists(timeout=min(3.0, timeout_s)):
        # 대화 상자처럼 다른 창에 딸린 창은 맨 위 창 목록에 없을 수 있다. 창 안쪽까지 찾아본다
        inner = Desktop(backend=backend).window(top_level_only=False, control_type="Window", **crit)
        if inner.exists(timeout=1.0):
            spec = inner
    spec.wait("visible", timeout=timeout_s)
    win = Window(ctx, spec, selectors)

    def capture(c: TaskContext, step_name: str) -> list[Path]:
        safe = "".join(ch if ch.isalnum() else "_" for ch in step_name)[:40]
        out: list[Path] = []
        try:
            shot = c.artifact_path(f"fail_{safe}_desktop.png")
            spec.wrapper_object().capture_as_image().save(str(shot))
            out.append(shot)
        except Exception as exc:
            c.log.warning("desktop_screenshot_failed", error=str(exc))
        try:
            out.append(win.dump(c.artifact_path(f"fail_{safe}_controls.txt")))
        except Exception as exc:
            c.log.warning("desktop_dump_failed", error=str(exc))
        return out

    old = getattr(ctx, "_desktop_capturer", None)  # 창을 다시 잡으면 앞 창의 실패 기록 담당은 뺀다 (닫힌 창을 기다리지 않게)
    if old is not None and old in getattr(ctx, "_capturers", []):
        ctx._capturers.remove(old)
    ctx._desktop_capturer = capture
    ctx.add_capturer(capture)
    ctx.add_probe("desktop", lambda: {"window": win._title()})
    return win
