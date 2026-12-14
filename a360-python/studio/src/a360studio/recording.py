"""녹화 이벤트 -> 단계별 조작 목록 + 셀렉터.

조작(action) 형식
    {"do": "click" | "fill" | "select" | "press" | "goto" | "expect",
     "key": "ERP.login.user_id", "value": ..., "label": ..., "secret": "user" | "password" | None,
     "url_after": "https://.../next", "step": "단계 이름", "frame_url": ..., "critical": bool,
     "text": ... (expect 전용), "target": 대상 이름 (여러 사이트, 프로그램을 섞은 과제)}

그 밖의 조작과 표시
    {"do": "read", "key": ..., "var": "금액", "what": "text" | "table"}   화면에서 값 읽기 (values["금액"]에 담긴다)
    {"do": "upload", "key": 파일 선택 칸, "value": 녹화 때 고른 파일 이름}
    "id": "키#n"           값의 출처, 되돌릴 수 없는 버튼 여부 등을 사람이 고칠 때(edits) 가리키는 이름
    "src": {"type": "input" | "fixed" | "var" | "row" | "secret", "name": ..., "value": ...}   넣는 값의 출처
    "download": 파일 이름   이 클릭으로 파일을 내려받음
    "opens_popup": n, "popup": n   이 클릭으로 새 창 n이 열림 / 새 창 n 안에서 한 조작

대상(target)이 있는 이벤트는 그 이름을 셀렉터 키의 맨 앞(시스템 이름)으로 쓰고, 화면 이동도 대상마다 따로 따진다.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from .desk import is_win, title_of, uia_candidates

_SLUG = re.compile(r"[^\w-]+", re.UNICODE)
_TEXTLIKE = {"", "text", "password", "email", "number", "search", "tel", "url", "date", "datetime-local",
             "month", "time", "week"}
# 되돌릴 수 없는 클릭으로 보이는 글자. 자동 복구 기준을 더 엄격하게(critical=True) 한다
_CRITICAL = re.compile(r"(제출|승인|결재|상신|저장|삭제|등록|확정|전송|submit|approve|delete|save|send|confirm)", re.I)
FP_KEYS = ("tag", "type", "role", "label", "text", "placeholder", "name", "prev_text", "next_text",
           "nth_of_type", "total_of_type")
NAV_WINDOW_MS = 15000  # 클릭 뒤 이 시간 안에 주소가 바뀌면 그 클릭 때문에 바뀐 것으로 본다


def slug(text: Any, default: str = "x") -> str:
    s = _SLUG.sub("_", str(text or "").strip()).strip("_")[:40]
    return s or default


def screen_of(url: str) -> str:
    if is_win(url):  # 데스크톱: 창 제목이 화면 이름
        return slug(title_of(url), "main")
    path = [p for p in urlparse(url or "").path.split("/") if p]
    return slug(path[-1].rsplit(".", 1)[0] if path else "main", "main")


def system_slug(system: str | None, url: str) -> str:
    if is_win(url) and not system:
        return "APP"
    s = slug(system or (urlparse(url or "").hostname or "").split(".")[0], "")
    if not s or not s[0].isascii() or not s[0].isalpha():
        s = "SYSTEM" if not s else "S_" + s
    return s


def candidates(facts: dict[str, Any]) -> list[dict[str, str]]:
    """1순위부터: 고유한 css(id, data-test, name...) -> xpath -> 보이는 글자."""
    if facts.get("uia"):
        return uia_candidates(facts)
    out: list[dict[str, str]] = []
    if facts.get("css"):
        out.append({"type": "css", "value": facts["css"]})
    elif facts.get("data_test"):
        out.append({"type": "css", "value": f'[data-test="{facts["data_test"]}"], [data-testid="{facts["data_test"]}"]'})
    if facts.get("xpath"):
        out.append({"type": "xpath", "value": facts["xpath"]})
    if facts.get("text") and facts.get("tag") in ("a", "button", "span", "div", "td", "th", "label", "li"):
        out.append({"type": "text", "value": facts["text"]})
    return out


def fingerprint(facts: dict[str, Any]) -> dict[str, Any]:
    return {k: facts[k] for k in FP_KEYS if facts.get(k) not in ("", None)}


def read_facts(facts: dict[str, Any]) -> dict[str, Any]:
    """값을 읽는 요소의 특징에서 '지금 들어 있는 글자'를 뺀다.

    그 글자가 바로 읽으려는 값(금액, 문서 번호)이고 실행 때마다 달라진다. 셀렉터로 쓰면 안 되고,
    파일이나 LLM 질문에 남겨도 안 된다. 옆 칸의 글자(label, prev_text, next_text)도 같은 이유로 뺀다.
    """
    out = {k: v for k, v in facts.items() if k not in ("text", "label", "prev_text", "next_text")}
    if out.get("uia"):
        out["uia"] = {k: v for k, v in out["uia"].items() if k != "title"}
    return out


class Builder:
    """이벤트를 차례로 넣으면 조작 목록과 셀렉터 사전을 만든다."""

    def __init__(self, system: str | None = None, targets: list[dict[str, Any]] | None = None):
        self.system = system
        self.targets = list(targets or [])
        self.starts: dict[str | None, str] = {}  # 대상 -> 처음 위치
        self.actions: list[dict[str, Any]] = []
        self.selectors: dict[str, dict[str, Any]] = {}
        self.start_url: str | None = None
        self.warnings: list[str] = []
        self._ids: dict[tuple, str] = {}
        self._last_nav_t = 0
        self._reads = 0

    # ---- 셀렉터 키 ----------------------------------------------------------
    def key_for(self, facts: dict[str, Any], url: str, target: str | None = None) -> str:
        screen = screen_of(url)
        uia = facts.get("uia")
        if uia and (uia.get("auto_id") or uia.get("title")):  # 몇 번째인지(index)는 읽는 방법에 따라 없을 수 있어 뺀다
            uia = {k: v for k, v in uia.items() if k != "index"}
        ident = (target, screen, repr(sorted(uia.items())) if uia else
                 facts.get("css") or facts.get("xpath") or repr(sorted(fingerprint(facts).items())))
        if ident in self._ids:
            return self._ids[ident]
        sys_ = target or system_slug(self.system, url)
        text = facts.get("text") or ""
        if facts.get("tag") in ("select", "textarea") or text.strip().isdigit():
            text = ""  # 선택 상자의 글자는 옵션 전체, 숫자만 있는 글자는 바뀌는 값이라 이름으로 쓰지 않는다
        elem = slug(facts.get("id") or facts.get("data_test") or facts.get("name") or facts.get("label")
                    or facts.get("placeholder") or text or facts.get("cls") or facts.get("tag"), "element")
        base = f"{sys_}.{screen}.{elem}"
        key, i = base, 2
        while key in self.selectors:
            key, i = f"{base}_{i}", i + 1
        self._ids[ident] = key
        self.selectors[key] = {"candidates": candidates(facts), "fingerprint": fingerprint(facts)}
        return key

    def _last_of(self, tgt: str | None, dos: tuple[str, ...] = ("click", "press", "select", "fill")) -> dict[str, Any] | None:
        return next((a for a in reversed(self.actions) if a.get("target") == tgt and a.get("do") in dos), None)

    # ---- 이벤트 -------------------------------------------------------------
    def add(self, ev: dict[str, Any], step: str | None = None) -> None:
        """이벤트 하나를 넣는다. 그 이벤트가 어느 조작에 들어갔는지도 적어 둔다 (조작의 "_evs": 단계 이름을 붙일 때 쓴다)."""
        n, last = len(self.actions), (self.actions[-1] if self.actions else None)
        self._touched: dict[str, Any] | None = None
        self._add(ev, step)
        a = self._touched
        if a is None and self.actions and (len(self.actions) > n or self.actions[-1] is not last):
            a = self.actions[-1]
        elif a is None and last is not None and ev.get("kind") in ("input", "select") and self.actions and self.actions[-1] is last:
            a = last
        if a is not None:
            a.setdefault("_evs", []).append(ev)

    def _add(self, ev: dict[str, Any], step: str | None = None) -> None:
        kind = ev.get("kind")
        last = self.actions[-1] if self.actions else None
        if kind == "nav":
            if not ev.get("popup"):  # 새 창 안의 화면 이동은 본 화면의 이동이 아니다
                self._nav(ev, last, step)
            return
        if kind == "download":  # 그 대상의 마지막 클릭이 파일을 내려받았다
            a = self._last_of(ev.get("target"), ("click",))
            if a is not None:
                a["download"] = str(ev.get("name") or "")
                self._touched = a
            return
        if kind == "popup" and ev.get("target"):  # 그 대상의 마지막 클릭이 새 창을 열었다
            a = self._last_of(ev.get("target"), ("click",))
            if a is not None:
                a["opens_popup"] = ev.get("popup")
                self._touched = a
            else:
                self.warnings.append("새 창(팝업)이 열렸는데 어느 클릭으로 열렸는지 알 수 없습니다.")
            return
        if kind == "dialog":  # 사이트가 띄운 알림/확인 창: 그 대상의 마지막 조작에 적어 둔다
            for a in reversed(self.actions):
                if a.get("target") == ev.get("target") and a.get("do") != "expect":
                    a["dialog"] = str(ev.get("message") or "")[:120]
                    self._touched = a
                    break
            return
        if kind == "popup":
            self.warnings.append("새 창(팝업)이 열렸습니다. 새 창 안의 조작은 아직 녹화하지 않습니다.")
            return
        tgt = ev.get("target")
        if kind == "expect":
            self.actions.append({"do": "expect", "text": ev.get("text"), "url": ev.get("url_part"), "step": step,
                                 "target": tgt})
            return
        facts = ev.get("el") or {}
        if kind == "read":
            facts = read_facts(facts)
        if self.start_url is None and ev.get("url"):
            self.start_url = ev["url"]
        if tgt not in self.starts and ev.get("url"):
            self.starts[tgt] = ev["url"]
        key = self.key_for(facts, ev.get("url", ""), tgt)
        base = {"key": key, "step": step, "t": ev.get("t", 0), "screen_url": ev.get("url", ""), "target": tgt}
        if ev.get("frame_url"):
            base["frame_url"] = ev["frame_url"]
            fu = urlparse(ev["frame_url"])
            # 실행 때 이 iframe 안에서 찾게 셀렉터에 적어 둔다 (iframe 주소의 경로. 경로가 없으면 서버 이름)
            self.selectors[key]["frame"] = fu.path if fu.path not in ("", "/") else fu.netloc
        if ev.get("popup"):
            base["popup"] = ev["popup"]
        if ev.get("src"):
            base["src"] = dict(ev["src"])
        if kind == "read":
            self._reads += 1
            self.actions.append({"do": "read", **base, "var": ev.get("var") or f"값{self._reads}",
                                 "what": ev.get("what") or "text"})
            return
        if kind == "upload":
            if (last and last.get("do") == "click" and last.get("target") == tgt and not last.get("url_after")
                    and last.get("download") is None and not last.get("opens_popup")
                    and 0 <= ev.get("t", 0) - last.get("t", 0) <= 120000):
                self.actions.pop()  # 파일 고르기 창을 띄운 클릭: 실행 때는 창을 띄우지 않고 파일을 바로 넣는다
            self.actions.append({"do": "upload", **base, "value": ", ".join(ev.get("files") or [])})
            return
        tag, itype = facts.get("tag"), facts.get("input_type", "")
        if kind == "click":
            if tag in ("textarea", "select", "option") or (tag == "input" and itype in _TEXTLIKE):
                return  # 입력칸에 커서를 놓는 클릭은 기록하지 않는다 (입력이 따로 기록됨)
            label = facts.get("text") or facts.get("label") or ""
            self.actions.append({"do": "click", **base, "critical": bool(_CRITICAL.search(label))})
        elif kind == "input":
            secret = "password" if ev.get("secret") else None
            if last and last.get("do") == "fill" and last.get("key") == key and last.get("step") == step:
                last["value"] = ev.get("value")
                last["t"] = ev.get("t", 0)
                if ev.get("src"):
                    last["src"] = dict(ev["src"])
                if ev.get("secret"):
                    last["secret"] = "password"
                return
            self.actions.append({"do": "fill", **base, "value": ev.get("value"), "secret": secret})
        elif kind == "select":
            if last and last.get("do") == "select" and last.get("key") == key and last.get("step") == step:
                self.actions.pop()
            self.actions.append({"do": "select", **base, "value": ev.get("value"), "label": ev.get("label")})
        elif kind == "press":
            self.actions.append({"do": "press", **base, "value": ev.get("key", "Enter")})

    def _nav(self, ev: dict[str, Any], last: dict[str, Any] | None, step: str | None) -> None:
        url, t, tgt = ev.get("url", ""), ev.get("t", 0), ev.get("target")
        if self.start_url is None:
            self.start_url = url
        if tgt not in self.starts:  # 이 대상의 처음 위치
            self.starts[tgt] = url
            self._last_nav_t = t
            return
        if last is not None and last.get("target") != tgt:
            # 다른 대상에서 한 조작 때문에 바뀐 것이 아니다. 이 대상에서 조금 전에 한 조작이 늦게 화면을 바꾼 것인지 본다
            last = next((a for a in reversed(self.actions) if a.get("target") == tgt and a.get("do") != "expect"), None)
            if last is not None and not (0 <= t - last.get("t", 0) <= NAV_WINDOW_MS):
                last = None
        mine = any(a.get("target") == tgt for a in self.actions)
        # 프로그램 창은 글자를 넣다가 다음 창으로 넘어가기도 한다 (Enter 등). 입력 뒤의 창 바뀜도 그 입력에 붙인다
        causes = ("click", "press", "select", "goto") + (("fill",) if url.startswith("win://") else ())
        if last and last.get("do") in causes and 0 <= t - last.get("t", 0) <= NAV_WINDOW_MS:
            last["url_after"] = url  # 다시 바뀌면(리다이렉트) 마지막 주소로 덮어쓴다
            last["t"] = t
            self._touched = last
        elif not mine and self._same_page(url, self.starts[tgt]):
            pass
        elif not mine and tgt is not None:
            self.starts[tgt] = url  # 아직 아무것도 안 한 대상이 스스로 바뀐 것(로그인 화면으로 넘김 등): 처음 위치로 본다
        else:
            self.actions.append({"do": "goto", "url": url, "step": step, "t": t, "target": tgt})
        self._last_nav_t = t

    @staticmethod
    def _same_page(a: str, b: str | None) -> bool:
        return bool(b) and a.split("#")[0] == b.split("#")[0]

    # ---- 마무리 -------------------------------------------------------------
    def finish(self) -> list[dict[str, Any]]:
        """로그인 ID 추정: 비밀번호 칸 바로 앞의 글자 입력은 자격 증명의 user로 받는다."""
        for i, a in enumerate(self.actions):
            if a.get("secret") == "password" and i > 0:
                prev = self.actions[i - 1]
                if prev.get("do") == "fill" and not prev.get("secret") and not prev.get("src") and prev.get("target") == a.get("target") and screen_of(prev.get("screen_url", "")) == screen_of(a.get("screen_url", "")):
                    prev["secret"] = "user"
        counts: dict[str, int] = {}
        for a in self.actions:  # 사람이 고칠 때 가리키는 이름: 같은 요소를 여러 번 쓰면 #2, #3
            if a.get("key"):
                counts[a["key"]] = counts.get(a["key"], 0) + 1
                a["id"] = f"{a['key']}#{counts[a['key']]}"
        return self.actions

    def apply_edits(self, edits: dict[str, Any] | None) -> None:
        """사람이 정한 것(값의 출처, 읽은 값 이름, 되돌릴 수 없는 버튼 여부, 빼기)을 조작에 반영한다."""
        if not edits:
            return
        for a in self.actions:
            e = edits.get(a.get("id") or "")
            if not e:
                continue
            if e.get("src") and a["do"] in ("fill", "select", "upload"):
                a["src"] = dict(e["src"])
                if e["src"].get("type") == "secret":
                    a["secret"] = a.get("secret") or "password"
                elif a.get("secret"):
                    a["secret"] = None
            if "critical" in e and a["do"] == "click":
                a["critical"] = bool(e["critical"])
            if a["do"] == "read":
                a["var"] = (e.get("var") or a["var"]).strip() or a["var"]
                a["what"] = e.get("what") or a["what"]
                if "match" in e:  # 표에서 줄을 찾아 읽기: {"col": 열 제목 또는 번호, "src": 찾을 값의 출처}
                    a["match"] = dict(e["match"]) if e["match"] else None
        self.actions = [a for a in self.actions if not (edits.get(a.get("id") or "") or {}).get("drop")]


def build(events: list[dict[str, Any]], system: str | None = None,
          targets: list[dict[str, Any]] | None = None, edits: dict[str, Any] | None = None) -> Builder:
    b = Builder(system, targets)
    for ev in events:
        b.add(ev, ev.get("step"))
    b.finish()
    b.apply_edits(edits)
    return b


def assign_steps(events: list[dict[str, Any]], names: list[str | None], b: Builder) -> None:
    """녹화 기록에 단계 이름을 붙인다 (names: 조작마다의 단계 이름, b.actions와 같은 순서).

    녹화로 만든 과제도 단계를 지우고, 옮기고, 이어서 만들 수 있게 한다. 같은 이름이 떨어져서 두 번 나오면 (2)를 붙인다.
    """
    seen: dict[str, int] = {}
    prev_raw: str | None = None
    cur: str | None = None
    for a, raw in zip(b.actions, names):
        if raw is None:
            continue
        if raw != prev_raw:
            seen[raw] = seen.get(raw, 0) + 1
            cur = raw if seen[raw] == 1 else f"{raw} ({seen[raw]})"
            prev_raw = raw
        for ev in a.get("_evs", []):
            ev.setdefault("step", cur)
