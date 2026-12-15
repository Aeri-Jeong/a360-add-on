"""명령줄 진입점.

    python -m a360studio                 앱 창 열기 (보통은 이것만 쓴다)
    python -m a360studio shortcut        바탕화면에 'A360 스튜디오' 아이콘 만들기
아래는 앱 없이 명령 창에서 쓰는 방식 (자동화, TEST용):

    python -m a360studio record --url 시작주소 --system ERP -o 과제폴더
    python -m a360studio guide  --url 시작주소 --system ERP -o 과제폴더          (LLM은 자동 연결)
    python -m a360studio llm-check                                          (LLM 연결 점검)
    python -m a360studio rebuild 과제폴더/recording.json --system ERP -o 과제폴더   (녹화본으로 다시 만들기)
"""
from __future__ import annotations

import argparse
import json
import queue
import threading
from pathlib import Path

from . import codegen, recording


def _record(a: argparse.Namespace) -> int:
    from .browser import Session

    s = Session(a.url, headless=False, channel=a.channel)
    print("브라우저에서 업무를 한 번 해 보이세요. 다 했으면 이 창에서 Enter를 누르거나 브라우저를 닫으세요.", flush=True)
    done: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: (input(), done.put(1)), daemon=True).start()
    while done.empty() and not s.closed:
        s.pump(200)
    events = list(s.events)
    s.close()
    b = recording.build(events, a.system)
    res = codegen.write_task(b, Path(a.out), mode="record", task_name=a.name, events=events)
    _report(res)
    return 0


def _guide(a: argparse.Namespace) -> int:
    from . import brains
    from .browser import Session
    from .guide import Console, Guide

    s = Session(a.url, headless=False, channel=a.channel)
    c = Console(s)
    try:
        g = Guide(s, brains.load(a.llm, c, Path(a.out) / ".studio"), c, Path(a.out), system=a.system, task_name=a.name)
        g.loop()
    finally:
        s.close()
    return 0


def _rebuild(a: argparse.Namespace) -> int:
    data = json.loads(Path(a.recording).read_text(encoding="utf-8"))
    b = recording.build(data["events"], a.system)
    res = codegen.write_task(b, Path(a.out), mode=data.get("mode", "record"), task_name=a.name, events=data["events"])
    _report(res)
    print("주의: 녹화본에는 입력값을 남기지 않으므로 input.sample.json의 예시 값은 비어 있습니다.")
    return 0


def _report(res: dict) -> None:
    print(f"과제 폴더를 만들었습니다: {res['dir']}")
    print(f"  조작 {res['actions']}개, 셀렉터 {res['selectors']}개, 입력 {len(res['inputs'])}개 ({', '.join(res['inputs'])})")
    for t in res["todos"]:
        print(f"  확인 필요: {t}")
    print("다음: main.py를 읽어 보고, input.sample.json의 값을 확인한 뒤 TEST 실행하세요 (사용법은 studio/README.md).")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="a360studio", description="새 과제 개발 도구 (명령 없이 실행하면 앱 창이 열린다)")
    sub = p.add_subparsers(dest="cmd")
    sp = sub.add_parser("app", help="앱 창 열기 (기본)")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--no-window", action="store_true", help="창을 열지 않고 주소만 보여 줌")
    sp.add_argument("--channel", help="업무 화면 브라우저: msedge 또는 chrome")
    sp.set_defaults(fn=lambda a: __import__("a360studio.server", fromlist=["run_app"]).run_app(
        a.port, window=not a.no_window, channel=a.channel))
    sp = sub.add_parser("shortcut", help="바탕화면에 아이콘 만들기 (Windows)")
    sp.set_defaults(fn=lambda a: __import__("a360studio.server", fromlist=["make_shortcut"]).make_shortcut())
    for name, fn in (("record", _record), ("guide", _guide)):
        sp = sub.add_parser(name)
        sp.add_argument("--url", required=True, help="시작 주소")
        sp.add_argument("--system", help="셀렉터 키 앞에 붙일 시스템 이름 (예: ERP)")
        sp.add_argument("-o", "--out", required=True, help="만들 과제 폴더")
        sp.add_argument("--name", help="과제 이름 (기본: 폴더 이름)")
        sp.add_argument("--channel", help="msedge 또는 chrome (기본: Windows는 Edge)")
        if name == "guide":
            sp.add_argument("--llm", default=None,
                            help="auto | inhouse | api | claude | opencode | paste | none | 모듈:클래스 (기본: 설정 파일 값, 없으면 auto)")
        sp.set_defaults(fn=fn)
    sp = sub.add_parser("llm-check", help="이 PC에서 쓸 수 있는 LLM을 찾아 연결을 TEST한다")
    sp.add_argument("--only", choices=["inhouse", "api", "claude", "opencode"])
    sp.set_defaults(fn=lambda a: __import__("a360studio.brains", fromlist=["check"]).check(a.only))
    sp = sub.add_parser("rebuild")
    sp.add_argument("recording")
    sp.add_argument("--system")
    sp.add_argument("-o", "--out", required=True)
    sp.add_argument("--name")
    sp.set_defaults(fn=_rebuild)
    a = p.parse_args(argv)
    if a.cmd is None:
        a = p.parse_args(["app", *(argv or [])])
    return a.fn(a)
