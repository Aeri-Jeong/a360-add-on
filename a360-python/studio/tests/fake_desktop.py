"""TEST용 가짜 데스크톱 프로그램. 실제 Windows 없이 스튜디오의 데스크톱 흐름을 끝까지 돌려 본다.

화면 두 개: '로그인 - 회계' (아이디, 비밀번호, 로그인) -> '전표 입력 - 회계' (구분 선택, 금액, 저장).
FakeDesktop은 스튜디오가 쓰는 backend 역할(elements, act, poll ...)을 하고,
FakeSpec은 만들어진 과제 코드가 a360kit.desktop.Window를 통해 같은 가짜 프로그램을 조작하게 해 준다.
"""
from __future__ import annotations

import re
from typing import Any

from a360studio.desk import make_facts

LOGIN, VOUCHER = "로그인 - 회계", "전표 입력 - 회계"


class FakeApp:
    def __init__(self) -> None:
        self.window = LOGIN
        self.values: dict[str, str] = {}
        self.saved: list[dict[str, str]] = []
        self.message = ""

    def controls(self) -> list[dict[str, Any]]:
        if self.window == LOGIN:
            return [dict(ct="Edit", name="아이디", auto_id="txtUser", cls="Edit"),
                    dict(ct="Edit", name="비밀번호", auto_id="txtPw", cls="Edit", password=True),
                    dict(ct="Button", name="로그인", auto_id="btnLogin", cls="Button")]
        out = [dict(ct="ComboBox", name="구분", auto_id="cboType", cls="ComboBox"),
               dict(ct="Edit", name="금액", auto_id="", cls="Edit"),
               dict(ct="Button", name="저장", auto_id="btnSave", cls="Button")]
        if self.message:
            out.append(dict(ct="Text", name=self.message, auto_id="", cls="Static"))
        return out

    def do(self, c: dict[str, Any], do: str, value: str | None = None) -> None:
        cid = c["auto_id"] or c["name"]
        if do in ("fill", "select"):
            self.values[cid] = value or ""
        elif do == "click" and cid == "btnLogin":
            if self.values.get("txtUser") == "kim" and self.values.get("txtPw") == "pw!":
                self.window, self.values = VOUCHER, {}
            else:
                raise RuntimeError("로그인 실패")
        elif do == "click" and cid == "btnSave":
            self.saved.append(dict(self.values))
            self.message = "저장되었습니다"


def _facts(c: dict[str, Any], index: int) -> dict[str, Any]:
    return make_facts(c["ct"], c["name"], c["auto_id"], c["cls"], password=c.get("password", False), index=index)


class FakeDesktop:
    """스튜디오 backend. 프로그램을 실행 파일 경로로 등록한다 (여기서는 경로마다 가짜 프로그램 하나)."""

    def __init__(self) -> None:
        self.apps: dict[str, FakeApp] = {}
        self.paths: dict[str, str] = {}
        self.queue: list[dict[str, Any]] = []
        self.closed = False
        self.last_error = None
        self._controls: dict[str, list[dict[str, Any]]] = {}

    def add_app(self, name: str, path: str) -> None:
        if not path.lower().endswith(".exe"):
            raise ValueError(f"실행 파일(.exe) 경로가 아닙니다: {path}")
        self.apps[name] = FakeApp()
        self.paths[name] = path

    def window_title(self, name: str) -> str:
        return self.apps[name].window

    def alive(self, name: str) -> bool:
        return not self.closed

    def elements(self, name: str) -> list[dict[str, Any]]:
        self._controls[name] = self.apps[name].controls()
        counts: dict[tuple, int] = {}
        out = []
        for c in self._controls[name]:
            k = (c["ct"], c["cls"])
            out.append(_facts(c, counts.get(k, 0)))
            counts[k] = counts.get(k, 0) + 1
        return out

    def has_text(self, name: str, text: str) -> bool:
        app = self.apps[name]
        return text in app.window or any(text in c["name"] for c in app.controls())

    def screenshot(self, name: str) -> bytes | None:
        return None

    def read(self, name: str, el: dict[str, Any]) -> str:
        c = self._controls[name][el["idx"]]
        return self.apps[name].values.get(c["auto_id"] or c["name"], "") if c["ct"] in ("Edit", "ComboBox") else c["name"]

    def act(self, name: str, el: dict[str, Any], do: str, value: str | None = None) -> None:
        self.apps[name].do(self._controls[name][el["idx"]], do, value)

    def poll(self) -> list[dict[str, Any]]:
        out, self.queue = self.queue, []
        return out

    def close(self) -> None:
        self.closed = True

    # ---- 사람이 프로그램에서 직접 하는 조작 (녹화가 지켜보는 것) ----
    def user(self, name: str, do: str, cid: str, value: str | None = None) -> None:
        app = self.apps[name]
        els = self.elements(name)
        i = next(i for i, c in enumerate(self._controls[name]) if (c["auto_id"] or c["name"]) == cid)
        el, c = els[i], self._controls[name][i]
        window = app.window
        app.do(c, do, value)
        if do == "fill":
            secret = bool(c.get("password"))
            ev = {"kind": "input", "el": el, "value": None if secret else value, "secret": secret}
        elif do == "select":
            ev = {"kind": "select", "el": el, "value": value, "label": value}
        else:
            ev = {"kind": "click", "el": el}
        self.queue.append({**ev, "app": name, "window": window})
        self.queue.append({"kind": "window", "app": name, "title": app.window})


