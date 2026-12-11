"""스튜디오 엔진: 사용자 PC에서 브라우저를 움직이는 부분.

앱 화면(server.py + web/)은 이 엔진에 명령을 보내고(submit), 상태(snapshot)를 읽기만 한다.
나중에 화면을 사내 웹 서버로 옮기더라도 이 엔진은 사용자 PC에 남는다 (업무 화면을 사용자 PC의 브라우저로 열어야 하므로).
그때는 server.py가 하는 일을 '웹 서버 <-> 사용자 PC 엔진' 연결로 바꾸면 된다. 명령과 상태 형식은 그대로 쓴다.

Playwright 동기 API는 한 스레드에서만 써야 하므로, 모든 브라우저 작업은 엔진 스레드 하나에서 차례로 한다.
"""
from __future__ import annotations

import json
import queue
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from . import brains, codegen, recording
from .guide import Workshop, describe, parse_direct, test_run

PHASES = ("idle", "recording", "guiding", "busy", "planned", "paste", "executed", "manual", "done")


class NeedPaste(Exception):
    """붙여 넣기 방식: 질문을 화면에 보여 주고 사람이 LLM 답을 붙여 넣어야 한다."""


class UiPaste:
    label = "붙여 넣기 (화면)"

    def ask(self, system: str, prompt: str) -> str:
        raise NeedPaste(system + "\n\n" + prompt)


class _Say:
    """AutoBrain이 '다음 방식으로 넘어갑니다' 같은 말을 할 때 화면 알림으로 보낸다."""

    def __init__(self, engine: "Engine"):
        self.e = engine

    def say(self, text: str) -> None:
        self.e.note(text)

    def ask(self, prompt: str, secret: bool = False) -> str:
        return ""


