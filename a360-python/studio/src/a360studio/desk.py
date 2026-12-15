"""데스크톱 프로그램(Windows) 쪽. 한 과제에서 프로그램 여러 개를 실행 파일 경로로 등록해 같이 쓴다.

구조
    DesktopHub      등록한 프로그램들의 이벤트를 모으고, 화면 요소와 조작을 프로그램 이름으로 나눠 준다 (session.MultiSession이 씀)
    backend         실제 화면을 다루는 부분. UiaBackend는 pywinauto(UI Automation)를 쓴다. TEST에서는 가짜 backend를 넣는다.

화면 위치는 "win://프로그램 이름/창 제목"으로 적는다 (웹의 주소 자리).

요소 정보(facts)는 웹과 같은 이름을 쓰고(tag, role, label, text, type ...), 데스크톱 전용 값은 uia에 넣는다.
    {"tag": "button", "role": "button", "label": "저장", "text": "저장", "id": "btnSave",
     "uia": {"control_type": "Button", "title": "저장", "auto_id": "btnSave", "class_name": "Button", "index": 0}}
셀렉터 후보는 a360kit.desktop과 같은 형식이다: {"type": "uia", "value": "{\\"auto_id\\": ..., \\"control_type\\": ...}"}

주의: 실제 Windows 화면 조작(UiaBackend)은 바깥에서 돌려 보지 못했다. 사내 PC에서 확인이 필요하다.
      UI Automation으로 요소가 보이지 않는 프로그램(일부 자체 그리기 화면, Curl 런타임 등)은 녹화되지 않는다.
"""
from __future__ import annotations

import collections
import io
import os
import json
import re
import threading
import time
from typing import Any

PREFIX = "win://"

# control_type -> (tag, role, input_type). tag와 role은 웹 녹화 규칙(recording.Builder)이 그대로 통하도록 맞춘 이름이다
KINDS: dict[str, tuple[str, str, str]] = {
    "Button": ("button", "button", ""), "SplitButton": ("button", "button", ""),
    "Edit": ("input", "textbox", "text"), "Document": ("textarea", "textbox", ""),
    "ComboBox": ("select", "combobox", ""),
    "CheckBox": ("input", "checkbox", "checkbox"), "RadioButton": ("input", "radio", "radio"),
    "TabItem": ("li", "tab", ""), "MenuItem": ("li", "menuitem", ""), "ListItem": ("li", "option", ""),
    "TreeItem": ("li", "option", ""), "DataItem": ("td", "option", ""), "Hyperlink": ("a", "link", ""),
    "Text": ("span", "", ""),
}
CLICKABLE = {"Button", "SplitButton", "CheckBox", "RadioButton", "TabItem", "MenuItem", "ListItem", "TreeItem",
             "DataItem", "Hyperlink"}
EDITABLE = {"Edit", "Document"}
MAX_ELEMENTS = 300
MAX_VALUE = 2000
KEYS = {"Enter": "{ENTER}", "Tab": "{TAB}", "Escape": "{ESC}", "Esc": "{ESC}"}


def win_url(app: str, title: str) -> str:
    return f"{PREFIX}{app}/{title or ''}"


def app_of(url: str) -> str:
    return (url or "")[len(PREFIX):].split("/", 1)[0] if is_win(url) else ""


def literal_keys(text: str) -> str:
    """pywinauto type_keys에 글자 그대로 넣기. + ^ % ~ ( ) { } 는 특수 키로 읽히므로 감싼다."""
    return re.sub(r"[+^%~(){}]", lambda m: "{" + m.group(0) + "}", text or "")


def title_of(url: str) -> str:
    if not is_win(url):
        return ""
    rest = (url or "")[len(PREFIX):]
    return rest.split("/", 1)[1] if "/" in rest else rest


def is_win(url: str | None) -> bool:
    return bool(url) and str(url).startswith(PREFIX)


