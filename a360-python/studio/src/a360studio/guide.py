"""말로 지시하며 한 단계씩 실행해 과제를 만든다.

흐름: 사람이 지시 -> (LLM 또는 직접 명령) 조작 계획 -> 사람이 실행 승인 -> 브라우저에서 실행 -> 결과 화면 확인
-> 사람이 "맞음"이라고 한 단계만 스크립트에 쌓는다. 틀리면 그 단계를 버리고 화면을 되돌린다.
조작은 브라우저에서 실제로 일어나므로, 시연 녹화와 같은 녹화기가 셀렉터와 지문을 기록한다.
"""
from __future__ import annotations

import getpass
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from . import codegen, recording
from .brains import Brain, LLMFailed, NoLLM

ROLE_KO = {"textbox": "입력칸", "button": "버튼", "link": "링크", "combobox": "선택상자", "checkbox": "체크박스",
           "radio": "라디오", "tab": "탭", "menuitem": "메뉴", "option": "항목"}
MAX_ELEMENTS = 150

SYSTEM = """너는 웹 업무 자동화 스크립트를 사람과 함께 한 단계씩 만드는 도우미다.
사람의 지시 하나를 '지금 화면'에서 실행할 조작 몇 개로 바꾼다. 화면 목록에 없는 요소는 쓰지 않는다.
조작 종류:
  {"do": "click", "el": 번호}
  {"do": "fill", "el": 번호, "value": "넣을 글자"}
  {"do": "select", "el": 번호, "value": "선택상자에서 고를 항목의 보이는 글자"}
  {"do": "press", "el": 번호, "key": "Enter"}
  {"do": "goto", "url": "주소"}
  {"do": "expect", "text": "이 단계가 끝난 뒤 화면에 보여야 할 글자"}
  {"do": "read", "el": 번호, "name": "읽은 값에 붙일 이름"}   화면의 글자를 읽어 둔다 (금액, 문서 번호 등. 표 전체는 "what": "table")
규칙:
- 앞에서 읽어 둔 값을 넣을 때는 value에 "{{var:이름}}"이라고 쓴다. 읽은 값 자체는 너에게 보이지 않는다.
- 비밀번호, 주민번호 같은 비밀 값은 절대 지어내지 말고 value에 "{{secret}}"라고 쓴다.
- 사람이 정해 줘야 하는 값(날짜, 거래처 등)이 지시에 없으면 value에 "{{ask:무엇을 물을지}}"라고 쓴다.
- 지시가 모호하거나 화면에 맞는 요소가 없으면 actions를 비우고 say에 무엇이 필요한지 쓴다.
- 화면이 바뀔 조작이면 마지막에 expect로 바뀐 화면에서 보일 글자를 하나 넣으면 좋다(확실할 때만).
반드시 JSON 하나로만 답한다: {"say": "한 줄 설명", "actions": [ ... ]}"""

SYSTEM_DESKTOP = (SYSTEM.replace("웹 업무 자동화", "Windows 데스크톱 프로그램 업무 자동화")
                  .replace('  {"do": "goto", "url": "주소"}\n', "")
                  .replace("화면이 바뀔 조작이면", "창이나 화면이 바뀔 조작이면"))

HELP = """명령 (그 밖의 말은 모두 LLM에게 지시로 보냅니다)
  목록            지금 화면의 요소 번호 보기 (목록 전체: 모두 보기)
  클릭 3          3번 요소 클릭
  입력 5 홍길동     5번 입력칸에 글자 넣기
  비번 6          6번 칸에 비밀 값 넣기 (화면에 안 보이게 묻고, 저장하지 않음)
  선택 7 2024년    7번 선택상자에서 '2024년' 고르기
  엔터 5          5번 칸에서 Enter 누르기
  이동 https://... 주소로 이동
  확인 조회 결과    화면에 '조회 결과' 글자가 보이는지 확인 단계 추가
  직접            브라우저에서 직접 조작하고 그 조작을 한 단계로 넣기
  취소            마지막으로 넣은 단계 빼기
  저장            지금까지 쌓은 단계로 과제 폴더 만들기
  TEST            저장한 뒤 새 브라우저로 처음부터 실행해 보기
  끝              저장하고 마치기"""


# ---- 입력 창구 ---------------------------------------------------------------
class Console:
    """터미널 입출력. 입력을 기다리는 동안에도 브라우저 이벤트를 계속 받도록 별도 스레드에서 읽는다."""

    def __init__(self, session: Any):
        self.session = session

    def say(self, text: str) -> None:
        print(text, flush=True)

    def ask(self, prompt: str, secret: bool = False) -> str:
        q: queue.Queue = queue.Queue()

        def read() -> None:
            try:
                q.put(getpass.getpass(prompt) if secret else input(prompt))
            except EOFError:
                q.put("끝")

        threading.Thread(target=read, daemon=True).start()
        while True:
            try:
                return q.get(timeout=0.05)
            except queue.Empty:
                self.session.pump(150)


class ScriptedConsole:
    """TEST용: 정해 둔 입력을 차례로 돌려준다."""

    def __init__(self, session: Any, answers: list[str]):
        self.session, self.answers, self.out = session, list(answers), []

    def say(self, text: str) -> None:
        self.out.append(text)

    def ask(self, prompt: str, secret: bool = False) -> str:
        self.session.pump(100)
        self.out.append(prompt)
        return self.answers.pop(0) if self.answers else "끝"