class Engine:
    def __init__(self, *, headless: bool = False, channel: str | None = None, session_factory: Callable | None = None,
                 brain_factory: Callable[[], Any] | None = None):
        self.headless, self.channel = headless, channel
        self._session_factory = session_factory
        self._brain_factory = brain_factory
        self.q: queue.Queue = queue.Queue()
        self.lock = threading.Lock()
        self.session: Any = None
        self.work: Workshop | None = None
        self.brain: Any = None
        self.project: dict[str, Any] | None = None
        self.plan: dict[str, Any] | None = None
        self.paste: dict[str, Any] | None = None
        self.screenshot: bytes | None = None
        self._last_events = -1
        self._shot_t = 0.0
        self.state: dict[str, Any] = {"phase": "idle", "notes": [], "busy": "", "project": None, "steps": [],
                                      "live": [], "plan": None, "paste": None, "screen": None, "elements": [],
                                      "result": None, "test": None, "llm": None, "llm_check": None, "error": None,
                                      "version": 0}
        self.thread = threading.Thread(target=self._loop, name="a360studio-engine", daemon=True)
        self.thread.start()

    # ---- 바깥(화면)에서 부르는 것 --------------------------------------------------
    def submit(self, cmd: str, body: dict[str, Any] | None = None) -> None:
        if not hasattr(self, "cmd_" + cmd):
            raise KeyError(cmd)
        self.q.put((cmd, body or {}))

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return json.loads(json.dumps(self.state, ensure_ascii=False, default=str))

    def shot(self) -> bytes | None:
        return self.screenshot

    def wait_idle(self, timeout: float = 60) -> dict[str, Any]:
        """시험용: 명령이 다 처리될 때까지 기다린다."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            st = self.snapshot()
            if self.q.empty() and not st["busy"]:
                return st
            time.sleep(0.1)
        raise TimeoutError("엔진이 바쁩니다")

    def call(self, fn: Callable[["Engine"], Any], timeout: float = 120) -> Any:
        """엔진 스레드 안에서 fn(engine)을 실행하고 결과를 돌려준다 (시험, 확장용)."""
        box: dict[str, Any] = {}
        done = threading.Event()

        def job(_: dict[str, Any]) -> None:
            try:
                box["v"] = fn(self)
            except BaseException as exc:
                box["e"] = exc
            finally:
                done.set()

        self.q.put((job, {}))
        if not done.wait(timeout):
            raise TimeoutError("엔진이 답하지 않습니다")
        if "e" in box:
            raise box["e"]
        return box.get("v")

    def stop(self) -> None:
        self.q.put(("_quit", {}))
        self.thread.join(timeout=10)

    # ---- 상태 ---------------------------------------------------------------------
    def _set(self, **kw: Any) -> None:
        with self.lock:
            self.state.update(kw)
            self.state["version"] += 1

    def note(self, text: str, kind: str = "info") -> None:
        with self.lock:
            self.state["notes"] = (self.state["notes"] + [{"t": time.time(), "kind": kind, "text": text}])[-30:]
            self.state["version"] += 1

    def _refresh(self, shot: bool = False) -> None:
        s = self.session
        if s is None or s.closed:
            return
        screen = {"url": s.page.url, "title": s.title()}
        upd: dict[str, Any] = {"screen": screen}
        if self.work is not None:
            upd["steps"] = self.work.step_views()
        if self.project and self.project["mode"] == "record":
            b = recording.build(list(s.events), self.project.get("system"))
            from .guide import action_text
            upd["live"] = [action_text(a, b.selectors) for a in b.actions]
        self._last_events = len(s.events)
        if shot:
            try:
                self._shot_t = time.monotonic()
                self.screenshot = s.page.screenshot(type="png")
                upd["shot_at"] = time.time()
            except Exception:
                pass
        self._set(**upd)

    # ---- 엔진 스레드 ----------------------------------------------------------------
    def _loop(self) -> None:
        while True:
            try:
                cmd, body = self.q.get(timeout=0.1)
            except queue.Empty:
                self._idle()
                continue
            if cmd == "_quit":
                self._close()
                return
            if callable(cmd):
                cmd(body)
                continue
            self._set(busy=_BUSY.get(cmd, "처리 중"), error=None)
            try:
                getattr(self, "cmd_" + cmd)(body)
            except Exception as exc:  # 한 명령의 실패가 엔진을 멈추면 안 된다
                if sys.stderr is not None:  # 아이콘(pythonw)으로 켜면 출력 창이 없다
                    traceback.print_exc()
                self._set(error=f"{type(exc).__name__}: {str(exc).splitlines()[0][:300] if str(exc) else ''}")
                self.note(f"문제가 생겼습니다: {type(exc).__name__}: {str(exc)[:200]}", "error")
            finally:
                self._set(busy="")

    def _idle(self) -> None:
        s = self.session
        if s is None:
            return
        if s.closed:
            if self.state["phase"] not in ("done", "idle"):
                self.note("브라우저가 닫혔습니다. '코드 만들기'로 지금까지 한 것을 저장할 수 있습니다.", "warn")
                self._set(phase="done" if self.project and self.project["mode"] == "record" else self.state["phase"])
            return
        s.pump(150)
        if len(s.events) != self._last_events:
            self._refresh(shot=time.monotonic() - self._shot_t > 1.5)

    def _close(self) -> None:
        if self.session is not None:
            try:
                self.session.close()
            except Exception:
                pass
        self.session = None

    # ---- 명령 ---------------------------------------------------------------------
    def cmd_start(self, b: dict[str, Any]) -> None:
        """새 과제 시작. mode: record(시연 녹화) | guide(말로 지시하기)"""
        from .browser import Session

        name = (b.get("name") or "").strip() or "new_task"
        url = (b.get("url") or "").strip()
        if not url:
            raise ValueError("시작 주소를 넣어 주세요")
        out = Path(b.get("out") or Path.home() / "a360studio" / recording.slug(name, "task")).expanduser()
        mode = b.get("mode") if b.get("mode") in ("record", "guide") else "guide"
        self._close()
        factory = self._session_factory or (lambda u: Session(u, headless=self.headless, channel=self.channel))
        self.session = factory(url)
        self.project = {"name": name, "url": url, "system": (b.get("system") or "").strip() or None,
                        "out": str(out), "mode": mode}
        self.work = Workshop(self.session, None, out, system=self.project["system"], task_name=name)
        self.plan = self.paste = None
        self._set(project=self.project, phase="recording" if mode == "record" else "guiding", plan=None, paste=None,
                  result=None, test=None, steps=[], live=[], elements=[])
        if mode == "guide":
            self._ensure_brain()
        self.note("브라우저를 열었습니다. " + ("업무를 한 번 해 보이세요. 다 했으면 '녹화 끝내고 코드 만들기'를 누르세요."
                                          if mode == "record" else "무엇을 할지 말로 적어 보세요. 예: 로그인해줘"))
        self._refresh(shot=True)

    def _ensure_brain(self) -> None:
        if self.brain is None:
            folder = Path(self.project["out"]) / ".studio" if self.project else Path.home()
            self.brain = (self._brain_factory() if self._brain_factory
                          else brains.load(None, _Say(self), folder, paste=UiPaste()))
            if self.work is not None:
                self.work.brain = self.brain
            self._set(llm=getattr(self.brain, "label", type(self.brain).__name__))
        elif self.work is not None:
            self.work.brain = self.brain

    def cmd_elements(self, b: dict[str, Any]) -> None:
        els = self.work.elements() if self.work else []
        self._set(elements=[{"idx": e["idx"], "text": describe(e), "role": e.get("role"), "tag": e.get("tag")} for e in els])

    def cmd_instruct(self, b: dict[str, Any]) -> None:
        text = (b.get("text") or "").strip()
        if not text or self.work is None:
            return
        direct = parse_direct(text)
        if direct is not None:
            if not direct:
                raise ValueError("명령 형식이 맞지 않습니다")
            self._show_plan(self.work.plan_direct(direct, text))
            return
        self._ensure_brain()
        system, prompt, planned = self.work.question(text)
        try:
            answer = self.brain.ask(system, prompt)
        except NeedPaste as np:
            self.paste = {"instruction": text, "planned": planned}
            self._set(phase="paste", paste={"instruction": text, "question": str(np)})
            return
        except (brains.NoLLM, brains.LLMFailed) as exc:
            self.note(f"LLM에서 답을 받지 못했습니다: {exc}. 오른쪽 '화면 요소'에서 직접 고를 수 있습니다.", "error")
            return
        self._plan_from(text, answer, planned)

    def cmd_paste_answer(self, b: dict[str, Any]) -> None:
        if not self.paste:
            return
        p, self.paste = self.paste, None
        self._set(paste=None, phase="guiding")
        self._plan_from(p["instruction"], b.get("answer") or "", p["planned"])

    def _plan_from(self, text: str, answer: str, planned: list[dict[str, Any]]) -> None:
        try:
            plan = self.work.plan_from_answer(text, answer, planned)
        except (ValueError, json.JSONDecodeError) as exc:
            self.note(f"LLM 답을 이해하지 못했습니다: {exc}. 다르게 말해 보거나 '화면 요소'에서 직접 고르세요.", "error")
            return
        if not plan["actions"]:
            self.note("LLM: " + (plan["say"] or "할 일을 정하지 못했습니다. 조금 더 자세히 말해 주세요."), "warn")
            self._set(phase="guiding")
            return
        self._show_plan(plan)

    def _show_plan(self, plan: dict[str, Any]) -> None:
        self.plan = plan
        self._set(phase="planned", plan={"name": plan["name"], "say": plan["say"], "desc": plan["desc"],
                                         "needs": plan["needs"]})

    def cmd_direct(self, b: dict[str, Any]) -> None:
        """화면 요소 목록에서 바로 고른 조작. {do, el, value}"""
        a = {"do": b.get("do"), "el": int(b["el"])}
        if a["do"] in ("fill", "select"):
            a["value"] = b.get("value", "")
        if b.get("secret"):
            a["value"] = "{{secret}}"
        desc = {"click": "클릭", "fill": "입력", "select": "선택", "press": "Enter"}.get(a["do"], a["do"])
        el = next((e for e in self.work.last_list if e["idx"] == a["el"]), None)
        self._show_plan(self.work.plan_direct([a], f"{desc} {describe(el).split(' ', 1)[-1] if el else a['el']}"))

    def cmd_cancel_plan(self, b: dict[str, Any]) -> None:
        self.plan = self.paste = None
        self._set(plan=None, paste=None, phase="guiding")

    def cmd_run_plan(self, b: dict[str, Any]) -> None:
        if not self.plan:
            return
        plan, self.plan = self.plan, None
        res = self.work.run(plan, b.get("values") or {})
        if not res["ok"]:
            self.note(f"실행하지 못했습니다: {res['error']}. 화면을 되돌렸습니다.", "error")
            self._set(phase="guiding", plan=None)
            self._refresh(shot=True)
            return
        self._set(phase="executed", plan=None, pending={"name": plan["name"]})
        self._refresh(shot=True)

    def cmd_manual(self, b: dict[str, Any]) -> None:
        self.work.manual_begin()
        self._set(phase="manual", pending={"name": "직접 조작"})
        self.note("브라우저에서 직접 조작하세요. 다 했으면 '이 조작을 단계로 넣기'를 누르세요.")

    def cmd_confirm(self, b: dict[str, Any]) -> None:
        msg = self.work.confirm(bool(b.get("ok")), b.get("name"))
        self.note(msg)
        self._set(phase="guiding", pending=None)
        self._refresh(shot=True)

    def cmd_undo(self, b: dict[str, Any]) -> None:
        self.note(self.work.undo())
        self._refresh()

    def cmd_shot(self, b: dict[str, Any]) -> None:
        self._refresh(shot=True)

    def cmd_save(self, b: dict[str, Any], quiet: bool = False) -> None:
        """코드 만들기. 녹화 방식이면 녹화를 끝내고 브라우저를 닫는다."""
        if self.project is None:
            return
        out = Path(self.project["out"])
        if self.project["mode"] == "record":
            if self.session is not None and not self.session.closed:
                self.session.settle()
            events = list(self.session.events) if self.session else []
            bld = recording.build(events, self.project.get("system"))
            res = codegen.write_task(bld, out, mode="record", task_name=self.project["name"], events=events)
            self._close()
            self._set(phase="done")
        else:
            res = self.work.save()
        res["files"] = {n: (out / n).read_text(encoding="utf-8") for n in ("main.py", "selectors.json", "input.sample.json")}
        res["secrets"] = list((json.loads(res["files"]["input.sample.json"]).get("secrets") or {}).keys())
        self._set(result=res)
        if not quiet:
            self.note(f"코드를 만들었습니다: {res['dir']}")

    def cmd_test(self, b: dict[str, Any]) -> None:
        """저장한 과제를 새 브라우저로 처음부터 실행. secrets: {"ERP": {"user": "...", "password": "..."}} (저장하지 않음)"""
        if self.project is None:
            return
        if self.state.get("result") is None or self.project["mode"] == "guide":
            self.cmd_save({}, quiet=True)
        res = test_run(Path(self.project["out"]), b.get("secrets") or None)
        steps = [{"name": s["name"], "ok": s["status"] == "success", "error": s.get("error")} for s in res.get("steps", [])]
        err = res.get("error") or {}
        self._set(test={"ok": res.get("status") == "success", "steps": steps,
                        "error": f"{err.get('type', '')}: {err.get('message', '')}".strip(": ") if err else None})
        self.note("시험 실행 결과: " + ("성공" if res.get("status") == "success" else "실패"),
                  "info" if res.get("status") == "success" else "error")

    def cmd_close(self, b: dict[str, Any]) -> None:
        self._close()
        self.project = self.work = self.plan = self.paste = None
        self._set(phase="idle", project=None, steps=[], live=[], plan=None, paste=None, screen=None, elements=[],
                  result=None, test=None)

    def cmd_llm_check(self, b: dict[str, Any]) -> None:
        results: list[dict[str, Any]] = []
        lines: list[str] = []
        brains.check(say=lines.append, results=results)
        self.brain = None  # 설정이 바뀌었을 수 있으니 다음에 다시 고른다
        self._set(llm_check={"results": results, "lines": lines})


_BUSY = {"start": "브라우저를 여는 중", "instruct": "LLM에게 묻는 중", "paste_answer": "답을 읽는 중",
         "run_plan": "브라우저에서 실행하는 중", "confirm": "정리하는 중", "save": "코드를 만드는 중",
         "test": "새 브라우저로 처음부터 실행하는 중 (1~2분)", "llm_check": "LLM 연결을 시험하는 중",
         "elements": "화면 요소를 읽는 중"}
