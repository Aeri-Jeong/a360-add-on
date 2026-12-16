"""스튜디오 엔진: 사용자 PC에서 브라우저를 움직이는 부분.

앱 화면(server.py + web/)은 이 엔진에 명령을 보내고(submit), 상태(snapshot)를 읽기만 한다.
나중에 화면을 사내 웹 서버로 옮기더라도 이 엔진은 사용자 PC에 남는다 (업무 화면을 사용자 PC의 브라우저로 열어야 하므로).
그때는 server.py가 하는 일을 '웹 서버 <-> 사용자 PC 엔진' 연결로 바꾸면 된다. 명령과 상태 형식은 그대로 쓴다.

Playwright 동기 API는 한 스레드에서만 써야 하므로, 모든 브라우저 작업은 엔진 스레드 하나에서 차례로 한다.
"""
from __future__ import annotations

import difflib
import json
import queue
import re
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from . import author, brains, codegen, recording
from .guide import Workshop, action_text, describe, parse_direct, test_run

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


class _Offline:
    """화면이 열려 있지 않을 때의 기록 보관함 (녹화를 끝낸 뒤, 만들어 둔 과제를 다시 열었을 때)."""

    closed = True
    active = None

    def __init__(self, events: list[dict[str, Any]]):
        self.events = events


CAUSES = {  # TEST 실행 실패를 쉬운 말로: (원인, 해 볼 것)
    "LookupError": ("화면에서 그 버튼이나 입력칸을 찾지 못했습니다",
                    "화면이 아직 안 떴거나, 화면 모양이 녹화 때와 다릅니다. 아래 그림이 기대한 화면인지 보세요. 맞는 화면인데 못 찾았다면 'LLM으로 실패한 단계 고치기'를 누르세요."),
    "ScreenMismatchError": ("기대한 화면이 아닙니다",
                            "앞 단계에서 다른 화면으로 넘어갔습니다. 로그인 실패, 입력값 오류, 안내 창이 흔한 원인입니다. 아래 그림에서 화면의 안내 글을 확인하세요."),
    "TimeoutError": ("기다려도 화면이 바뀌지 않았습니다", "시스템이 느리면 기다리는 시간을 늘려야 합니다. 'LLM으로 실패한 단계 고치기'로 고칠 수 있습니다."),
    "BusinessError": ("업무 규칙에 따라 멈췄습니다 (오류가 아닐 수 있습니다)", "'데이터 없음'처럼 정상적인 중단일 수 있습니다. 멈춘 이유를 읽어 보세요."),
    "KeyError": ("필요한 입력값이나 계정이 없습니다", "TEST 실행 칸의 입력값과 TEST 계정을 채웠는지 확인하세요."),
    "FileNotFoundError": ("파일이 없습니다", "입력값에 적은 파일 경로가 맞는지 확인하세요."),
}