# ---- 화면 요약 -----------------------------------------------------------------
def describe(el: dict[str, Any]) -> str:
    kind = ROLE_KO.get(el.get("role", ""), el.get("tag", ""))
    # 글자만 있는 요소(표의 칸 등)는 그 글자가 이름이다. 입력칸은 라벨(옆 칸의 글자)이 이름이다
    first = ("text", "label") if el.get("tag") in ("td", "th", "span", "div", "a", "button", "li", "p") else ("label", "text")
    name = el.get(first[0]) or el.get(first[1]) or el.get("placeholder") or el.get("name") or el.get("id") or ""
    extra = []
    if el.get("placeholder") and el.get("placeholder") != name:
        extra.append(f"안내글 '{el['placeholder']}'")
    if el.get("type") == "password":
        extra.append("비밀번호")
    return f"[{el['idx']}] {kind} \"{name[:60]}\"" + (f" ({', '.join(extra)})" if extra else "")


def _identity(el: dict[str, Any]) -> tuple:
    return tuple(el.get(k) for k in ("tag", "type", "role", "label", "text", "placeholder", "name", "id", "nth_of_type"))


def build_prompt(instruction: str, url: str, title: str, elements: list[dict[str, Any]], history: list[str]) -> str:
    shown = elements[:MAX_ELEMENTS]
    lines = [f"지금 화면: {title} ({url})", "", "화면 요소 (번호, 종류, 이름):"]
    lines += [describe(e) for e in shown]
    if len(elements) > len(shown):
        lines.append(f"... 그 밖에 {len(elements) - len(shown)}개 생략")
    if history:
        lines += ["", "지금까지 완료한 단계:"] + [f"- {h}" for h in history[-10:]]
    lines += ["", f"사람의 지시: {instruction}"]
    return "\n".join(lines)


def parse_answer(text: str) -> dict[str, Any]:
    s = (text or "").strip()
    m = re.search(r"\{.*\}", s, re.S)  # 앞뒤 설명이나 ``` 표시가 붙어도 JSON 부분만 쓴다
    if not m:
        raise ValueError("답에서 JSON을 찾지 못했습니다")
    data = json.loads(m.group(0))
    acts = data.get("actions") or []
    if not isinstance(acts, list):
        raise ValueError("actions가 목록이 아닙니다")
    for a in acts:
        if a.get("do") not in ("click", "fill", "select", "press", "goto", "expect", "read"):
            raise ValueError(f"알 수 없는 조작: {a.get('do')}")
        if a["do"] in ("click", "fill", "select", "press", "read") and not isinstance(a.get("el"), int):
            raise ValueError(f"{a['do']}에 요소 번호(el)가 없습니다")
    return {"say": str(data.get("say") or ""), "actions": acts}


_DIRECT = {"클릭": "click", "입력": "fill", "비번": "fill", "선택": "select", "엔터": "press", "이동": "goto", "확인": "expect",
           "읽기": "read"}


def parse_direct(line: str) -> list[dict[str, Any]] | None:
    parts = line.split(maxsplit=2)
    if not parts or parts[0] not in _DIRECT:
        return None
    do = _DIRECT[parts[0]]
    if do == "goto":
        return [{"do": "goto", "url": line.split(maxsplit=1)[1].strip()}] if len(parts) > 1 else []
    if do == "expect":
        return [{"do": "expect", "text": line.split(maxsplit=1)[1].strip()}] if len(parts) > 1 else []
    if len(parts) < 2 or not parts[1].isdigit():
        return []
    a: dict[str, Any] = {"do": do, "el": int(parts[1])}
    if parts[0] == "비번":
        a["value"] = "{{secret}}"
    elif do in ("fill", "select"):
        a["value"] = parts[2] if len(parts) > 2 else ""
    elif do == "press":
        a["key"] = parts[2] if len(parts) > 2 else "Enter"
    elif do == "read":
        a["name"] = parts[2].strip() if len(parts) > 2 else ""
    return [a]


def plan_text(a: dict[str, Any], by_idx: dict[int, dict[str, Any]]) -> str:
    el = by_idx.get(a.get("el", -1))
    target = describe(el) if el else f"[{a.get('el')}] (화면에 없는 번호)"
    return {"click": f"클릭: {target}", "fill": f"입력: {target} <- '{a.get('value', '')}'",
            "select": f"선택: {target} <- '{a.get('value', '')}'", "press": f"키 {a.get('key', 'Enter')}: {target}",
            "goto": f"주소 이동: {a.get('url')}", "expect": f"확인: 화면에 '{a.get('text')}' 글자",
            "read": f"값 읽기: {target} -> '{a.get('name') or '값'}'" + (" (표 전체)" if a.get("what") == "table" else "")}[a["do"]]


# ---- 진행 (화면 없이 쓰는 핵심. 앱과 명령 창이 같이 쓴다) -------------------------------
_VERB = {"click": "클릭", "fill": "입력", "select": "선택", "press": "키 누르기", "goto": "주소 이동", "expect": "화면 확인",
         "read": "값 읽기", "upload": "파일 넣기"}