# ---- 만들어진 과제 코드 쪽: a360kit.desktop.Window가 쓰는 pywinauto 모양 흉내 ----
class _El:
    def __init__(self, app: FakeApp, c: dict[str, Any]):
        self.app, self.c = app, c

    def click_input(self, **kw: Any) -> None:
        self.app.do(self.c, "click")

    def set_edit_text(self, text: str) -> None:
        self.app.do(self.c, "fill", text)

    def select(self, item: str) -> None:
        self.app.do(self.c, "select", item)

    def type_keys(self, keys: str, **kw: Any) -> None:
        pass

    def window_text(self) -> str:
        return self.c["name"]

    def get_value(self) -> str:
        return self.app.values.get(self.c["auto_id"] or self.c["name"], "")


class FakeSpec:
    def __init__(self, app: FakeApp, title_re: str | None, crit: dict[str, Any] | None = None):
        self.app, self.title_re, self.crit = app, title_re or ".*", crit

    def _window_ok(self) -> bool:
        return bool(re.match(self.title_re, self.app.window))

    def child_window(self, **crit: Any) -> "FakeSpec":
        return FakeSpec(self.app, self.title_re, crit)

    def _matches(self) -> list[dict[str, Any]]:
        if not self._window_ok():
            return []
        crit = dict(self.crit or {})
        idx = crit.pop("found_index", None)
        key = {"title": "name", "auto_id": "auto_id", "control_type": "ct", "class_name": "cls"}
        out = [c for c in self.app.controls()
               if all((re.match(v, c["name"]) if k == "title_re" else c[key[k]] == v) for k, v in crit.items())]
        return out[idx:idx + 1] if idx is not None else out

    def exists(self, timeout: float = 0) -> bool:
        return self._window_ok() if self.crit is None else len(self._matches()) == 1

    def wait(self, *a: Any, **kw: Any) -> None:
        if not self._window_ok():
            raise TimeoutError(f"창을 찾지 못함: {self.title_re}")

    def wrapper_object(self) -> Any:
        if self.crit is None:
            app = self.app

            class W:
                def window_text(self) -> str:
                    return app.window

                def set_focus(self) -> None:
                    app.fronted = getattr(app, "fronted", 0) + 1
            return W()
        return _El(self.app, self._matches()[0])

    def print_control_identifiers(self, depth: int = 6, filename: str | None = None) -> None:
        lines = [f'   | child_window(title="{c["name"]}", ' + (f'auto_id="{c["auto_id"]}", ' if c["auto_id"] else "")
                 + f'control_type="{c["ct"]}")' for c in self.app.controls()]
        with open(filename, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