def make_facts(control_type: str, name: str = "", auto_id: str = "", class_name: str = "", *, password: bool = False,
               index: int | None = None, nth: int | None = None) -> dict[str, Any]:
    """UI Automation 요소 하나를 웹과 같은 이름의 요소 정보로 바꾼다."""
    tag, role, itype = KINDS.get(control_type, ("div", "", ""))
    raw = name or ""
    name = raw.strip()
    auto_id = str(auto_id or "").strip()
    uia: dict[str, Any] = {"control_type": control_type}
    if name:
        uia["title"] = raw  # pywinauto는 이름을 글자 그대로 비교하므로 앞뒤 빈칸도 남긴다
    if auto_id:
        uia["auto_id"] = auto_id
    if class_name:
        uia["class_name"] = class_name
    if index is not None:
        uia["index"] = index
    facts: dict[str, Any] = {"tag": tag, "role": role, "label": name, "text": "" if control_type in EDITABLE else name,
                             "uia": uia}
    if itype:
        facts["input_type"] = "password" if password else itype
    if password:
        facts["type"] = "password"
    if auto_id and not auto_id.isdigit():  # 숫자뿐인 ID(Win32 컨트롤 번호)는 이름으로 쓰기에 알아보기 어렵다
        facts["id"] = auto_id
    if nth is not None:
        facts["nth_of_type"] = nth
    return facts


def uia_candidates(facts: dict[str, Any]) -> list[dict[str, str]]:
    """1순위부터: 자동화 ID -> 보이는 이름 -> 클래스와 몇 번째인지. (a360kit.desktop이 순서대로 시도한다)"""
    u = facts.get("uia") or {}
    ct = u.get("control_type")
    out: list[dict[str, Any]] = []
    if u.get("auto_id"):
        out.append({"auto_id": u["auto_id"], "control_type": ct})
    if u.get("title") and ct not in EDITABLE:  # 입력칸은 pywinauto가 '이름' 대신 '들어 있는 값'과 비교하므로 쓸 수 없다
        out.append({"title": u["title"], "control_type": ct})
    if u.get("class_name") and u.get("index") is not None:
        out.append({"class_name": u["class_name"], "control_type": ct, "found_index": u["index"]})
    return [{"type": "uia", "value": json.dumps(c, ensure_ascii=False)} for c in out]


