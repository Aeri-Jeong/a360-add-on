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
규칙:
- 비밀번호, 주민번호 같은 비밀 값은 절대 지어내지 말고 value에 "{{secret}}"라고 쓴다.
- 사람이 정해 줘야 하는 값(날짜, 거래처 등)이 지시에 없으면 value에 "{{ask:무엇을 물을지}}"라고 쓴다.
- 지시가 모호하거나 화면에 맞는 요소가 없으면 actions를 비우고 say에 무엇이 필요한지 쓴다.
- 화면이 바뀔 조작이면 마지막에 expect로 바뀐 화면에서 보일 글자를 하나 넣으면 좋다(확실할 때만).
반드시 JSON 하나로만 답한다: {"say": "한 줄 설명", "actions": [ ... ]}"""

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
  시험            저장한 뒤 새 브라우저로 처음부터 실행해 보기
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
    """시험용: 정해 둔 입력을 차례로 돌려준다."""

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
    name = el.get("label") or el.get("text") or el.get("placeholder") or el.get("name") or el.get("id") or ""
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
        if a.get("do") not in ("click", "fill", "select", "press", "goto", "expect"):
            raise ValueError(f"알 수 없는 조작: {a.get('do')}")
        if a["do"] in ("click", "fill", "select", "press") and not isinstance(a.get("el"), int):
            raise ValueError(f"{a['do']}에 요소 번호(el)가 없습니다")
    return {"say": str(data.get("say") or ""), "actions": acts}


_DIRECT = {"클릭": "click", "입력": "fill", "비번": "fill", "선택": "select", "엔터": "press", "이동": "goto", "확인": "expect"}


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
    return [a]


def plan_text(a: dict[str, Any], by_idx: dict[int, dict[str, Any]]) -> str:
    el = by_idx.get(a.get("el", -1))
    target = describe(el) if el else f"[{a.get('el')}] (화면에 없는 번호)"
    return {"click": f"클릭: {target}", "fill": f"입력: {target} <- '{a.get('value', '')}'",
            "select": f"선택: {target} <- '{a.get('value', '')}'", "press": f"키 {a.get('key', 'Enter')}: {target}",
            "goto": f"주소 이동: {a.get('url')}", "expect": f"확인: 화면에 '{a.get('text')}' 글자"}[a["do"]]


# ---- 진행 ---------------------------------------------------------------------
class Guide:
    def __init__(self, session: Any, brain: Brain, console: Any, out_dir: Path, *, system: str | None = None,
                 task_name: str | None = None, template: Path | None = None):
        self.s, self.brain, self.c = session, brain, console
        self.out_dir, self.system, self.task_name, self.template = Path(out_dir), system, task_name, template
        self.mark = len(session.events)
        self.steps: list[dict[str, Any]] = []  # {"name", "start", "end"}
        self.last_list: list[dict[str, Any]] = []

    # 요소 목록
    def _elements(self) -> list[dict[str, Any]]:
        self.last_list = self.s.elements()
        return self.last_list

    def show_list(self, all_: bool = False) -> None:
        els = self._elements()
        self.c.say(f"지금 화면: {self.s.title()} ({self.s.page.url})")
        for e in els if all_ else els[:80]:
            self.c.say("  " + describe(e))
        if not all_ and len(els) > 80:
            self.c.say(f"  ... {len(els) - 80}개 더 있음 ('목록 전체')")

    def _value(self, v: Any) -> str:
        v = "" if v is None else str(v)
        if v == "{{secret}}":
            return self.c.ask("비밀 값을 입력하세요 (화면에 안 보이고 저장하지 않음): ", secret=True)
        m = re.fullmatch(r"\{\{ask:(.*)\}\}", v)
        if m:
            return self.c.ask(f"{m.group(1).strip()}: ")
        return v

    def execute(self, actions: list[dict[str, Any]], planned: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """조작을 차례로 실행한다. 앞 조작으로 화면이 바뀔 수 있으므로 매번 요소를 다시 모아 같은 요소를 찾는다."""
        expects: list[dict[str, Any]] = []
        wanted = {e["idx"]: _identity(e) for e in planned}
        for a in actions:
            do = a["do"]
            if do == "goto":
                self.s.page.goto(a["url"])
            elif do == "expect":
                expects.append(a)
                self.s.page.get_by_text(a["text"]).first.wait_for(state="visible", timeout=5000)
            else:
                ident = wanted.get(a["el"])
                if ident is None:
                    raise LookupError(f"{a['el']}번 요소가 목록에 없습니다")
                now = self.s.elements()
                match = [e for e in now if _identity(e) == ident]
                if not match:
                    raise LookupError(f"{a['el']}번 요소가 화면에서 사라졌습니다 (앞 조작으로 화면이 바뀌었을 수 있음)")
                handle = self.s.page.locator(f'[data-a360kit-idx="{match[0]["idx"]}"]').element_handle(timeout=3000)
                if do == "click":
                    handle.click()
                elif do == "fill":
                    handle.fill(self._value(a.get("value")))
                elif do == "select":
                    handle.select_option(label=self._value(a.get("value")))
                elif do == "press":
                    handle.press(a.get("key") or "Enter")
            self.s.settle()
        return expects

    def _discard_since(self, start: int) -> None:
        for ev in self.s.events[start:]:
            ev["discard"] = True

    def _yes(self, prompt: str) -> bool:
        return self.c.ask(prompt).strip().lower() not in ("n", "no", "아니", "아니오", "x")

    def handle(self, line: str) -> bool:
        """한 줄 처리. False면 끝."""
        cmd = line.strip()
        if not cmd:
            return True
        word = cmd.split()[0]
        if word in ("끝", "종료", "quit", "exit"):
            self.save()
            return False
        if word in ("도움", "help", "?"):
            self.c.say(HELP)
            return True
        if word in ("목록", "ls"):
            self.show_list(all_="전체" in cmd)
            return True
        if word in ("저장", "save"):
            self.save()
            return True
        if word in ("시험", "test"):
            self.save()
            self.test_run()
            return True
        if word in ("취소", "undo"):
            self.undo()
            return True
        if word == "직접":
            self.c.say("브라우저에서 직접 조작하세요. 다 했으면 여기서 Enter를 누르세요.")
            self.c.ask("")
            self.s.settle()
            self._confirm(self.c.ask("이 단계의 이름: ").strip() or "직접 조작", [], self.s.page.url)
            return True

        before_url = self.s.page.url
        planned = self.last_list or self._elements()
        direct = parse_direct(cmd)
        if direct is not None:
            if not direct:
                self.c.say("명령 형식이 맞지 않습니다. '도움'을 입력해 보세요.")
                return True
            actions, name = direct, cmd
        else:
            planned = self._elements()
            prompt = build_prompt(cmd, self.s.page.url, self.s.title(), planned, [st["name"] for st in self.steps])
            try:
                ans = parse_answer(self.brain.ask(SYSTEM, prompt))
            except (NoLLM, LLMFailed) as exc:
                self.c.say(f"{exc}\n직접 명령(클릭 3 등)은 LLM 없이도 됩니다. 연결 점검: python -m a360studio llm-check")
                return True
            except (ValueError, json.JSONDecodeError) as exc:
                self.c.say(f"LLM 답을 이해하지 못했습니다: {exc}. 다시 말해 보거나 직접 명령을 쓰세요.")
                return True
            if ans["say"]:
                self.c.say(f"LLM: {ans['say']}")
            actions, name = ans["actions"], cmd
            if not actions:
                return True
        by_idx = {e["idx"]: e for e in planned}
        self.c.say("할 일:\n" + "\n".join(f"  {i}. {plan_text(a, by_idx)}" for i, a in enumerate(actions, 1)))
        if direct is None and not self._yes("실행할까요? [Enter=예 / n=아니오] "):
            return True
        start = len(self.s.events)
        try:
            expects = self.execute(actions, planned)
        except Exception as exc:
            self.c.say(f"실행 중 문제: {type(exc).__name__}: {str(exc).splitlines()[0][:200]}")
            self._rollback(start, before_url)
            return True
        self.last_list = []
        self.mark = start
        self._confirm(name, expects, before_url)
        return True

    def _confirm(self, name: str, expects: list[dict[str, Any]], before_url: str) -> None:
        self.c.say(f"지금 화면: {self.s.title()} ({self.s.page.url})")
        start = self.mark
        if self._yes("이 단계가 맞나요? [Enter=맞음, 단계에 넣기 / n=아니오, 버리고 되돌리기] "):
            for ev in expects:
                self.s.events.append({"kind": "expect", "text": ev.get("text")})
            for ev in self.s.events[start:]:
                ev.setdefault("step", name)
            self.steps.append({"name": name, "start": start, "end": len(self.s.events)})
            self.c.say(f"단계 {len(self.steps)} '{name}'을(를) 넣었습니다.")
        else:
            self._rollback(start, before_url)
        self.mark = len(self.s.events)

    def _rollback(self, start: int, before_url: str) -> None:
        self._discard_since(start)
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
        self.c.say("이 단계는 넣지 않았습니다. 화면을 되돌렸습니다 (입력칸에 넣은 글자는 남아 있을 수 있음).")

    def undo(self) -> None:
        if not self.steps:
            self.c.say("뺄 단계가 없습니다.")
            return
        st = self.steps.pop()
        for ev in self.s.events[st["start"]:st["end"]]:
            ev["discard"] = True
        self.c.say(f"단계 '{st['name']}'을(를) 뺐습니다. 브라우저 화면은 그대로이니 필요하면 직접 되돌려 주세요.")

    # 저장과 시험
    def kept_events(self) -> list[dict[str, Any]]:
        return [ev for ev in self.s.events if not ev.get("discard") and (ev.get("step") or ev.get("kind") == "nav")]

    def save(self) -> dict[str, Any]:
        events = self.kept_events()
        first_nav = next((ev for ev in self.s.events if ev.get("kind") == "nav"), None)
        if first_nav and first_nav not in events:
            events.insert(0, first_nav)
        # 단계 밖의 화면 이동(되돌리기 등)은 시작 주소 말고는 넣지 않는다
        events = [ev for ev in events if ev.get("kind") != "nav" or ev.get("step") or ev is first_nav]
        b = recording.build(events, self.system)
        res = codegen.write_task(b, self.out_dir, mode="guide", task_name=self.task_name, template=self.template,
                                 events=events)
        self.c.say(f"과제 폴더를 만들었습니다: {res['dir']} (단계 {len(self.steps)}개, 조작 {res['actions']}개, 셀렉터 {res['selectors']}개)")
        for t in res["todos"]:
            self.c.say(f"  확인 필요: {t}")
        return res

    def test_run(self) -> dict[str, Any] | None:
        sample = json.loads((self.out_dir / "input.sample.json").read_text(encoding="utf-8"))
        for sysname, cred in (sample.get("secrets") or {}).items():
            for field in cred:
                cred[field] = self.c.ask(f"시험용 {sysname} {field} (저장하지 않음): ", secret=(field == "password"))
        fd, tmp = tempfile.mkstemp(suffix=".json")
        out = self.out_dir / ".studio" / "test_output.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        sample["artifacts_dir"] = str(self.out_dir / ".studio" / "artifacts")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(sample, f, ensure_ascii=False)
            self.c.say("새 브라우저로 처음부터 실행합니다...")
            subprocess.run([sys.executable, "-m", "a360kit.runner", "--script", str(self.out_dir / "main.py"),
                            "--input", tmp, "--output", str(out)], timeout=600)
        finally:
            os.remove(tmp)  # 시험용 비밀 값이 든 파일은 바로 지운다
        res = json.loads(out.read_text(encoding="utf-8"))
        for st in res.get("steps", []):
            self.c.say(f"  {'성공' if st['status'] == 'success' else '실패'}: {st['name']}" + (f" - {st.get('error')}" if st.get("error") else ""))
        self.c.say("시험 결과: " + ("성공" if res.get("status") == "success" else "실패. 위에서 실패한 단계를 확인하세요"))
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