_VAR = re.compile(r"\{\{var:(.+?)\}\}")


def needs_of(actions: list[dict[str, Any]], by_idx: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """실행 전에 사람에게 받아야 하는 값 ({{secret}}, {{ask:...}})."""
    out = []
    for i, a in enumerate(actions):
        v = str(a.get("value") or "")
        el = by_idx.get(a.get("el", -1))
        target = describe(el) if el else ""
        if v == "{{secret}}":
            out.append({"i": i, "label": f"비밀 값 (화면에 안 보이고 저장하지 않음) {target}", "secret": True})
        else:
            m = re.fullmatch(r"\{\{ask:(.*)\}\}", v)
            if m:
                out.append({"i": i, "label": f"{m.group(1).strip()} {target}".strip(), "secret": False})
    return out


_TABLE_JS = """el => { const t = el.closest('table');
  if (!t) return [[(el.innerText || '').trim()]];
  return Array.from(t.rows).map(r => Array.from(r.cells).map(c => (c.innerText || '').trim())); }"""


class Workshop:
    """말로 지시하기의 핵심. 계획 -> (값 받기) -> 실행 -> 맞음/아니오. 사람과 묻고 답하는 일은 하지 않는다."""

    def __init__(self, session: Any, brain: Brain | None, out_dir: Path, *, system: str | None = None,
                 task_name: str | None = None, template: Path | None = None, targets: list[dict[str, Any]] | None = None):
        self.s, self.brain = session, brain
        self.targets = targets  # 대상 목록 (사이트, 프로그램). 없으면 사이트 하나짜리 옛 방식
        self.out_dir, self.system, self.task_name, self.template = Path(out_dir), system, task_name, template
        self.mark = len(session.events)
        self.values: dict[str, Any] = {}  # 화면에서 읽어 둔 값 (이 PC에만 있다. LLM에 보내지 않고 저장하지 않는다)
        self.edits: dict[str, Any] = {}   # 사람이 정한 것: 값의 출처, 되돌릴 수 없는 버튼 여부 등 (조작 id -> 설정)
        self.plan: dict[str, Any] = {}    # 반복 구간, 단계 조건
        self.mode = "guide"               # 처음 만든 방법 (record | guide). 코드 머리말에 적힌다
        self.last_list: list[dict[str, Any]] = []
        self.pending: dict[str, Any] | None = None  # 실행했고 맞음/아니오를 기다리는 단계

    @property
    def steps(self) -> list[dict[str, Any]]:
        """지금까지 넣은 단계 (기록에서 읽는다. 단계를 지우거나 순서를 바꾸면 기록이 바뀐다)."""
        names = dict.fromkeys(ev["step"] for ev in self.s.events if ev.get("step") and not ev.get("discard"))
        return [{"name": n} for n in names]

    def drop_step(self, name: str) -> str:
        n = 0
        for ev in self.s.events:
            if ev.get("step") == name and not ev.get("discard"):
                ev["discard"] = True
                n += 1
        return f"단계 '{name}'을(를) 뺐습니다. 화면은 그대로이니 필요하면 직접 되돌려 주세요." if n else "그런 단계가 없습니다."

    def rename_step(self, old: str, new: str) -> str:
        new = (new or "").strip()
        if not new or new == old:
            return "이름이 그대로입니다."
        if any(st["name"] == new for st in self.steps):
            raise ValueError(f"같은 이름의 단계가 이미 있습니다: {new}")
        for ev in self.s.events:
            if ev.get("step") == old:
                ev["step"] = new
        for box in (self.plan.get("conds") or {}, self.plan.get("errors") or {}):
            if old in box:
                box[new] = box.pop(old)
        lp = self.plan.get("loop") or {}
        for k in ("from", "to"):
            if lp.get(k) == old:
                lp[k] = new
        return f"단계 이름을 '{new}'(으)로 바꿨습니다."

    def move_step(self, name: str, delta: int) -> str:
        """단계를 위(-1)나 아래(+1)로 옮긴다. 기록에서 그 단계의 조작 묶음을 통째로 옮긴다."""
        names = [st["name"] for st in self.steps]
        if name not in names:
            return "그런 단계가 없습니다."
        i = names.index(name)
        j = i + (1 if delta > 0 else -1)
        if not 0 <= j < len(names):
            return "더 옮길 곳이 없습니다."
        names[i], names[j] = names[j], names[i]
        self._reorder(names)
        return f"단계 '{name}'을(를) {'아래' if delta > 0 else '위'}로 옮겼습니다."

    @property
    def is_desktop(self) -> bool:
        return getattr(self.s, "kind", "web") == "desktop"

    def _loc(self) -> str:
        return self.s.location() if hasattr(self.s, "location") else self.s.page.url

    # 화면 요소
    def elements(self) -> list[dict[str, Any]]:
        self.last_list = self.s.elements()
        return self.last_list

    # 계획
    def _plan(self, actions: list[dict[str, Any]], name: str, planned: list[dict[str, Any]], say: str = "") -> dict[str, Any]:
        by_idx = {e["idx"]: e for e in planned}
        return {"name": name, "say": say, "actions": actions, "planned": planned,
                "target": getattr(self.s, "active", None),  # 이 계획을 세운 대상. 실행은 반드시 여기서 한다
                "desc": [plan_text(a, by_idx) for a in actions], "needs": needs_of(actions, by_idx)}

    def plan_direct(self, actions: list[dict[str, Any]], name: str) -> dict[str, Any]:
        return self._plan(actions, name, self.last_list or self.elements())

    def _use(self, target: str | None) -> None:
        """계획을 세웠거나 실행한 대상으로 돌아간다 (그 사이 사람이 다른 대상을 골랐어도 엉뚱한 곳을 누르지 않게)."""
        if target and hasattr(self.s, "use") and getattr(self.s, "active", None) != target:
            self.s.use(target)
            self.last_list = []

    def question(self, instruction: str) -> tuple[str, str, list[dict[str, Any]]]:
        planned = self.elements()
        prompt = build_prompt(instruction, self._loc(), self.s.title(), planned, [st["name"] for st in self.steps])
        others = [t["name"] for t in (self.targets or []) if t["name"] != getattr(self.s, "active", None)]
        if others:  # LLM은 지금 대상의 화면만 본다. 다른 대상의 일이면 사람에게 대상을 바꾸라고 말하게 한다
            prompt = (f"지금 대상: {self.s.active}. 다른 대상: {', '.join(others)} (이 화면에는 없다).\n"
                      "지시가 다른 대상에서 할 일이면 actions를 비우고 say에 '위쪽에서 대상 OOO을 고른 뒤 다시 지시해 주세요'라고 쓴다.\n\n"
                      + prompt)
        return SYSTEM_DESKTOP if self.is_desktop else SYSTEM, prompt, planned

    def plan_from_answer(self, instruction: str, answer: str, planned: list[dict[str, Any]]) -> dict[str, Any]:
        ans = parse_answer(answer)
        return self._plan(ans["actions"], instruction, planned, ans["say"])

    def plan_llm(self, instruction: str) -> dict[str, Any]:
        if self.brain is None:
            raise NoLLM("LLM이 연결되지 않았습니다")
        system, prompt, planned = self.question(instruction)
        return self.plan_from_answer(instruction, self.brain.ask(system, prompt), planned)

    # 실행
    def _resolve(self, a: dict[str, Any], values: dict[str, str]) -> str:
        if "_i" in a:
            return values.get(str(a["_i"]), "")
        v = str(a.get("value") or "")
        m = _VAR.fullmatch(v.strip())
        if m:  # 앞에서 읽어 둔 값을 넣는다
            name = m.group(1).strip()
            if name not in self.values:
                raise LookupError(f"'{name}'(이)라는 읽은 값이 없습니다. 먼저 그 값을 읽는 단계를 넣어 주세요 (지금 있는 것: {', '.join(self.values) or '없음'})")
            a["_var"] = name
            return str(self.values[name])
        return v

    def run(self, plan: dict[str, Any], values: dict[str, str] | None = None) -> dict[str, Any]:
        """계획을 실행한다. 성공하면 pending이 생기고 confirm()을 기다린다. 실패하면 바로 되돌린다."""
        values = {str(k): v for k, v in (values or {}).items()}
        need_idx = {n["i"] for n in plan["needs"]}
        acts = [dict(a, _i=i) if i in need_idx else a for i, a in enumerate(plan["actions"])]
        secret_idx = {n["i"] for n in plan["needs"] if n.get("secret")}
        acts = [dict(a, _secret=True) if i in secret_idx else a for i, a in enumerate(acts)]
        self._use(plan.get("target"))
        if hasattr(self.s, "pump"):
            self.s.pump(0)  # 그동안 쌓인 사람의 조작 기록이 이 단계에 섞이지 않게 먼저 받아 둔다
        before_url, start = self._loc(), len(self.s.events)
        self.read_now: list[tuple[str, Any]] = []
        try:
            expects = self._execute(acts, plan["planned"], values)
        except Exception as exc:
            self._rollback(start, before_url)
            return {"ok": False, "error": f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}"}
        self.last_list = []
        self.mark = start
        self.pending = {"name": plan["name"], "expects": expects, "before_url": before_url, "start": start,
                        "target": getattr(self.s, "active", None)}
        return {"ok": True, "url": self._loc(), "title": self.s.title(), "reads": list(self.read_now)}

    def _execute(self, actions: list[dict[str, Any]], planned: list[dict[str, Any]], values: dict[str, str]) -> list[dict[str, Any]]:
        expects: list[dict[str, Any]] = []
        wanted = {e["idx"]: _identity(e) for e in planned}
        for a in actions:
            do = a["do"]
            mark = len(self.s.events)
            if self.is_desktop:
                if do == "expect":
                    expects.append(a)
                    self._wait_text(a["text"])
                elif do == "goto":
                    raise ValueError("데스크톱 프로그램에서는 주소 이동을 쓸 수 없습니다")
                else:
                    ident = wanted.get(a["el"])
                    if ident is None:
                        raise LookupError(f"{a['el']}번 요소가 목록에 없습니다")
                    match = [e for e in self.s.elements() if _identity(e) == ident]
                    if not match:
                        raise LookupError(f"{a['el']}번 요소가 화면에서 사라졌습니다 (앞 조작으로 화면이 바뀌었을 수 있음)")
                    if do == "read":
                        got = self.s.read(match[0])
                    self.s.act(match[0], do, self._resolve(a, values) if do in ("fill", "select") else None,
                               a.get("key") or "Enter")
                    if do == "read":
                        self._after_read(mark, a, got)
                self.s.settle()
                self._hide_secret(mark, a)
                self._mark_var(mark, a)
                continue
            if do == "goto":
                self.s.page.goto(a["url"])
            elif do == "expect":
                expects.append(a)
                self.s.page.get_by_text(a["text"]).first.wait_for(state="visible", timeout=5000)
            else:
                ident = wanted.get(a["el"])
                if ident is None:
                    raise LookupError(f"{a['el']}번 요소가 목록에 없습니다")
                match = [e for e in self.s.elements() if _identity(e) == ident]
                if not match:
                    raise LookupError(f"{a['el']}번 요소가 화면에서 사라졌습니다 (앞 조작으로 화면이 바뀌었을 수 있음)")
                handle = self.s.page.locator(f'[data-a360kit-idx="{match[0]["idx"]}"]').element_handle(timeout=3000)
                if do == "click":
                    handle.click()
                elif do == "fill":
                    handle.fill(self._resolve(a, values))
                elif do == "select":
                    handle.select_option(label=self._resolve(a, values))
                elif do == "press":
                    handle.press(a.get("key") or "Enter")
                elif do == "read":
                    table = a.get("what") == "table"
                    got = handle.evaluate(_TABLE_JS) if table else handle.inner_text()
                    # 녹화기의 'Alt+클릭 = 값 읽기'와 같은 방법으로 기록한다 (화면에는 클릭이 전달되지 않는다)
                    handle.click(modifiers=["Alt", "Shift"] if table else ["Alt"])
                    self.s.settle()
                    self._after_read(mark, a, got)
            self.s.settle()
            self._hide_secret(mark, a)
            self._mark_var(mark, a)
        return expects

    def _after_read(self, mark: int, a: dict[str, Any], got: Any) -> None:
        """읽은 값을 이 PC에만 담아 두고, 기록에는 '무엇을 어떤 이름으로 읽었는지'만 남긴다."""
        name = (a.get("name") or "").strip() or f"값{len(self.values) + 1}"
        evs = [ev for ev in self.s.events[mark:] if ev.get("kind") == "read"]
        if not evs:
            raise LookupError("값 읽기를 기록하지 못했습니다")
        evs[-1]["var"] = name
        if a.get("what") == "table":
            evs[-1]["what"] = "table"
        self.values[name] = got
        self.read_now = getattr(self, "read_now", []) + [(name, got)]

    def _hide_secret(self, mark: int, a: dict[str, Any]) -> None:
        """'비밀 값'으로 넣은 것은 비밀번호 칸이 아니어도 값을 기록에서 지우고 비밀로 표시한다."""
        if not a.get("_secret"):
            return
        for ev in self.s.events[mark:]:
            if ev.get("kind") == "input":
                ev["value"], ev["secret"] = None, True

    def _mark_var(self, mark: int, a: dict[str, Any]) -> None:
        """읽어 둔 값을 넣은 조작: 값은 기록하지 않고 '어느 읽은 값을 넣었는지'만 남긴다."""
        if not a.get("_var"):
            return
        for ev in self.s.events[mark:]:
            if ev.get("kind") in ("input", "select"):
                ev["value"], ev["src"] = None, {"type": "var", "name": a["_var"]}

    def _wait_text(self, text: str, timeout: float = 5.0) -> None:
        import time as _time

        end = _time.monotonic() + timeout
        while not self.s.has_text(text):
            if _time.monotonic() > end:
                raise LookupError(f"화면에 '{text}' 글자가 보이지 않습니다")
            self.s.pump(300)

    def manual_begin(self) -> None:
        """사람이 브라우저에서 직접 조작한 것을 한 단계로 넣기 시작."""
        self.s.settle()
        self.mark = len(self.s.events)
        self.pending = {"name": "직접 조작", "expects": [], "before_url": self._loc(), "start": self.mark, "manual": True,
                        "target": getattr(self.s, "active", None)}

    def _reorder(self, names: list[str]) -> None:
        """단계 순서를 names대로 맞춘다. 기록에서 단계의 조작 묶음을 통째로 옮긴다 (같은 단계 안의 순서는 그대로)."""
        order = {n: k for k, n in enumerate(names)}
        evs = self.s.events
        stepped = [ev for ev in evs if ev.get("step") in order and not ev.get("discard")]
        rest = [ev for ev in evs if not (ev.get("step") in order and not ev.get("discard"))]
        stepped.sort(key=lambda ev: order[ev["step"]])
        evs[:] = rest + stepped
        self.mark = len(evs)

    def confirm(self, ok: bool, name: str | None = None, after: str | None = None) -> str:
        p = self.pending
        if p is None:
            return "확인할 단계가 없습니다."
        self.pending = None
        if not p.get("manual"):
            self._use(p.get("target"))
        self.s.settle()
        start = p["start"]
        name = (name or p["name"]).strip() or p["name"]
        if ok:
            for ev in p["expects"]:
                self.s.events.append({"kind": "expect", "text": ev.get("text"), "target": p.get("target")})
            before = [st["name"] for st in self.steps]
            # 넣을 자리: after가 단계 이름이면 그 단계 바로 뒤, "" 이면 맨 앞, None이면 맨 끝
            middle = after is not None and (after == "" or after in before)
            # 이어 붙일 수 있는 단계: 맨 끝에 넣을 때는 바로 앞 단계, 중간에 넣을 때는 그 자리의 앞 단계
            joinable = (after if after else None) if middle else (before[-1] if before else None)
            taken = set(before) - {joinable}
            base, k = name, 2
            while name in taken:  # 단계 이름은 서로 달라야 한다 (지우기, 옮기기, 반복 구간이 이름으로 가리킨다)
                name, k = f"{base} ({k})", k + 1
            for ev in self.s.events[start:]:
                ev.setdefault("step", name)
            self.mark = len(self.s.events)
            if middle:
                names = [n for n in before if n != name] if name not in before else list(before)
                if name not in before:
                    names.insert(before.index(after) + 1 if after else 0, name)
                self._reorder(names)
            now = [st["name"] for st in self.steps]
            return f"단계 {now.index(name) + 1 if name in now else len(now)} '{name}'을(를) 넣었습니다."
        self._rollback(start, p["before_url"])
        if self.is_desktop:
            return "이 단계는 넣지 않았습니다. 프로그램 화면은 자동으로 되돌리지 못하니, 필요하면 직접 되돌려 주세요."
        return "이 단계는 넣지 않았습니다. 화면을 되돌렸습니다 (입력칸에 넣은 글자는 남아 있을 수 있음)."

    def _discard_since(self, start: int) -> None:
        for ev in self.s.events[start:]:
            ev["discard"] = True

    def _rollback(self, start: int, before_url: str) -> None:
        self._discard_since(start)
        if self.is_desktop:  # 프로그램 화면은 되돌리는 방법이 없다 (뒤로 가기가 없음). 기록만 버린다
            self.s.settle()
            self._discard_since(start)
            self.mark = len(self.s.events)
            self.last_list = []
            return
        if self.s.page.url.split("#")[0] != before_url.split("#")[0]:
            try:
                self.s.page.go_back()
            except Exception:
                pass
            self.s.settle()
            if self.s.page.url.split("#")[0] != before_url.split("#")[0]:
                self.s.page.goto(before_url)
                self.s.settle()
        self._discard_since(start)
        self.mark = len(self.s.events)
        self.last_list = []

    def undo(self) -> str:
        if not self.steps:
            return "뺄 단계가 없습니다."
        return self.drop_step(self.steps[-1]["name"])

    # 결과
    def kept_events(self) -> list[dict[str, Any]]:
        firsts: dict[Any, dict[str, Any]] = {}  # 대상마다 처음 위치 (단계에 들지 않아도 남긴다)
        for ev in self.s.events:
            if ev.get("kind") == "nav" and ev.get("target") not in firsts:
                firsts[ev.get("target")] = ev
        return list(firsts.values()) + [ev for ev in self.s.events if not ev.get("discard") and ev.get("step")]

    def builder(self) -> recording.Builder:
        return recording.build(self.kept_events(), self.system, self.targets, self.edits)

    def step_views(self) -> list[dict[str, Any]]:
        b = self.builder()
        views = [{"name": st["name"], "actions": []} for st in self.steps]
        index = {st["name"]: v for st, v in zip(self.steps, views)}
        for a in b.actions:
            v = index.get(a.get("step") or "")
            if v is not None:
                v["actions"].append(action_text(a, b.selectors, len(self.targets or []) > 1))
        return views

    def save(self) -> dict[str, Any]:
        events = self.kept_events()
        b = recording.build(events, self.system, self.targets, self.edits)
        return codegen.write_task(b, self.out_dir, mode=self.mode, task_name=self.task_name, template=self.template,
                                  events=events, targets=self.targets, plan=self.plan, edits=self.edits)


def action_text(a: dict[str, Any], selectors: dict[str, Any], multi: bool = False) -> str:
    """조작 하나를 사람이 읽는 글로. multi: 대상이 여러 개면 앞에 [대상 이름]을 붙인다."""
    if multi and a.get("target"):
        return f"[{a['target']}] " + action_text(a, selectors)
    fp = (selectors.get(a.get("key") or "") or {}).get("fingerprint") or {}
    text = "" if fp.get("tag") in ("select", "textarea") else fp.get("text")  # 선택 상자의 글자는 옵션 전체라 이름으로 안 씀
    name = fp.get("label") or text or fp.get("placeholder") or fp.get("name") or (a.get("key") or "").rsplit(".", 1)[-1]
    do = a["do"]
    src = a.get("src") or {}
    from_ = {"var": f"읽은 값 '{src.get('name')}'", "row": f"엑셀 열 '{src.get('name')}'",
             "fixed": f"고정값 '{src.get('value') if src.get('value') is not None else a.get('value') or ''}'"}.get(src.get("type"))
    pop = " (새 창)" if a.get("popup") else ""
    if do == "fill":
        val = from_ or {"password": "(비밀번호)", "user": "(로그인 ID)"}.get(a.get("secret") or "", f"'{a.get('value') or ''}'")
        return f"입력{pop}: {name} <- {val}"
    if do == "select":
        return f"선택{pop}: {name} <- " + (from_ or f"'{a.get('label') or a.get('value') or ''}'")
    if do == "read":
        return f"값 읽기{pop}: {name} -> '{a.get('var')}'" + (" (표 전체)" if a.get("what") == "table" else "")
    if do == "upload":
        return f"파일 넣기{pop}: {name} <- " + (from_ or f"'{a.get('value') or ''}'")
    if do == "goto":
        return f"주소 이동: {a.get('url')}"
    if do == "expect":
        return f"화면 확인: '{a.get('text') or a.get('url') or ''}'"
    extra = " -> 다음 화면" if a.get("url_after") else ""
    extra += " -> 새 창 열림" if a.get("opens_popup") else ""
    extra += f" -> 파일 내려받기 ({a['download']})" if a.get("download") is not None else ""
    return f"{_VERB.get(do, do)}{pop}: {name}{extra}"


def test_run(out_dir: Path, secrets: dict[str, dict[str, str]] | None = None, timeout: int = 600,
             on_event: Any = None, inputs: dict[str, Any] | None = None, stop_before_critical: bool = False,
             video: bool = True) -> dict[str, Any]:
    """저장한 과제를 새 브라우저로 처음부터 실행한다. TEST용 비밀 값은 임시 파일에만 두고 바로 지운다.

    on_event(로그 한 줄 dict): 실행 중 단계 시작/끝/실패를 바로 알려 준다 (앱 화면에 단계별로 보이기).
    """
    import time as _time

    out_dir = Path(out_dir)
    sample = json.loads((out_dir / "input.sample.json").read_text(encoding="utf-8"))
    if secrets:
        sample["secrets"] = secrets
    if inputs:
        sample["inputs"] = {**(sample.get("inputs") or {}), **inputs}
    env = dict(os.environ)
    if stop_before_critical:  # 제출, 결재 같은 버튼은 누르기 직전에 멈춘다 (실제로 제출되지 않게)
        env["A360KIT_STOP_BEFORE_CRITICAL"] = "1"
    else:
        env.pop("A360KIT_STOP_BEFORE_CRITICAL", None)
    # 영상: 이번 TEST가 끝까지 성공했을 때만 과제 폴더에 남긴다. 지난 영상은 지금 코드와 다를 수 있어 시작할 때 지운다
    from .docgen import VIDEO_NAME

    for old in out_dir.glob(Path(VIDEO_NAME).stem + "*" + Path(VIDEO_NAME).suffix):
        old.unlink(missing_ok=True)
    vdir = out_dir / ".studio" / "video"
    shutil.rmtree(vdir, ignore_errors=True)
    if video:
        env["A360KIT_RECORD_VIDEO_DIR"] = str(vdir)
    else:
        env.pop("A360KIT_RECORD_VIDEO_DIR", None)
    out = out_dir / ".studio" / "test_output.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    art = out_dir / ".studio" / "artifacts"
    if art.exists():
        shutil.rmtree(art, ignore_errors=True)  # 지난 TEST의 실패 화면이 섞이지 않게
    sample["artifacts_dir"] = str(art)
    fd, tmp = tempfile.mkstemp(suffix=".json")
    log = art / "run.log.jsonl"
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(sample, f, ensure_ascii=False)
        proc = subprocess.Popen([sys.executable, "-m", "a360kit.runner", "--script", str(out_dir / "main.py"),
                                 "--input", tmp, "--output", str(out)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=env)
        pos, start = 0, _time.monotonic()
        while True:
            done = proc.poll() is not None
            if on_event is not None and log.exists():
                with open(log, encoding="utf-8") as fh:
                    fh.seek(pos)
                    chunk = fh.read()
                    pos = fh.tell()
                for line in chunk.splitlines():
                    try:
                        on_event(json.loads(line))
                    except ValueError:
                        pass
            if done:
                break
            if _time.monotonic() - start > timeout:
                proc.kill()
                break
            _time.sleep(0.3)
    finally:
        os.remove(tmp)
    res = (json.loads(out.read_text(encoding="utf-8")) if out.exists() else
           {"status": "error", "error": {"message": "실행 결과 파일이 만들어지지 않았습니다 (시간 초과 또는 실행 실패)"}, "steps": []})
    saved: list[str] = []
    try:
        if res.get("status") == "success":  # 제출 직전에 멈춘 것, 실패한 것은 남기지 않는다
            clips = sorted(p for p in vdir.glob("*.avi") if p.stat().st_size > 0)
            for i, clip in enumerate(clips, 1):
                dest = out_dir / (VIDEO_NAME if i == 1 else f"{Path(VIDEO_NAME).stem}_{i}{Path(VIDEO_NAME).suffix}")
                shutil.move(str(clip), str(dest))
                saved.append(dest.name)
    except OSError:
        pass
    shutil.rmtree(vdir, ignore_errors=True)
    res["videos"] = saved
    return res


# ---- 명령 창용 ------------------------------------------------------------------
class Guide:
    def __init__(self, session: Any, brain: Brain, console: Any, out_dir: Path, *, system: str | None = None,
                 task_name: str | None = None, template: Path | None = None):
        self.w = Workshop(session, brain, out_dir, system=system, task_name=task_name, template=template)
        self.s, self.brain, self.c, self.out_dir = session, brain, console, Path(out_dir)

    @property
    def steps(self) -> list[dict[str, Any]]:
        return self.w.steps

    def show_list(self, all_: bool = False) -> None:
        els = self.w.elements()
        self.c.say(f"지금 화면: {self.s.title()} ({self.s.page.url})")
        for e in els if all_ else els[:80]:
            self.c.say("  " + describe(e))
        if not all_ and len(els) > 80:
            self.c.say(f"  ... {len(els) - 80}개 더 있음 ('목록 전체')")

    def _yes(self, prompt: str) -> bool:
        return self.c.ask(prompt).strip().lower() not in ("n", "no", "아니", "아니오", "x")

    def handle(self, line: str) -> bool:
        cmd = line.strip()
        if not cmd:
            return True
        word = cmd.split()[0]
        if word in ("끝", "종료", "quit", "exit"):
            self.save()
            return False
        if word in ("도움", "help", "?"):
            self.c.say(HELP)
        elif word in ("목록", "ls"):
            self.show_list(all_="전체" in cmd)
        elif word in ("저장", "save"):
            self.save()
        elif word.lower() in ("test", "시험"):
            self.save()
            self.test_run()
        elif word in ("취소", "undo"):
            self.c.say(self.w.undo())
        elif word == "직접":
            self.c.say("브라우저에서 직접 조작하세요. 다 했으면 여기서 Enter를 누르세요.")
            self.w.manual_begin()
            self.c.ask("")
            self._confirm(self.c.ask("이 단계의 이름: ").strip() or "직접 조작")
        else:
            self._instruct(cmd)
        return True

    def _instruct(self, cmd: str) -> None:
        direct = parse_direct(cmd)
        if direct is not None:
            if not direct:
                self.c.say("명령 형식이 맞지 않습니다. '도움'을 입력해 보세요.")
                return
            plan = self.w.plan_direct(direct, cmd)
        else:
            try:
                plan = self.w.plan_llm(cmd)
            except (NoLLM, LLMFailed) as exc:
                self.c.say(f"{exc}\n직접 명령(클릭 3 등)은 LLM 없이도 됩니다. 연결 점검: python -m a360studio llm-check")
                return
            except (ValueError, json.JSONDecodeError) as exc:
                self.c.say(f"LLM 답을 이해하지 못했습니다: {exc}. 다시 말해 보거나 직접 명령을 쓰세요.")
                return
            if plan["say"]:
                self.c.say(f"LLM: {plan['say']}")
            if not plan["actions"]:
                return
        self.c.say("할 일:\n" + "\n".join(f"  {i}. {d}" for i, d in enumerate(plan["desc"], 1)))
        if direct is None and not self._yes("실행할까요? [Enter=예 / n=아니오] "):
            return
        values = {str(n["i"]): self.c.ask(n["label"] + ": ", secret=n["secret"]) for n in plan["needs"]}
        res = self.w.run(plan, values)
        if not res["ok"]:
            self.c.say(f"실행 중 문제: {res['error']}\n화면을 되돌렸습니다.")
            return
        self._confirm(None)

    def _confirm(self, name: str | None) -> None:
        self.c.say(f"지금 화면: {self.s.title()} ({self.s.page.url})")
        ok = self._yes("이 단계가 맞나요? [Enter=맞음, 단계에 넣기 / n=아니오, 버리고 되돌리기] ")
        self.c.say(self.w.confirm(ok, name))

    def save(self) -> dict[str, Any]:
        res = self.w.save()
        self.c.say(f"과제 폴더를 만들었습니다: {res['dir']} (단계 {len(self.steps)}개, 조작 {res['actions']}개, 셀렉터 {res['selectors']}개)")
        for t in res["todos"]:
            self.c.say(f"  확인 필요: {t}")
        return res

    def test_run(self) -> dict[str, Any]:
        sample = json.loads((self.out_dir / "input.sample.json").read_text(encoding="utf-8"))
        secrets = {}
        for sysname, cred in (sample.get("secrets") or {}).items():
            secrets[sysname] = {f: self.c.ask(f"TEST용 {sysname} {f} (저장하지 않음): ", secret=(f == "password")) for f in cred}
        self.c.say("새 브라우저로 처음부터 실행합니다...")
        res = test_run(self.out_dir, secrets or None)
        for st in res.get("steps", []):
            self.c.say(f"  {'성공' if st['status'] == 'success' else '실패'}: {st['name']}" + (f" - {st.get('error')}" if st.get("error") else ""))
        self.c.say("TEST 결과: " + ("성공" if res.get("status") == "success" else "실패. 위에서 실패한 단계를 확인하세요"))
        return res

    def loop(self) -> None:
        self.c.say("말로 지시하면 한 단계씩 실행합니다. 명령 목록은 '도움'. 끝내려면 '끝'.")
        self.c.say(f"LLM 연결: {getattr(self.brain, 'label', type(self.brain).__name__)}")
        while True:
            if self.s.closed:
                self.c.say("브라우저가 닫혔습니다. 지금까지 쌓은 단계로 저장합니다.")
                self.save()
                return
            if not self.handle(self.c.ask("\n지시> ")):
                return