def parse_controls_dump(text: str) -> list[dict[str, Any]]:
    """a360kit.desktop이 실패 때 남기는 요소 트리 파일(print_control_identifiers)에서 요소 목록을 만든다."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in re.finditer(r"child_window\((.*)\)\s*$", text or "", re.M):
        args = dict(re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', m.group(1)))
        ct = args.get("control_type")
        if ct not in KINDS or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        if ct == "Text" and not args.get("title"):
            continue
        # 입력칸의 title은 이름이 아니라 그때 들어 있던 값(TEST 입력, 로그인 ID)이다. 읽지 않는다
        title = "" if ct in EDITABLE else args.get("title", "")
        facts = make_facts(ct, title, args.get("auto_id", ""), args.get("class_name", ""))
        facts["idx"] = len(out)
        out.append(facts)
        if len(out) >= MAX_ELEMENTS:
            break
    return out


class DesktopHub:
    """등록한 데스크톱 프로그램들. 이벤트는 넘겨받은 목록(events)에 시간 순서로 쌓는다 (웹 이벤트와 같은 목록).

    events 항목: click | input | select | press (화면에서 온 것), nav (창이 바뀜). 모두 target(프로그램 이름)과
    url("win://이름/창 제목")을 갖는다.
    """

    def __init__(self, backend: Any, events: list[dict[str, Any]]):
        self.b = backend
        self.events = events
        self.titles: dict[str, str] = {}
        self.front: str | None = None  # 사람이 마지막으로 만진 프로그램
        self._told: str | None = None

    def add(self, name: str, path: str) -> None:
        """프로그램을 등록한다. 떠 있으면 그 창에 붙고, 없으면 실행한다."""
        self.b.add_app(name, path)
        self.titles[name] = getattr(self.b, "screen_title", self.b.window_title)(name)
        self._nav(name)

    def names(self) -> list[str]:
        return list(self.titles)

    # ---- 이벤트 ---------------------------------------------------------------
    def _nav(self, app: str) -> None:
        self.events.append({"kind": "nav", "url": win_url(app, self.titles[app]), "target": app,
                            "t": int(time.time() * 1000), "seq": len(self.events)})

    def _add(self, ev: dict[str, Any]) -> None:
        app = ev.pop("app", None)
        if app not in self.titles:
            return
        if ev.get("kind") == "window":
            if ev.get("title") and ev["title"] != self.titles[app]:
                self.titles[app] = ev["title"]
                self._nav(app)
            return
        self.front = app
        ev.setdefault("t", int(time.time() * 1000))
        ev["url"] = win_url(app, ev.pop("window", None) or self.titles[app])
        ev["target"] = app
        ev["seq"] = len(self.events)
        self.events.append(ev)

    def drain(self) -> None:
        for ev in self.b.poll():
            self._add(ev)

    def sync_titles(self) -> None:
        for app in list(self.titles):
            try:
                title = getattr(self.b, "screen_title", self.b.window_title)(app)
            except Exception:
                continue
            if title and title != self.titles[app]:
                self.titles[app] = title
                self._nav(app)

    def trouble(self) -> str | None:
        """녹화가 지켜보다가 난 오류 (새로 생겼을 때 한 번만 알려 준다)."""
        err = getattr(self.b, "last_error", None)
        if err and err != self._told:
            self._told = err
            return err
        return None

    # ---- 프로그램 하나에 대한 일 --------------------------------------------------
    def alive(self, app: str) -> bool:
        try:
            return bool(self.b.alive(app))
        except Exception:
            return False

    def location(self, app: str) -> str:
        return win_url(app, self.titles.get(app, ""))

    def elements(self, app: str) -> list[dict[str, Any]]:
        els = self.b.elements(app)
        counts: dict[tuple, int] = {}
        for i, e in enumerate(els):
            e["idx"] = i
            ident = (e.get("role"), e.get("label"), e.get("id"))
            e["nth_of_type"] = counts.get(ident, 0)  # 이름이 같은 요소 가운데 몇 번째인지 (다시 찾을 때 구분)
            counts[ident] = e["nth_of_type"] + 1
        return els

    def screenshot(self, app: str) -> bytes | None:
        try:
            return self.b.screenshot(app)
        except Exception:
            return None

    def has_text(self, app: str, text: str) -> bool:
        return self.b.has_text(app, text)

    def read(self, app: str, el: dict[str, Any]) -> str:
        if el.get("type") == "password":
            return ""
        return str(self.b.read(app, el) or "")

    def act(self, app: str, el: dict[str, Any], do: str, value: str | None = None, key: str | None = None) -> None:
        """스튜디오가 직접 하는 조작 (말로 지시하기). 화면에서 실제로 하고, 같은 내용을 이벤트로 남긴다."""
        self.drain()
        if do != "read":  # 읽기는 화면을 건드리지 않는다
            self.b.act(app, el, do, value if do != "press" else (key or "Enter"))
        facts = {k: v for k, v in el.items() if k != "idx"}
        if do == "click":
            ev: dict[str, Any] = {"kind": "click", "el": facts}
        elif do == "fill":
            secret = facts.get("type") == "password"
            ev = {"kind": "input", "el": facts, "value": None if secret else value, "secret": secret}
        elif do == "select":
            ev = {"kind": "select", "el": facts, "value": value, "label": value}
        elif do == "press":
            ev = {"kind": "press", "el": facts, "key": key or "Enter"}
        elif do == "read":
            ev = {"kind": "read", "el": facts}
        else:
            raise ValueError(f"데스크톱에서 할 수 없는 조작: {do}")
        ev["app"] = app
        self._add(ev)

    def close(self) -> None:
        """녹화만 멈춘다. 업무 프로그램은 닫지 않는다."""
        try:
            self.b.close()
        except Exception:
            pass


# ---- 실제 Windows 화면 (pywinauto UI Automation) --------------------------------------------
class _App:
    def __init__(self, name: str, path: str):
        self.name, self.path = name, path
        self.exe = path.replace("/", "\\").rsplit("\\", 1)[-1].lower()
        self.exes: set[str] = {self.exe}  # 실행 파일과 실제 창의 프로세스 이름이 다른 프로그램은 여기에 더한다
        self.pids: set[int] = set()
        self.hwnd: Any = None
        self.screen: str = ""  # 이 창을 처음 잡았을 때의 제목. 같은 창의 제목만 바뀐 것(저장 안 됨 표시 등)은 화면이 바뀐 것으로 치지 않는다
        self.sent_title: str | None = None
        self.wrappers: list[Any] = []


class UiaBackend:
    """등록한 프로그램들의 창에 붙어서 요소 읽기, 조작, 사람의 조작 지켜보기(녹화)를 한다.

    프로그램은 실행 파일 경로로 등록한다. 같은 실행 파일 이름의 프로세스가 떠 있으면 그 창에 붙고, 없으면 실행한다.
    녹화는 화면을 가로채지 않고 지켜보기만 한다: 마우스 왼쪽 버튼이 눌린 순간 그 자리의 요소를 읽고,
    글자 입력은 키를 하나하나 기록하지 않고 입력칸의 값이 바뀐 것을 읽는다. 비밀번호 칸은 값을 읽지 않는다.
    등록하지 않은 프로그램(스튜디오 창 포함)에서 한 조작은 기록하지 않는다.
    """

    def __init__(self, timeout: float = 20.0):
        import ctypes

        if not hasattr(ctypes, "WinDLL"):
            raise RuntimeError("데스크톱 프로그램 녹화는 Windows에서만 됩니다")
        try:
            import pywinauto  # noqa: F401
        except ImportError as exc:
            raise RuntimeError('pywinauto가 없습니다. 명령 창에서 pip install "pywinauto>=0.6.8" pillow 를 실행해 주세요') from exc
        self._ctypes = ctypes
        self._load_win32()
        self.timeout = timeout
        self._apps: dict[str, _App] = {}
        self._q: collections.deque = collections.deque(maxlen=5000)
        self._stop = threading.Event()
        self._suppress = False
        self._pid_t = 0.0
        self.errors = 0
        self.last_error: str | None = None
        self._thread: threading.Thread | None = None

    def _load_win32(self) -> None:
        """Win32 함수를 형식을 정해서 부른다 (64비트에서 창 번호가 잘리거나 음수로 읽히지 않게)."""
        ctypes = self._ctypes
        from ctypes import wintypes as wt

        u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        u.GetForegroundWindow.restype = wt.HWND
        u.IsWindow.argtypes = [wt.HWND]
        u.IsWindow.restype = wt.BOOL
        u.GetWindowTextLengthW.argtypes = [wt.HWND]
        u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u.GetWindowThreadProcessId.restype = wt.DWORD
        u.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u.GetAsyncKeyState.restype = ctypes.c_short
        u.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        k.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        k.CreateToolhelp32Snapshot.restype = wt.HANDLE
        k.CloseHandle.argtypes = [wt.HANDLE]
        k.ProcessIdToSessionId.argtypes = [wt.DWORD, ctypes.POINTER(wt.DWORD)]
        k.ProcessIdToSessionId.restype = wt.BOOL
        k.GetCurrentProcessId.argtypes = []
        k.GetCurrentProcessId.restype = wt.DWORD

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                        ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD),
                        ("szExeFile", wt.WCHAR * 260)]

        k.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k.Process32FirstW.restype = wt.BOOL
        k.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k.Process32NextW.restype = wt.BOOL
        self._user32, self._kernel32, self._wt, self._PE = u, k, wt, PROCESSENTRY32W
        self._click_vk = 0x02 if u.GetSystemMetrics(23) else 0x01  # 마우스 왼쪽/오른쪽을 바꿔 쓰는 설정

    # ---- 프로세스와 창 ---------------------------------------------------------
    def _processes(self) -> dict[int, str]:
        """지금 떠 있는 프로세스: 번호 -> 실행 파일 이름(소문자)."""
        out: dict[int, str] = {}
        snap = self._kernel32.CreateToolhelp32Snapshot(0x2, 0)
        if not snap or snap == self._wt.HANDLE(-1).value:
            return out
        try:
            pe = self._PE()
            pe.dwSize = self._ctypes.sizeof(self._PE)
            ok = self._kernel32.Process32FirstW(snap, self._ctypes.byref(pe))
            while ok:
                out[int(pe.th32ProcessID)] = pe.szExeFile.lower()
                ok = self._kernel32.Process32NextW(snap, self._ctypes.byref(pe))
        finally:
            self._kernel32.CloseHandle(snap)
        return out

    def _refresh_pids(self) -> None:
        procs = self._processes()
        mine = self._session_of(self._kernel32.GetCurrentProcessId())
        for app in list(self._apps.values()):
            # 원격 접속 서버에서는 다른 사람이 띄운 같은 프로그램도 보인다. 내 접속(세션)의 것만 센다
            app.pids = {pid for pid, exe in procs.items()
                        if exe in app.exes and (mine is None or self._session_of(pid) in (None, mine))}
        self._pid_t = time.monotonic()

    def _session_of(self, pid: int) -> int | None:
        sid = self._wt.DWORD(0)
        try:
            return int(sid.value) if self._kernel32.ProcessIdToSessionId(int(pid), self._ctypes.byref(sid)) else None
        except Exception:
            return None

    def _app_of_pid(self, pid: int) -> _App | None:
        for app in list(self._apps.values()):
            if pid in app.pids:
                return app
        if pid and time.monotonic() - self._pid_t > 1.0:  # 새로 뜬 프로세스일 수 있다 (1초에 한 번만 다시 센다)
            self._refresh_pids()
            for app in list(self._apps.values()):
                if pid in app.pids:
                    return app
        return None

    def _text_of(self, hwnd: Any) -> str:
        if not hwnd:
            return ""
        n = self._user32.GetWindowTextLengthW(hwnd)
        buf = self._ctypes.create_unicode_buffer(n + 1)
        self._user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _pid_of(self, hwnd: Any) -> int:
        if not hwnd:
            return 0
        pid = self._wt.DWORD(0)
        self._user32.GetWindowThreadProcessId(hwnd, self._ctypes.byref(pid))
        return pid.value

    def _front_app(self) -> _App | None:
        return self._app_of_pid(self._pid_of(self._user32.GetForegroundWindow()))

    def _find_window(self, app: _App) -> Any:
        """이 프로그램의 보이는 창 하나 (제목 있는 것 먼저)."""
        from pywinauto import Desktop

        wins = []
        for w in Desktop(backend="uia").windows(visible_only=True):
            try:
                if w.process_id() in app.pids and w.handle:
                    wins.append(w)
            except Exception:
                continue
        wins.sort(key=lambda w: not (w.window_text() or "").strip())
        return wins[0] if wins else None

    def _visible_handles(self) -> set[Any]:
        from pywinauto import Desktop

        try:
            return {w.handle for w in Desktop(backend="uia").windows(visible_only=True)}
        except Exception:
            return set()

    def _adopt_new_window(self, app: _App, before: set[Any]) -> Any:
        from pywinauto import Desktop

        procs = self._processes()
        me = self._kernel32.GetCurrentProcessId()
        taken = {e for o in self._apps.values() if o is not app for e in o.exes}
        for w in Desktop(backend="uia").windows(visible_only=True):
            try:
                pid = w.process_id()
                exe = procs.get(pid)
                if w.handle in before or pid == me or not exe or exe in taken or not (w.window_text() or "").strip():
                    continue
            except Exception:
                continue
            app.exes.add(exe)
            self._refresh_pids()
            return w
        return None

    def add_app(self, name: str, path: str) -> None:
        from pywinauto import Application

        path = (path or "").strip().strip('"')
        if not path:
            raise ValueError("프로그램의 실행 파일 경로를 넣어 주세요 (예: C:\\Program Files\\...\\app.exe)")
        app = _App(name, path)
        if not app.exe.endswith(".exe"):
            raise ValueError(f"실행 파일(.exe) 경로가 아닙니다: {path}")
        if any(o.exe == app.exe for o in self._apps.values()):
            raise ValueError(f"같은 프로그램({app.exe})이 이미 대상에 있습니다")
        self._apps[name] = app
        try:
            self._refresh_pids()
            before = self._visible_handles()
            started = False
            if not app.pids:  # 떠 있지 않으면 실행한다
                Application(backend="uia").start(f'"{path}"', timeout=self.timeout, work_dir=os.path.dirname(path) or None)
                started = True
            t0 = time.monotonic()
            win = None
            while win is None:
                self._refresh_pids()
                win = self._find_window(app) if app.pids else None
                waited = time.monotonic() - t0
                if win is None and not started and waited > 4:
                    # 프로세스는 있는데 창이 없다 (알림 영역에만 있거나 끝나다 만 프로세스). 새로 실행한다
                    Application(backend="uia").start(f'"{path}"', timeout=self.timeout, work_dir=os.path.dirname(path) or None)
                    started, t0 = True, time.monotonic()
                elif win is None and started and waited > 6:
                    # 실행 파일과 실제 창의 프로세스가 다른 프로그램 (예: 새 메모장): 실행 뒤 새로 뜬 창을 이 프로그램으로 본다
                    win = self._adopt_new_window(app, before)
                if win is None:
                    if waited > self.timeout:
                        raise LookupError(f"'{app.exe}'의 창을 찾지 못했습니다. 프로그램이 켜져서 창이 보이는지 확인해 주세요")
                    time.sleep(0.5)
            app.hwnd = win.handle
            app.screen = self._text_of(app.hwnd)
        except Exception:
            self._apps.pop(name, None)
            raise
        if self._thread is None:
            self._thread = threading.Thread(target=self._watch, name="a360studio-desktop-watch", daemon=True)
            self._thread.start()

    def _win(self, app: _App) -> Any:
        from pywinauto.controls.uiawrapper import UIAWrapper
        from pywinauto.uia_element_info import UIAElementInfo

        if not app.hwnd or not self._user32.IsWindow(app.hwnd):
            self._refresh_pids()
            win = self._find_window(app)
            if win is None:
                raise LookupError(f"'{app.name}' 프로그램 창이 닫혔습니다")
            app.hwnd = win.handle
            app.screen = self._text_of(app.hwnd)
        return UIAWrapper(UIAElementInfo(app.hwnd))

    def window_title(self, name: str) -> str:
        app = self._apps[name]
        if not app.hwnd or not self._user32.IsWindow(app.hwnd):
            try:
                self._win(app)
            except Exception:
                return ""
        return self._text_of(app.hwnd)

    def screen_title(self, name: str) -> str:
        """화면 이름으로 쓰는 제목: 지금 창을 처음 잡았을 때의 제목. 같은 창의 제목이 바뀌어도 그대로다."""
        app = self._apps[name]
        if not app.hwnd or not self._user32.IsWindow(app.hwnd):
            try:
                self._win(app)
            except Exception:
                return ""
        return app.screen or self._text_of(app.hwnd)

    def alive(self, name: str) -> bool:
        self._refresh_pids()
        return bool(self._apps[name].pids)

    # ---- 요소 ----------------------------------------------------------------
    @staticmethod
    def _is_password(info: Any) -> bool:
        """비밀번호 칸인지. 확인하지 못하면 비밀번호 칸으로 본다 (값을 읽지 않는 쪽이 안전하다)."""
        try:
            return bool(info.element.CurrentIsPassword)
        except Exception:
            return True

    def _scan(self, app: _App) -> list[tuple[Any, dict[str, Any]]]:
        """지금 창의 요소 전부 (wrapper, facts). index는 같은 종류, 같은 클래스 가운데 몇 번째인지(found_index)."""
        out: list[tuple[Any, dict[str, Any]]] = []
        counts: dict[tuple, int] = {}
        for w in self._win(app).descendants():
            info = w.element_info
            try:
                ct, cls = info.control_type, info.class_name or ""
            except Exception:
                continue
            try:  # pywinauto는 보이는 요소만 놓고 found_index를 센다. 같은 방법으로 센다
                if not info.visible:
                    continue
            except Exception:
                continue
            idx = counts.get((ct, cls), 0)
            counts[(ct, cls)] = idx + 1
            if ct not in KINDS:
                continue
            secret = ct in EDITABLE and self._is_password(info)
            name = info.name or ""
            if ct in EDITABLE and name and (secret or self._value(info) == name[:MAX_VALUE]):
                name = ""  # 이름 자리에 넣은 값을 돌려주는 프로그램이 있다. 값은 이름으로 쓰지 않는다 (LLM에도 안 감)
            out.append((w, make_facts(ct, name, info.automation_id or "", cls,
                                      password=secret, index=idx if cls else None)))
        return out

    def _index_of(self, info: Any, app: _App) -> int | None:
        """같은 종류, 같은 클래스 가운데 몇 번째인지. pywinauto가 found_index를 셀 때와 같은 방법으로 센다."""
        from pywinauto.uia_element_info import UIAElementInfo

        ct, cls = info.control_type, info.class_name
        if not cls or not app.hwnd:
            return None
        i = 0
        for e in UIAElementInfo(app.hwnd).descendants(control_type=ct, class_name=cls):
            if e == info:
                return i
            try:
                i += 1 if e.visible else 0  # 보이는 것만 센다 (pywinauto의 found_index와 같게)
            except Exception:
                pass
        return None

    def elements(self, name: str) -> list[dict[str, Any]]:
        app = self._apps[name]
        els: list[dict[str, Any]] = []
        app.wrappers = []
        for w, facts in self._scan(app):
            try:
                if not w.is_visible():
                    continue
            except Exception:
                continue
            if facts["uia"]["control_type"] == "Text" and not facts["label"]:
                continue
            els.append(facts)
            app.wrappers.append(w)
            if len(els) >= MAX_ELEMENTS:
                break
        return els

    def has_text(self, name: str, text: str) -> bool:
        app = self._apps[name]
        if text in self.window_title(name):
            return True
        for w in self._win(app).descendants():
            try:
                info = w.element_info
                if info.control_type not in EDITABLE and text in (info.name or ""):
                    return True
            except Exception:
                continue
        return False

    def screenshot(self, name: str) -> bytes | None:
        img = self._win(self._apps[name]).capture_as_image()
        if img is None:
            return None
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    def read(self, name: str, el: dict[str, Any]) -> str:
        """요소의 값(입력칸)이나 이름(글자)을 읽는다. 비밀번호 칸은 읽지 않는다."""
        w = self._apps[name].wrappers[el["idx"]]
        info = w.element_info
        if info.control_type in EDITABLE:
            return "" if self._is_password(info) else (self._value(info) or "")
        return self._value(info) or info.name or ""

    def act(self, name: str, el: dict[str, Any], do: str, value: str | None = None) -> None:
        app = self._apps[name]
        w = app.wrappers[el["idx"]]
        self._suppress = True
        try:
            try:  # 다른 창이 앞에 있으면 클릭이 그 창에 떨어진다. 이 프로그램을 앞으로 가져온다
                self._win(app).set_focus()
                time.sleep(0.2)
            except Exception:
                pass
            if do == "click":
                w.click_input()
            elif do == "fill":
                try:
                    w.set_edit_text(value or "")
                except Exception:
                    w.set_focus()
                    w.type_keys("^a{DELETE}")
                    w.type_keys(literal_keys(value or ""), with_spaces=True, with_tabs=True, with_newlines=True, pause=0.02)
            elif do == "select":
                if el.get("uia", {}).get("control_type") != "ComboBox":
                    raise ValueError("선택은 선택 상자(ComboBox)에서만 됩니다. 목록의 항목은 클릭으로 고르세요")
                w.select(value)
            elif do == "press":
                w.type_keys(KEYS.get(value or "Enter", "{ENTER}"))
            else:
                raise ValueError(f"데스크톱에서 할 수 없는 조작: {do}")
            time.sleep(0.3)
        finally:
            self._q.clear()
            app.sent_title = None
            self._suppress = False

    # ---- 사람의 조작 지켜보기 (녹화) ---------------------------------------------
    def poll(self) -> list[dict[str, Any]]:
        out = []
        while self._q:
            out.append(self._q.popleft())
        return out

    def _put(self, app: _App, ev: dict[str, Any]) -> None:
        ev["t"] = int(time.time() * 1000)
        ev["app"] = app.name
        self._q.append(ev)

    def _watch(self) -> None:
        co = None
        try:
            import comtypes

            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)  # 이 스레드에서 UI Automation(COM)을 쓰기 위해
            co = comtypes
        except Exception:
            pass
        st: dict[str, Any] = {"down": False, "enter": False, "focus": None, "combo": None, "n": 0}
        try:
            while not self._stop.wait(0.015):
                st["n"] += 1
                try:
                    self._tick(st)
                except Exception as exc:
                    self.errors += 1
                    self.last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
        finally:
            if co is not None:
                try:
                    co.CoUninitialize()
                except Exception:
                    pass

    def _key(self, vk: int) -> bool:
        return self._user32.GetAsyncKeyState(vk) < 0

    def _tick(self, st: dict[str, Any]) -> None:
        down, enter = self._key(self._click_vk), self._key(0x0D)
        was_down, was_enter = st["down"], st["enter"]
        st["down"], st["enter"] = down, enter
        if self._suppress:
            return
        if down and not was_down:
            self._on_click(st)
        f = st["focus"]
        if f is not None and (enter and not was_enter and f["edit"] or f["secret"] and not f["typed"]):
            if self._front_app() is f["app"]:  # 다른 프로그램에서 친 것은 세지 않는다
                if enter and not was_enter and f["edit"]:
                    self._read_focus(st)
                    self._put(f["app"], {"kind": "press", "el": f["facts"], "key": "Enter",
                                         "window": f["app"].screen})
                if f["secret"] and not f["typed"] and any(
                        self._key(vk) for vk in (*range(0x30, 0x5B), *range(0x60, 0x70), *range(0xBA, 0xE0))):
                    f["typed"] = True  # 비밀번호 칸: 값은 읽지 않고 '무언가 넣었다'는 것만 남긴다
                    self._put(f["app"], {"kind": "input", "el": f["facts"], "value": None, "secret": True,
                                         "window": f["app"].screen})
        if st["n"] % 6 == 0:
            self._check_focus(st)  # 친 글자를 먼저 남기고 (치는 순간 제목이 바뀌는 프로그램이 있다)
            self._check_window()

    def _check_window(self) -> _App | None:
        fg = self._user32.GetForegroundWindow()
        app = self._app_of_pid(self._pid_of(fg)) if fg else None
        if app is None:
            return None
        title = self._text_of(fg)
        if not title:
            return app  # 제목 없는 창(시작 그림, 작은 알림)은 화면으로 치지 않는다
        if fg != app.hwnd or not app.screen:  # 다른 창으로 바뀐 때만 화면이 바뀐 것으로 본다
            app.hwnd, app.screen, app.sent_title = fg, title, None
        if app.sent_title != app.screen:
            app.sent_title = app.screen
            self._put(app, {"kind": "window", "title": app.screen})
        return app

    def _value(self, info: Any) -> str | None:
        from pywinauto.controls.uiawrapper import UIAWrapper

        w = UIAWrapper(info)
        try:
            return str(w.iface_value.CurrentValue)[:MAX_VALUE]
        except Exception:
            pass
        try:
            return str(w.iface_text.DocumentRange.GetText(MAX_VALUE))
        except Exception:
            return None

    def _facts_of(self, info: Any, app: _App, value: str | None = None) -> dict[str, Any]:
        ct = info.control_type
        name = info.name or ""
        if ct in EDITABLE and value and name == value:
            name = ""  # 이름 자리에 들어 있는 값을 돌려주는 프로그램이 있다. 값은 이름으로 쓰지 않는다
        return make_facts(ct, name, info.automation_id or "", info.class_name or "",
                          password=ct in EDITABLE and self._is_password(info), index=self._index_of(info, app))

    def _check_focus(self, st: dict[str, Any]) -> None:
        from pywinauto.uia_defines import IUIA
        from pywinauto.uia_element_info import UIAElementInfo

        info = UIAElementInfo(IUIA().iuia.GetFocusedElement())
        app = self._app_of_pid(info.process_id)
        if app is None:
            return
        f = st["focus"]
        if f is not None and f["info"] == info:
            self._read_focus(st)
            return
        self._read_focus(st)  # 다른 칸으로 넘어가기 직전에 친 글자까지 남긴다
        if info.control_type not in EDITABLE:
            st["focus"] = None
            return
        secret = self._is_password(info)
        value = None if secret else self._value(info)
        st["focus"] = {"info": info, "app": app, "facts": self._facts_of(info, app, value), "secret": secret,
                       "typed": False, "last": value, "edit": info.control_type == "Edit"}

    def _read_focus(self, st: dict[str, Any]) -> None:
        f = st["focus"]
        if f is None or f["secret"]:
            return
        v = self._value(f["info"])
        if v is not None and v != f["last"]:
            f["last"] = v
            self._put(f["app"], {"kind": "input", "el": f["facts"], "value": v, "window": f["app"].screen})

    def _on_click(self, st: dict[str, Any]) -> None:
        from pywinauto.uia_element_info import UIAElementInfo

        pt = self._wt.POINT()
        self._user32.GetCursorPos(self._ctypes.byref(pt))
        info = UIAElementInfo.from_point(pt.x, pt.y)
        app = self._app_of_pid(info.process_id) if info is not None else None
        if app is None:
            return  # 등록하지 않은 프로그램(스튜디오 창 포함)의 클릭
        self._read_focus(st)  # 클릭 전에 치던 글자를 먼저 남긴다
        self._check_window()  # 창이 바뀐 것을 클릭보다 먼저 알린다
        if self._key(0x12):  # Alt를 누른 채 클릭: '이 값을 읽기'로 기록한다 (프로그램에는 클릭이 그대로 전달된다)
            st["combo"] = None
            self._put(app, {"kind": "read", "el": self._facts_of(info, app), "window": app.screen or self._text_of(app.hwnd)})
            return
        chain = [info]
        for _ in range(4):  # 버튼 안의 글자, 그림을 눌러도 버튼으로 본다
            parent = chain[-1].parent
            if parent is None or parent.control_type == "Window":
                break
            chain.append(parent)
        types = [c.control_type for c in chain]
        window = app.screen or self._text_of(app.hwnd)
        combo = next((c for c in chain if c.control_type == "ComboBox"), None)
        item = next((c for c in chain if c.control_type == "ListItem"), None)
        recent = st["combo"] if st["combo"] and time.monotonic() - st["combo"][1] < 15 and st["combo"][3] is app else None
        st["combo"] = None
        if item is not None and (combo is not None or recent is not None):
            facts = self._facts_of(combo, app) if combo is not None else recent[0]
            label = item.name or ""
            self._put(app, {"kind": "select", "el": facts, "value": label, "label": label,
                            "window": recent[2] if recent and combo is None else window})
            return
        if combo is not None:
            # 펼치기만 한 것. 항목을 고르면 '선택'으로 남긴다
            st["combo"] = (self._facts_of(combo, app), time.monotonic(), window, app)
            return
        target = next((c for c, t in zip(chain, types) if t in CLICKABLE), None)
        if target is None:
            if types[0] in EDITABLE or types[0] not in KINDS or not (info.name or "").strip():
                return  # 입력칸에 커서를 놓는 클릭, 빈 곳 클릭은 남기지 않는다
            target = info
        self._put(app, {"kind": "click", "el": self._facts_of(target, app), "window": window})

    def close(self) -> None:
        self._stop.set()
