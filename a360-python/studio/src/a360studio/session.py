"""한 과제에서 쓰는 대상(사이트, 프로그램) 여러 개를 하나로 묶은 세션.

업무는 한 시스템에서만 하지 않는다. 사이트 여러 개와 데스크톱 프로그램 여러 개를 오가며 한다.
그래서 과제는 '대상' 목록을 갖는다.
    {"kind": "web", "name": "ERP", "url": "https://..."}            사이트: 한 브라우저의 탭 하나
    {"kind": "desktop", "name": "SAP", "path": "C:\\...\\app.exe"}  프로그램: 실행 파일 경로 (떠 있으면 붙고, 없으면 실행)
name은 셀렉터 키의 맨 앞 이름이자 ctx.secret(name)의 이름이다.

모든 대상의 이벤트는 events 목록 하나에 일어난 순서대로 쌓이고, 이벤트마다 target(대상 이름)이 붙는다.
'지금 대상'(active)은 말로 지시하기에서 화면 요소를 읽고 조작할 대상이다. 녹화 중에는 사람이 마지막으로 만진 대상을 따라간다.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable

from .desk import DesktopHub, is_win

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


BROWSERS = {"msedge.exe", "chrome.exe", "chromium.exe", "msedgewebview2.exe"}


def _same_name(a: str, b: str) -> bool:
    """만든 코드에서 변수 이름이 같아지는 이름인지 (대소문자, - 와 _ 차이는 같은 이름으로 본다)."""
    return a.lower().replace("-", "_") == b.lower().replace("-", "_")


def _exe(path: str) -> str:
    return path.replace("/", "\\").rsplit("\\", 1)[-1].lower()


def clean_targets(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """화면에서 받은 대상 목록을 검사하고 정리한다."""
    out: list[dict[str, Any]] = []
    for i, t in enumerate(raw or [], 1):
        kind = "desktop" if t.get("kind") == "desktop" else "web"
        name = (t.get("name") or "").strip()
        where = (t.get("path") if kind == "desktop" else t.get("url")) or ""
        where = where.strip().strip('"')
        if not name and not where:
            continue  # 빈 줄
        if not name and where:  # 이름을 비우면 주소나 파일 이름에서 만든다
            from .recording import slug, system_slug

            name = (system_slug(None, where if "://" in where else "https://" + where) if kind == "web"
                    else slug(where.replace("/", "\\").rsplit("\\", 1)[-1].rsplit(".", 1)[0], "APP"))
            if not NAME_RE.match(name):
                name = f"{'SITE' if kind == 'web' else 'APP'}{i}"
        if not NAME_RE.match(name):
            raise ValueError(f"대상 {i}의 이름은 영어로 시작하는 영어, 숫자, _ 로 적어 주세요 (예: ERP). 지금: '{name}'")
        if any(_same_name(o["name"], name) for o in out):
            raise ValueError(f"대상 이름이 겹칩니다: {name} (이름 칸에 서로 다른 이름을 적어 주세요)")
        if not where:
            raise ValueError(f"대상 '{name}'의 " + ("실행 파일 경로를" if kind == "desktop" else "주소를") + " 넣어 주세요")
        if kind == "desktop":
            exe = _exe(where)
            if exe in BROWSERS:
                raise ValueError(f"대상 '{name}': 브라우저({exe})는 프로그램이 아니라 '사이트 추가'로 주소를 넣어 주세요")
            if any(o["kind"] == "desktop" and _exe(o["path"]) == exe for o in out):
                raise ValueError(f"같은 프로그램({exe})이 대상에 두 번 들어 있습니다. 한 번만 넣어 주세요")
            out.append({"kind": "desktop", "name": name, "path": where})
        else:
            if not re.match(r"^[a-z][a-z0-9+.-]*://", where, re.I):
                where = "https://" + where
            out.append({"kind": "web", "name": name, "url": where})
    if not out:
        raise ValueError("대상을 하나 이상 넣어 주세요 (사이트 주소나 프로그램 실행 파일 경로)")
    return out


class MultiSession:
    def __init__(self, targets: list[dict[str, Any]], *, web_factory: Callable[..., Any],
                 desktop_factory: Callable[[], Any]):
        self.events: list[dict[str, Any]] = []
        self.targets: list[dict[str, Any]] = []
        self.web: Any = None
        self.desk: DesktopHub | None = None
        self.active: str | None = None
        self._web_factory, self._desktop_factory = web_factory, desktop_factory
        try:
            for t in targets:
                self.add(t)
        except Exception:
            self.close()
            raise
        if self.targets:
            self.use(self.targets[0]["name"])

    # ---- 대상 ----------------------------------------------------------------
    def spec(self, name: str | None = None) -> dict[str, Any]:
        name = name or self.active
        return next(t for t in self.targets if t["name"] == name)

    def add(self, t: dict[str, Any]) -> None:
        """대상을 더한다 (작업 중에도 가능). 사이트는 새 탭, 프로그램은 실행 파일 경로로 붙거나 실행."""
        if any(_same_name(o["name"], t["name"]) for o in self.targets):
            raise ValueError(f"대상 이름이 겹칩니다: {t['name']}")
        clean_targets([*self.targets, t])  # 같은 프로그램 두 번, 브라우저를 프로그램으로 넣는 것 등을 여기서도 막는다
        if t["kind"] == "desktop":
            if self.desk is None:
                self.desk = DesktopHub(self._desktop_factory(), self.events)
            self.desk.add(t["name"], t["path"])
        elif self.web is None:
            self.web = self._web_factory(t["url"], events=self.events, name=t["name"])
        else:
            self.web.open_tab(t["name"], t["url"])
        self.targets.append(dict(t))
        self.active = t["name"]

    def use(self, name: str) -> None:
        t = self.spec(name)
        self.active = name
        if t["kind"] == "web":
            self.web.use(name)

    def follow(self) -> None:
        """녹화 중: 사람이 마지막으로 만진 대상을 '지금 대상'으로 삼는다 (화면 그림이 따라가게)."""
        for ev in reversed(self.events):
            if ev.get("target") and ev.get("kind") != "nav":
                if ev["target"] != self.active and any(t["name"] == ev["target"] for t in self.targets):
                    self.active = ev["target"]
                    if self.spec()["kind"] == "web" and self.web.alive(self.active):
                        self.web.page = self.web.tabs[self.active]
                return

    # ---- 웹 세션과 같은 이름 (지금 대상 기준) -----------------------------------
    @property
    def kind(self) -> str:
        return self.spec()["kind"] if self.active else "web"

    @property
    def page(self) -> Any:
        return self.web.page if self.web is not None else None

    @property
    def context(self) -> Any:
        return self.web.context if self.web is not None else None

    @property
    def web_open(self) -> bool:
        return self.web is not None and not self.web.closed

    @property
    def closed(self) -> bool:
        """대상이 모두 닫혔으면 닫힌 것으로 본다."""
        alive = self.web_open or (self.desk is not None and any(self.desk.alive(n) for n in self.desk.names()))
        return not alive

    def gone(self, name: str | None = None) -> bool:
        t = self.spec(name)
        return not (self.web_open and self.web.alive(t["name"])) if t["kind"] == "web" else not self.desk.alive(t["name"])

    def pump(self, ms: int = 200) -> None:
        if self.web_open:
            self.web.pump(ms)
        else:
            end = time.monotonic() + ms / 1000
            while self.desk is not None and time.monotonic() < end:
                self.desk.drain()
                time.sleep(0.05)
        if self.desk is not None:
            self.desk.drain()

    def settle(self) -> None:
        if self.kind == "web" and self.web_open:
            self.web.settle()
        elif self.web_open:
            self.web.pump(100)
        if self.desk is not None:
            end = time.monotonic() + (0.5 if self.kind == "desktop" else 0.1)
            while time.monotonic() < end:
                self.desk.drain()
                time.sleep(0.05)
            self.desk.sync_titles()
            self.desk.drain()

    def trouble(self) -> str | None:
        return self.desk.trouble() if self.desk is not None else None

    def location(self) -> str:
        return self.desk.location(self.active) if self.kind == "desktop" else self.web.page.url

    def title(self) -> str:
        return self.desk.titles.get(self.active, "") if self.kind == "desktop" else self.web.title()

    def elements(self) -> list[dict[str, Any]]:
        return self.desk.elements(self.active) if self.kind == "desktop" else self.web.elements()

    def screenshot(self) -> bytes | None:
        return self.desk.screenshot(self.active) if self.kind == "desktop" else self.web.screenshot()

    def has_text(self, text: str) -> bool:
        return self.desk.has_text(self.active, text)

    def read(self, el: dict[str, Any]) -> str:
        """프로그램 화면에서 이 요소의 값을 읽는다 (비밀번호 칸은 읽지 않는다)."""
        return self.desk.read(self.active, el)

    def act(self, el: dict[str, Any], do: str, value: str | None = None, key: str | None = None) -> None:
        self.desk.act(self.active, el, do, value, key)

    def first_location(self, name: str) -> str | None:
        """그 대상의 처음 화면 (코드 만들기에서 시작 위치로 쓴다)."""
        return next((ev["url"] for ev in self.events if ev.get("kind") == "nav" and ev.get("target") == name), None)

    def close(self) -> None:
        if self.web is not None:
            self.web.close()
        if self.desk is not None:
            self.desk.close()


__all__ = ["MultiSession", "clean_targets", "is_win"]