class Engine:
    def __init__(self, *, headless: bool = False, channel: str | None = None, session_factory: Callable | None = None,
                 brain_factory: Callable[[], Any] | None = None, desktop_factory: Callable | None = None):
        self.headless, self.channel = headless, channel
        self._desktop_factory = desktop_factory  # () -> 데스크톱 backend. TEST에서 가짜 화면을 넣는다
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
        self._author_builder: recording.Builder | None = None  # 코드 만들기 때의 조작 기록 (LLM 초안용)
        self._last_test: dict[str, Any] | None = None
        self._proposal: dict[str, Any] | None = None
        self._fail_shot: Path | None = None
        self.state: dict[str, Any] = {"phase": "idle", "notes": [], "busy": "", "project": None, "steps": [],
                                      "live": [], "plan": None, "paste": None, "screen": None, "elements": [],
                                      "result": None, "test": None, "llm": None, "llm_check": None, "error": None, "targets": [],
                                      "proposal": None, "description": "",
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

    def fail_shot(self) -> bytes | None:
        """TEST 실행이 실패한 순간의 화면 그림."""
        p = self._fail_shot
        try:
            return p.read_bytes() if p and p.is_file() else None
        except OSError:
            return None

    def wait_idle(self, timeout: float = 60) -> dict[str, Any]:
        """TEST용: 명령이 다 처리될 때까지 기다린다."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            st = self.snapshot()
            if self.q.empty() and not st["busy"]:
                return st
            time.sleep(0.1)
        raise TimeoutError("엔진이 바쁩니다")

    def call(self, fn: Callable[["Engine"], Any], timeout: float = 120) -> Any:
        """엔진 스레드 안에서 fn(engine)을 실행하고 결과를 돌려준다 (TEST, 확장용)."""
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
        rec = bool(self.project and self.project["mode"] == "record")
        if rec:
            s.follow()  # 사람이 마지막으로 만진 대상의 화면을 보여 준다
        gone = s.gone()
        desk = s.kind == "desktop"
        screen = {"url": "" if desk or gone else s.location(), "title": "" if gone else s.title(), "target": s.active}
        targets = self.project["targets"] if self.project else []
        upd: dict[str, Any] = {"screen": screen, "targets": [
            {"name": t["name"], "kind": t["kind"], "where": t.get("url") or t.get("path"), "active": t["name"] == s.active}
            for t in targets]}
        if self.work is not None:
            upd["steps"] = self.work.step_views()
        if rec:
            b = recording.build(self._by_time(list(s.events)), self.project.get("system"), targets)
            from .guide import action_text
            upd["live"] = [action_text(a, b.selectors, len(targets) > 1) for a in b.actions]
        self._last_events = len(s.events)
        if shot:
            try:
                self._shot_t = time.monotonic()
                png = None if gone else s.screenshot()
                if png:
                    self.screenshot = png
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
                self.note("대상(브라우저, 프로그램)이 모두 닫혔습니다. '다음: 단계별 설정'을 누르면 지금까지 한 것이 저장됩니다.", "warn")
                self._set(phase="done" if self.project and self.project["mode"] == "record" else self.state["phase"])
            return
        s.pump(150)
        web = getattr(s, "web", None) if getattr(s, "web_open", False) else None
        while web is not None and getattr(web, "saved_downloads", None):
            self.note(f"내려받은 파일을 저장했습니다: {web.saved_downloads.pop(0)}")
        trouble = s.trouble() if hasattr(s, "trouble") else None
        if trouble:
            self.note(f"녹화 중 화면을 읽다가 문제가 있었습니다: {trouble}. 일부 조작이 기록되지 않았을 수 있습니다.", "warn")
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
        """새 과제 시작. mode: record(시연 녹화) | guide(말로 지시하기).

        targets: 대상 목록 [{"kind": "web", "name": "ERP", "url": ...}, {"kind": "desktop", "name": "SAP", "path": ...}].
        사이트 여러 개, 프로그램 여러 개를 섞을 수 있다. (옛 방식: url과 system만 주면 사이트 하나짜리 과제)
        """
        from .browser import Session
        from .session import MultiSession, clean_targets

        name = (b.get("name") or "").strip() or "new_task"
        raw = b.get("targets")
        if not raw:
            url = (b.get("url") or "").strip()
            if not url:
                raise ValueError("대상을 하나 이상 넣어 주세요 (사이트 주소나 프로그램 실행 파일 경로)")
            from .session import NAME_RE
            sys_name = recording.system_slug((b.get("system") or "").strip() or None, url)
            raw = [{"kind": "web", "name": sys_name if NAME_RE.match(sys_name) else "", "url": url}]
        targets = clean_targets(raw)
        out = Path(b.get("out") or Path.home() / "a360studio" / recording.slug(name, "task")).expanduser()
        mode = b.get("mode") if b.get("mode") in ("record", "guide") else "guide"
        self.cmd_close({})  # 앞 과제를 완전히 닫는다 (새 대상을 여는 데 실패해도 반쯤 남은 상태가 되지 않게)
        self.session = MultiSession(targets, web_factory=self._web, desktop_factory=self._desktop)
        self.project = {"name": name, "url": targets[0].get("url", ""), "system": targets[0]["name"],
                        "out": str(out), "mode": mode, "targets": targets}
        self.work = Workshop(self.session, None, out, system=self.project["system"], task_name=name, targets=targets)
        self.plan = self.paste = None
        self._set(project=self.project, phase="recording" if mode == "record" else "guiding", plan=None, paste=None,
                  result=None, test=None, steps=[], live=[], elements=[])
        if mode == "guide":
            self._ensure_brain()
        self.note("대상을 열었습니다: " + ", ".join(t["name"] for t in targets) + ". "
                  + ("업무를 한 번 해 보이세요. 다 했으면 '녹화 끝내고 다음'을 누르세요."
                     if mode == "record" else "무엇을 할지 말로 적어 보세요. 예: 로그인해줘"))
        self._refresh(shot=True)

    def _web(self, url: str, **kw: Any) -> Any:
        from .browser import Session

        if self._session_factory:
            return self._session_factory(url, **kw)
        return Session(url, headless=self.headless, channel=self.channel, **kw)

    def _desktop(self) -> Any:
        if self._desktop_factory:
            return self._desktop_factory()
        from .desk import UiaBackend

        return UiaBackend()

    def cmd_add_target(self, b: dict[str, Any]) -> None:
        """작업 중에 대상을 더한다 (다른 사이트, 다른 프로그램)."""
        from .session import clean_targets

        if self.session is None or self.project is None:
            return
        self._no_switch_now()
        t = clean_targets([b])[0]
        self.session.add(t)
        self.project["targets"] = list(self.session.targets)
        self.work.targets = self.project["targets"]
        self.work.last_list = []
        self._set(project=self.project, elements=[])
        self.note(f"대상 '{t['name']}'을(를) 열었습니다.")
        self._refresh(shot=True)

    def cmd_use_target(self, b: dict[str, Any]) -> None:
        """말로 지시하기에서 지금부터 다룰 대상을 바꾼다."""
        if self.session is None:
            return
        self._no_switch_now()
        self.session.use(b.get("name") or "")
        self.work.last_list = []
        self._set(elements=[])
        self._refresh(shot=True)

    def _no_switch_now(self) -> None:
        """계획을 보여 준 뒤나 실행 뒤 확인을 기다리는 동안에는 대상을 바꾸지 못하게 한다 (엉뚱한 대상에서 실행되지 않게)."""
        if self.state.get("phase") in ("planned", "executed", "manual", "paste"):
            raise ValueError("지금 단계의 확인(실행, 맞음/아니오, 취소)을 먼저 끝낸 뒤에 대상을 바꾸거나 더해 주세요")

    @staticmethod
    def _by_time(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """녹화: 사이트와 프로그램의 기록이 들어온 순서가 아니라 실제로 일어난 시각 순서가 되게 한다."""
        keyed, last = [], 0
        for i, ev in enumerate(events):
            last = ev.get("t") or last
            keyed.append((last, i, ev))
        return [ev for _, _, ev in sorted(keyed, key=lambda x: (x[0], x[1]))]

    def _ensure_brain(self) -> None:
        if self.brain is None:
            folder = Path(self.project["out"]) / ".studio" if self.project else Path.home()
            self.brain = (self._brain_factory() if self._brain_factory
                          else brains.load(None, _Say(self), folder, paste=UiPaste()))
            if self.work is not None:
                self.work.brain = self.brain
            self._set(llm=getattr(self.brain, "label", type(self.brain).__name__) if self.brain is not None else "없음")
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
        if p.get("purpose") in ("draft", "repair"):
            self._set(paste=None, phase="done" if self.project and self.project["mode"] == "record" else "guiding")
            self._make_proposal(p["purpose"], b.get("answer") or "", p["screen"], p["system"], p["prompt"], retry=False)
            return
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
        if a["do"] == "read":
            a["name"] = (b.get("name") or "").strip()
            if b.get("what") == "table":
                a["what"] = "table"
        desc = {"click": "클릭", "fill": "입력", "select": "선택", "press": "Enter", "read": "값 읽기"}.get(a["do"], a["do"])
        el = next((e for e in self.work.last_list if e["idx"] == a["el"]), None)
        self._show_plan(self.work.plan_direct([a], f"{desc} {describe(el).split(' ', 1)[-1] if el else a['el']}"))

    def cmd_cancel_plan(self, b: dict[str, Any]) -> None:
        self.plan = self.paste = None
        live = self.session is not None and not self.session.closed
        back = "done" if not live else ("recording" if self.project and self.project["mode"] == "record" else "guiding")
        self._set(plan=None, paste=None, phase=back)

    def cmd_run_plan(self, b: dict[str, Any]) -> None:
        if not self.plan:
            return
        plan, self.plan = self.plan, None
        res = self.work.run(plan, b.get("values") or {})
        for name, got in res.get("reads") or []:  # 읽은 값은 이 화면에만 보여 준다 (LLM에 보내지 않고 저장하지 않는다)
            shown = f"표 {len(got)}줄" if isinstance(got, list) else f"'{str(got)[:60]}'"
            self.note(f"읽은 값 '{name}': {shown}")
        if not res["ok"]:
            self.note(f"실행하지 못했습니다: {res['error']}. 화면을 되돌렸습니다.", "error")
            self._set(phase="guiding", plan=None)
            self._refresh(shot=True)
            return
        self._set(phase="executed", plan=None, pending={"name": plan["name"], "did": list(plan.get("desc") or [])})
        self._refresh(shot=True)

    def cmd_manual(self, b: dict[str, Any]) -> None:
        self.work.manual_begin()
        self._set(phase="manual", pending={"name": "직접 조작"})
        self.note("브라우저나 프로그램에서 직접 해 보이세요. 다 했으면 '해 보인 것을 단계로 넣기'를 누르세요.")

    def cmd_confirm(self, b: dict[str, Any]) -> None:
        after = b.get("after")  # 넣을 자리: 단계 이름(그 뒤), ""(맨 앞), 없으면 맨 끝
        msg = self.work.confirm(bool(b.get("ok")), b.get("name"), after if isinstance(after, str) else None)
        self.note(msg)
        self._set(phase="guiding", pending=None)
        self._refresh(shot=True)

    def cmd_undo(self, b: dict[str, Any]) -> None:
        self.note(self.work.undo())
        self._refresh()

    def cmd_shot(self, b: dict[str, Any]) -> None:
        self._refresh(shot=True)

    def cmd_save(self, b: dict[str, Any], quiet: bool = False) -> None:
        """코드 만들기. 녹화 방식이면 녹화를 끝내고 브라우저를 닫는다. 이미 만든 뒤에는 '코드 다시 만들기'."""
        if self.project is None or self.work is None:
            return
        if self.project["mode"] == "record" and self.session is not None:
            if not self.session.closed:
                self.session.settle()
            events = self._by_time(list(self.session.events))
            # 녹화한 조작에 단계 이름을 붙여 둔다 (단계를 빼거나 옮기고, 나중에 이어서 만들 수 있게)
            bld = recording.build(events, self.project.get("system"), self.project["targets"])
            recording.assign_steps(events, codegen.action_groups(bld, self.project["targets"]), bld)
            self._close()
            self.work.s = _Offline(events)
            self.work.mode = "record"
            self._set(phase="done")
        res = self.work.save()
        self._author_builder = self.work.builder()
        self._publish(res)
        if not quiet:
            self.note(f"코드를 만들었습니다: {res['dir']}")

    def _publish(self, res: dict[str, Any] | None = None, dirty: bool = False) -> None:
        """결과 화면에 보여 줄 것: 파일, 조작 목록(값 정하기), 단계 이름(반복, 조건), 읽은 값 이름."""
        out = Path(self.project["out"])
        res = dict(res if res is not None else (self.state.get("result") or {"dir": str(out), "todos": []}))
        res["files"] = {n: (out / n).read_text(encoding="utf-8") for n in ("main.py", "selectors.json", "input.sample.json", "과제_설명서.md")
                        if (out / n).exists()}
        sample = json.loads(res["files"].get("input.sample.json") or "{}")
        res["secrets"] = list((sample.get("secrets") or {}).keys())
        res["inputs"] = sample.get("inputs") or {}
        bld = self.work.builder()
        targets = self.project["targets"]
        multi = len(targets) > 1
        groups = codegen.action_groups(bld, targets)
        res["actions"] = [{"id": a["id"], "do": a["do"], "text": action_text(a, bld.selectors, multi), "group": g,
                           "src": a.get("src") or ({"type": "secret"} if a.get("secret") else {"type": "input"}),
                           "critical": bool(a.get("critical")), "var": a.get("var"), "what": a.get("what"), "match": a.get("match"),
                           "value": a.get("value") if not a.get("secret") else None}
                          for a, g in zip(bld.actions, groups) if a.get("id") and g is not None]
        res["groups"] = codegen.group_names(bld, targets)
        res["keys"] = [{"key": k, "text": (v.get("fingerprint") or {}).get("label") or (v.get("fingerprint") or {}).get("text") or k}
                       for k, v in bld.selectors.items()]
        res["vars"] = list(dict.fromkeys(a["var"] for a in bld.actions if a["do"] == "read"))
        # TEST 실행 칸에 '입력 이름'만 보이면 어느 칸인지 모른다: 그 값이 들어가는 칸을 같이 보여 준다
        labels: dict[str, str] = {}
        for a in res["actions"]:
            if a["do"] in ("fill", "select", "upload") and a["src"].get("type") == "input":
                key = a["id"].split("#")[0]
                for nm in (a["src"].get("name"), key.split(".")[-1]):
                    if nm and nm in res["inputs"]:
                        labels.setdefault(nm, a["text"].split(" <-")[0])
                        break
        res["input_labels"] = labels
        res["plan"], res["edits"] = self.work.plan, self.work.edits
        res["dirty"] = dirty  # 값, 반복, 단계를 바꿨는데 아직 코드를 다시 만들지 않음
        self._set(result=res, steps=self.work.step_views())

    # ---- 값 정하기, 반복과 조건, 단계 고치기 ---------------------------------------------
    def _need_work(self) -> None:
        if self.project is None or self.work is None:
            raise ValueError("열려 있는 과제가 없습니다")

    def cmd_set_edit(self, b: dict[str, Any]) -> None:
        """조작 하나의 설정을 바꾼다. {id, src: {type, name, value}, critical, var, what, drop}"""
        self._need_work()
        aid = str(b.get("id") or "")
        e = dict(self.work.edits.get(aid) or {})
        if isinstance(b.get("src"), dict):
            src = {k: b["src"].get(k) for k in ("type", "name", "value") if b["src"].get(k) not in (None, "")}
            if src.get("type") not in ("input", "fixed", "var", "row", "secret"):
                raise ValueError("값의 종류를 골라 주세요")
            if src["type"] in ("var", "row") and not src.get("name"):
                raise ValueError("읽은 값이나 엑셀 열의 이름을 골라 주세요")
            e["src"] = src
        for k in ("critical", "drop"):
            if k in b:
                e[k] = bool(b[k])
        for k in ("var", "what"):
            if b.get(k):
                e[k] = str(b[k]).strip()
        if "match" in b:
            m = b["match"]
            if m and str(m.get("col") or "").strip():
                src = {k: (m.get("src") or {}).get(k) for k in ("type", "name", "value") if (m.get("src") or {}).get(k) not in (None, "")}
                if src.get("type") not in ("input", "fixed", "var", "row"):
                    src = {"type": "input"}
                e["match"] = {"col": str(m["col"]).strip(), "src": src}
            else:
                e["match"] = None
        self.work.edits[aid] = e
        self._publish(dirty=True)

    def cmd_set_plan(self, b: dict[str, Any]) -> None:
        """단계마다 정한 것: 언제 진행하나(조건), 반복하나(엑셀 줄마다), 문제가 생기면(다시 시도, 건너뛰기).

        {loop: {from, to, input, sample, max} | None,
         conds: {단계: {when: exists | missing | value, key, var, op, value, else: skip | stop | next}},
         errors: {단계: {retries: 0~3, action: stop | skip | next}}}
        """
        self._need_work()
        if "loop" in b:
            lp = b["loop"]
            if lp and lp.get("from"):
                self.work.plan["loop"] = {k: lp.get(k) for k in ("from", "to", "input", "sample", "max") if lp.get(k)}
            else:
                self.work.plan.pop("loop", None)
        if "conds" in b:
            out: dict[str, Any] = {}
            for name, c in (b["conds"] or {}).items():
                if not c:
                    continue
                other = c.get("else") if c.get("else") in ("skip", "stop", "next") else "skip"
                if c.get("when") in ("exists", "missing") and c.get("key"):
                    out[name] = {"when": c["when"], "key": c["key"], "else": other}
                elif c.get("when") == "value" and c.get("var"):
                    out[name] = {"when": "value", "var": str(c["var"]), "else": other,
                                 "op": c.get("op") if c.get("op") in ("eq", "ne", "contains", "ge", "le") else "eq",
                                 "value": str(c.get("value") if c.get("value") is not None else "")}
            self.work.plan["conds"] = out
        if "errors" in b:
            errs: dict[str, Any] = {}
            for name, e in (b["errors"] or {}).items():
                try:
                    retries = max(0, min(int((e or {}).get("retries") or 0), 3))
                except (TypeError, ValueError):
                    retries = 0
                action = (e or {}).get("action") if (e or {}).get("action") in ("stop", "skip", "next") else "stop"
                if retries or action != "stop":
                    errs[name] = {"retries": retries, "action": action}
            self.work.plan["errors"] = errs
        if "done" in b:  # 과제 맨 끝에서 끝났는지 확인하는 성공 기준
            d = b["done"] or {}
            if d.get("when") == "text" and str(d.get("text") or "").strip():
                self.work.plan["done"] = {"when": "text", "text": str(d["text"]).strip(), **({"target": d["target"]} if d.get("target") else {})}
            elif d.get("when") == "exists" and d.get("key"):
                self.work.plan["done"] = {"when": "exists", "key": d["key"]}
            elif d.get("when") == "value" and d.get("var"):
                self.work.plan["done"] = {"when": "value", "var": str(d["var"]),
                                          "op": d.get("op") if d.get("op") in ("eq", "ne", "contains", "ge", "le") else "eq",
                                          "value": str(d.get("value") if d.get("value") is not None else "")}
            else:
                self.work.plan.pop("done", None)
        if "about" in b:  # 과제 설명서 맨 위에 들어가는 한두 문장
            about = str(b["about"] or "").strip()[:500]
            if about:
                self.work.plan["about"] = about
            else:
                self.work.plan.pop("about", None)
        self._publish(dirty=True)

    def cmd_excel_headers(self, b: dict[str, Any]) -> None:
        """엑셀(CSV) 파일의 제목 줄을 읽는다 (반복에서 어느 열을 어느 칸에 넣을지 고르게)."""
        from a360kit import data

        path = (b.get("path") or "").strip().strip('"')
        try:
            found = data.latest(path)
            self._set(excel={"path": path, "columns": data.headers(found), "error": None,
                             "file": found.name if str(found) != path else None})
        except Exception as exc:
            self._set(excel={"path": path, "columns": [], "error": f"{exc}"})

    def cmd_step_op(self, b: dict[str, Any]) -> None:
        """단계 고치기. {op: drop | rename | up | down, name, new}"""
        self._need_work()
        if self.state.get("phase") in ("planned", "executed", "manual", "paste"):
            raise ValueError("지금 단계의 확인을 먼저 끝내 주세요")
        op, name = b.get("op"), b.get("name") or ""
        msg = {"drop": lambda: self.work.drop_step(name), "rename": lambda: self.work.rename_step(name, b.get("new") or ""),
               "up": lambda: self.work.move_step(name, -1), "down": lambda: self.work.move_step(name, 1)}[op]()
        self.note(msg)
        if self.state.get("result"):
            self._publish(dirty=True)
        else:
            self._set(steps=self.work.step_views())

    # ---- 만들어 둔 과제 다시 열기 --------------------------------------------------------
    def cmd_open(self, b: dict[str, Any]) -> None:
        """과제 폴더를 다시 연다. 값, 반복, 단계를 고치거나 이어서 만들 수 있다. main.py는 '코드 다시 만들기' 전에는 그대로 둔다."""
        out = Path((b.get("dir") or "").strip().strip('"')).expanduser()
        rec_p = out / "recording.json"
        if not rec_p.is_file() or not (out / "main.py").is_file():
            raise ValueError(f"스튜디오로 만든 과제 폴더가 아닙니다 (recording.json, main.py가 있어야 함): {out}")
        rec = json.loads(rec_p.read_text(encoding="utf-8"))
        events = rec.get("events") or []
        targets = rec.get("targets")
        if not targets:  # 옛 버전으로 만든 과제: 사이트 하나
            sel = json.loads((out / "selectors.json").read_text(encoding="utf-8")) if (out / "selectors.json").exists() else {}
            url = next((ev.get("url") for ev in events if ev.get("kind") == "nav"), "") or ""
            name = next(iter(sel), "SITE1.x.y").split(".")[0]
            targets = [{"kind": "web", "name": name, "url": url}]
            for ev in events:
                ev.setdefault("target", name)
        self.cmd_close({})
        name = rec.get("task_name") or out.name
        self.project = {"name": name, "url": targets[0].get("url", ""), "system": targets[0]["name"], "out": str(out),
                        "mode": rec.get("mode") or "guide", "targets": targets}
        self.work = Workshop(_Offline(events), None, out, system=self.project["system"], task_name=name, targets=targets)
        self.work.mode = self.project["mode"]
        self.work.edits, self.work.plan = rec.get("edits") or {}, rec.get("plan") or {}
        if any(ev.get("kind") in ("click", "input", "select", "press") and not ev.get("step") for ev in events):
            bld = recording.build(events, self.project["system"], targets)
            recording.assign_steps(events, codegen.action_groups(bld, targets), bld)
        self._author_builder = self.work.builder()
        self._set(project=self.project, phase="done", plan=None, paste=None, test=None, proposal=None, live=[], elements=[],
                  targets=[{"name": t["name"], "kind": t["kind"], "where": t.get("url") or t.get("path"), "active": False}
                           for t in targets])
        self._publish({"dir": str(out), "todos": [], "opened": True})
        self.note(f"과제를 열었습니다: {out}. 넣었던 값은 저장돼 있지 않으니 TEST 실행 때 입력값을 확인해 주세요.")

    def cmd_resume(self, b: dict[str, Any]) -> None:
        """다시 연 과제(또는 녹화를 끝낸 과제)의 대상을 열어 단계를 이어서 만든다 (말로 지시하기, 직접 조작)."""
        from .session import MultiSession

        self._need_work()
        if self.session is not None and not self.session.closed:
            return
        old = list(self.work.s.events)
        self._close()
        self.session = MultiSession(self.project["targets"], web_factory=self._web, desktop_factory=self._desktop)
        self.session.events[:0] = old  # 앞서 만든 기록 뒤에 이어서 쌓는다
        self.work.s = self.session
        self.work.mark = len(self.session.events)
        self.work.last_list = []
        self.project["mode"] = "guide"
        self._ensure_brain()
        self._set(project=self.project, phase="guiding", plan=None, paste=None, elements=[])
        self.note("대상을 다시 열었습니다. 이어서 할 화면까지 직접 간 다음, 말로 시키거나 '직접 해 보이기'로 단계를 더하세요. "
                  "더한 단계는 맨 뒤에 붙습니다. 왼쪽 단계 목록에서 위아래로 옮길 수 있습니다.")
        self._refresh(shot=True)

    def cmd_test(self, b: dict[str, Any]) -> None:
        """저장한 과제를 새 브라우저로 처음부터 한 단계씩 실행. secrets는 저장하지 않는다. 단계 결과가 바로바로 화면에 보인다."""
        if self.project is None:
            return
        if self.state.get("result") is None:
            self.cmd_save({}, quiet=True)
        live: list[dict[str, Any]] = []

        def on_event(ev: dict[str, Any]) -> None:
            name = ev.get("step")
            if ev.get("event") == "step_start":
                live.append({"name": name, "ok": None})
            elif ev.get("event") in ("step_end", "step_failed"):
                for item in reversed(live):
                    if item["name"] == name and item["ok"] is None:
                        item["ok"] = ev["event"] == "step_end"
                        if ev.get("error"):
                            item["error"] = ev["error"]
                        break
            else:
                return
            self._set(test={"running": True, "steps": [dict(x) for x in live], "ok": None, "error": None})

        self._set(test={"running": True, "steps": [], "ok": None, "error": None})
        out = Path(self.project["out"])
        inputs = b.get("inputs") if isinstance(b.get("inputs"), dict) else None
        if inputs:  # 화면에서 고친 TEST 입력값은 예시 파일에도 남긴다 (비밀 값은 남기지 않는다)
            sp = out / "input.sample.json"
            sample = json.loads(sp.read_text(encoding="utf-8"))
            sample["inputs"] = {**(sample.get("inputs") or {}), **inputs}
            sp.write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
        real = bool(b.get("real"))  # 제출, 결재 버튼까지 실제로 누를지. 기본은 누르기 직전에 멈춘다
        res = test_run(out, b.get("secrets") or None, on_event=on_event, inputs=inputs, stop_before_critical=not real)
        self._last_test = res
        err = res.get("error") or {}
        stopped = err.get("code") == "DRY_RUN_STOP"
        steps = [{"name": s["name"], "ok": s["status"] == "success" or (stopped and s["name"] == err.get("step")),
                  "error": None if stopped else s.get("error")} for s in res.get("steps", [])]
        ok = res.get("status") == "success" or stopped
        cause = hint = None
        self._fail_shot = None
        if err and not stopped:
            cause, hint = CAUSES.get(err.get("type") or "", ("실행 중 오류가 났습니다", "'LLM으로 실패한 단계 고치기'를 눌러 보세요."))
            shots = sorted((out / ".studio" / "artifacts").glob("fail_*.png"), key=lambda p: p.stat().st_mtime)
            self._fail_shot = shots[-1] if shots else None
        self._set(test={"running": False, "ok": ok, "steps": steps, "stopped": stopped,
                        "stopped_at": err.get("step") if stopped else None,
                        "error": f"{err.get('type', '')}: {(str(err.get('message') or '').splitlines() or [''])[0]}".strip(": ") if err and not stopped else None,
                        "cause": cause, "hint": hint, "failed_step": err.get("step") if err and not stopped else None,
                        "shot": time.time() if self._fail_shot else None,
                        "result": res.get("result") if res.get("status") == "success" else None,
                        "videos": res.get("videos") or [],
                        "can_repair": not ok and bool(err) and err.get("kind") != "business"})
        if inputs:
            self._publish(dirty=bool((self.state.get("result") or {}).get("dirty")))
        self.note("TEST 실행 결과: " + ("제출 직전까지 성공 (되돌릴 수 없는 버튼은 누르지 않았습니다)" if stopped else "성공" if ok else "실패"),
                  "info" if ok else "error")

    # ---- LLM이 통째로 쓰고, 실패한 단계만 고치기 ---------------------------------------------
    def _kinds(self) -> set[str]:
        return {t["kind"] for t in (self.project or {}).get("targets", [])} or {"web"}

    def _systems(self) -> list[str]:
        return [t["name"] for t in (self.project or {}).get("targets", [])]

    def _task_dir(self) -> Path:
        return Path(self.project["out"])

    def _system(self) -> str:
        sel = json.loads((self._task_dir() / "selectors.json").read_text(encoding="utf-8"))
        return next(iter(sel), (self.project.get("system") or "SYSTEM") + ".x.y").split(".")[0]

    def cmd_draft(self, b: dict[str, Any]) -> None:
        """시연 전체 + 업무 설명 -> LLM이 main.py 전체 초안을 쓴다."""
        if self.project is None or self.state.get("result") is None:
            raise ValueError("먼저 2번 화면에서 '다음: 단계별 설정'을 눌러 주세요")
        desc = (b.get("description") or "").strip()
        self._set(description=desc)
        self._author_builder = self.work.builder()
        code = (self._task_dir() / "main.py").read_text(encoding="utf-8")
        prompt = author.draft_prompt(desc, self._author_builder, code, self._system(), self.project["targets"])
        self._ask_author("draft", author.system_for("draft", self._kinds(), len(self._systems()) > 1), prompt, None)

    def cmd_repair(self, b: dict[str, Any]) -> None:
        """TEST 실행에서 실패한 단계를, 실패 순간 화면을 보여 주며 LLM이 고친다."""
        if not self._last_test or self._last_test.get("status") == "success":
            raise ValueError("고칠 실패가 없습니다. 먼저 TEST 실행을 해 주세요")
        code = (self._task_dir() / "main.py").read_text(encoding="utf-8")
        sel = json.loads((self._task_dir() / "selectors.json").read_text(encoding="utf-8"))
        screen = self._failure_screen()
        prompt = author.repair_prompt(self.state.get("description") or "", code, self._last_test, sel, screen)
        self._ask_author("repair", author.system_for("repair", self._kinds(), len(self._systems()) > 1), prompt, screen)

    def _ask_author(self, kind: str, system: str, prompt: str, screen: dict[str, Any] | None) -> None:
        self._ensure_brain()
        try:
            answer = self.brain.ask(system, prompt)
        except NeedPaste as np:
            self.paste = {"purpose": kind, "screen": screen, "system": system, "prompt": prompt}
            self._set(phase="paste", paste={"instruction": "코드 초안" if kind == "draft" else "실패한 단계 고치기",
                                            "question": str(np), "purpose": kind})
            return
        except (brains.NoLLM, brains.LLMFailed) as exc:
            self.note(f"LLM에서 답을 받지 못했습니다: {exc}", "error")
            return
        self._make_proposal(kind, answer, screen, system, prompt)

    def _make_proposal(self, kind: str, answer: str, screen: dict[str, Any] | None, system: str, prompt: str,
                       retry: bool = True) -> None:
        try:
            prop = author.parse_code_answer(answer)
        except ValueError as exc:
            self.note(f"LLM 답에서 코드를 찾지 못했습니다: {exc}", "error")
            return
        sel = json.loads((self._task_dir() / "selectors.json").read_text(encoding="utf-8"))
        systems = self._systems() or [self._system()]
        add, errs = author.new_selector_entries(prop["new_selectors"], screen, systems,
                                                {t["name"]: t["kind"] for t in self.project.get("targets", [])})
        e2, warns = author.validate(prop["code"], set(sel) | set(add), self._task_dir(), systems)
        errs += e2
        if errs and retry and not isinstance(self.brain, UiPaste):  # 한 번은 문제를 알려 주고 다시 쓰게 한다
            self.note("LLM 코드에 문제가 있어 한 번 더 고쳐 달라고 했습니다: " + "; ".join(errs[:3]), "warn")
            again = prompt + "\n\n이전 답의 문제 (모두 고쳐서 다시 답한다):\n" + "\n".join("- " + e for e in errs)
            try:
                answer2 = self.brain.ask(system, again)
            except Exception as exc:
                self.note(f"다시 묻지 못했습니다: {exc}", "error")
            else:
                self._make_proposal(kind, answer2, screen, system, prompt, retry=False)
                return
        old = (self._task_dir() / "main.py").read_text(encoding="utf-8")
        diff = "\n".join(difflib.unified_diff(old.splitlines(), prop["code"].splitlines(), "지금 코드", "새 코드",
                                               lineterm="", n=2))
        self._proposal = {"kind": kind, "code": prop["code"], "selectors_add": add}
        self._set(proposal={"kind": kind, "code": prop["code"], "diff": diff, "notes": prop["notes"],
                            "questions": prop["questions"], "inputs": prop["inputs"], "errors": errs, "warns": warns,
                            "new_selectors": list(add)})
        self.note("LLM이 " + ("초안을 썼습니다" if kind == "draft" else "고친 코드를 냈습니다") + ". 확인하고 적용해 주세요.")

    def cmd_apply_proposal(self, b: dict[str, Any]) -> None:
        if not self._proposal:
            return
        if self.state.get("proposal", {}).get("errors") and not b.get("force"):
            raise ValueError("검사에서 막힌 문제가 있어 적용하지 않았습니다")
        backup = author.apply(self._task_dir(), self._proposal)
        self._proposal = None
        out = self._task_dir()
        self._set(proposal=None, test=None)
        self._publish(dirty=bool((self.state.get("result") or {}).get("dirty")))
        self.note(f"새 코드를 적용했습니다 (이전 코드: {backup.name}). 'TEST 실행'으로 확인해 주세요.")

    def cmd_discard_proposal(self, b: dict[str, Any]) -> None:
        self._proposal = None
        self._set(proposal=None)

    def _failure_screen(self) -> dict[str, Any] | None:
        """실패 순간의 화면 요소. 사이트 탭마다, 프로그램 창마다 남은 것을 모두 모아 번호를 이어 붙인다."""
        from .desk import parse_controls_dump

        art = self._task_dir() / ".studio" / "artifacts"
        if not art.exists():
            return None
        steps = (self._last_test or {}).get("steps") or []
        probes = steps[-1].get("screen", {}) if steps else {}
        parts: list[tuple[str, list[dict[str, Any]]]] = []
        for i, f in enumerate(sorted(art.glob("fail_*.html"), key=lambda p: (len(p.name), p.name))):
            m = re.search(r"_tab(\d+)\.html$", f.name)
            pr = probes.get(f"web{m.group(1)}" if m else "web", {})
            try:
                els = self._elements_from_html(f.read_text(encoding="utf-8", errors="replace"))
            except Exception as exc:
                self.note(f"실패 화면을 읽지 못했습니다: {exc}", "warn")
                continue
            path = re.sub(r"^https?://[^/]+", "", pr.get("url", ""))
            parts.append((f"사이트 화면: {pr.get('title', '')} ({path})", els))
        desk_first = False
        targets = (self.project or {}).get("targets", [])
        err = (self._last_test or {}).get("error") or {}
        m = re.search(r"'([A-Za-z][\w-]*)\.[\w-]+\.[\w-]+'", str(err.get("message") or ""))
        failed = next((t for t in targets if m and t["name"] == m.group(1)), None)
        for f in sorted(art.glob("fail_*_controls.txt"), key=lambda p: p.stat().st_mtime):
            els = parse_controls_dump(f.read_text(encoding="utf-8", errors="replace"))
            # 파일 이름 끝의 프로그램 이름(실행 파일 이름)으로 어느 대상의 창인지 찾는다
            owner = next((t for t in targets if t["kind"] == "desktop" and f.name.endswith(
                "_" + re.sub(r"\W", "_", Path(t["path"].replace("\\", "/")).stem) + "_controls.txt")), None)
            pr = probes.get("desktop:" + re.sub(r"\W", "_", Path(owner["path"].replace("\\", "/")).stem), {}) if owner else probes.get("desktop", {})
            part = (f"프로그램 창{' [' + owner['name'] + ']' if owner else ''}: {pr.get('window', '')}", els)
            if failed is not None and owner is not None and owner["name"] == failed["name"]:
                parts.insert(0, part)  # 실패한 단계의 대상 화면을 맨 앞에 (길면 뒤쪽이 잘린다)
                desk_first = True
            else:
                parts.append(part)
        if failed is not None and failed["kind"] == "desktop" and not desk_first:
            parts.sort(key=lambda p: not p[0].startswith("프로그램 창"))
        if not parts:
            return None
        return author.screen_from_parts(parts)

    def _elements_from_html(self, html: str) -> list[dict[str, Any]]:
        """실패 순간 저장된 HTML을 네트워크 없이 열어 요소 목록을 만든다 (입력값은 모으지 않음)."""
        from a360kit.healing import COLLECT_JS

        def collect(ctx: Any) -> list[dict[str, Any]]:
            page = ctx.new_page()
            try:
                page.route("**/*", lambda r: r.abort())
                page.set_content(html, wait_until="domcontentloaded", timeout=10000)
                return page.evaluate(COLLECT_JS)
            finally:
                page.close()

        if self.session is not None and self.session.web_open:
            return collect(self.session.context)
        from playwright.sync_api import sync_playwright

        from .browser import launch_options

        with sync_playwright() as pw:
            br = pw.chromium.launch(**launch_options(headless=True, channel=self.channel))
            try:
                return collect(br.new_context(java_script_enabled=False))
            finally:
                br.close()

    def cmd_close(self, b: dict[str, Any]) -> None:
        self._close()
        self.project = self.work = self.plan = self.paste = None
        self._author_builder = self._last_test = self._proposal = self._fail_shot = None
        self._set(phase="idle", project=None, steps=[], live=[], plan=None, paste=None, screen=None, elements=[], targets=[],
                  result=None, test=None, proposal=None, description="", excel=None)

    def cmd_llm_check(self, b: dict[str, Any]) -> None:
        results: list[dict[str, Any]] = []
        lines: list[str] = []
        brains.check(say=lines.append, results=results)
        self.brain = None  # 설정이 바뀌었을 수 있으니 다음에 다시 고른다
        self._set(llm_check={"results": results, "lines": lines})


_BUSY = {"start": "브라우저를 여는 중", "instruct": "LLM에게 묻는 중", "paste_answer": "답을 읽는 중",
         "run_plan": "브라우저에서 실행하는 중", "confirm": "정리하는 중", "save": "코드를 만드는 중",
         "test": "새 브라우저로 처음부터 실행하는 중 (1~2분)", "llm_check": "LLM 연결을 TEST하는 중",
         "elements": "화면 요소를 읽는 중", "draft": "LLM이 시연 전체를 보고 코드를 쓰는 중 (1~3분)",
         "repair": "LLM이 실패한 단계를 고치는 중", "apply_proposal": "새 코드를 적용하는 중",
         "open": "과제를 여는 중", "resume": "대상을 다시 여는 중", "excel_headers": "엑셀 제목 줄을 읽는 중"}
