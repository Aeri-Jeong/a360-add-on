"""조작 목록 -> 과제 폴더 (main.py, selectors.json, input.sample.json, recording.json + 과제 템플릿)."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import __version__
from .desk import KEYS, is_win, title_of
from .recording import Builder, screen_of, slug

TEMPLATE_DIR = Path(__file__).resolve().parents[3] / "task-template"  # 저장소 안에서 실행할 때

# PyRunner "Python 파일 실행" 액션으로 이 과제를 바로 돌려 보는 연결 파일 (시험용. 운영은 launcher)
PYRUNNER_BRIDGE = '''"""PyRunner "Python 파일 실행" 액션으로 이 폴더의 main.py를 바로 돌려 보는 연결 파일 (시험용).

A360 bot 설정: .py 파일 경로 = 이 파일, 입력(사전) = input.sample.json의 inputs와 같은 키,
자격 증명 이름 = main.py의 ctx.secret("...") 안의 이름. 운영에서는 "Python 과제 실행 (launcher)"를 쓴다.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

from a360kit.runner import execute

here = Path(__file__).resolve().parent
data = json.load(sys.stdin)
data.setdefault("artifacts_dir", str(here / ".runs" / "last"))  # 실패하면 스크린샷, HTML이 여기에 남는다
with tempfile.TemporaryDirectory() as tmp:
    inp, out = Path(tmp) / "in.json", Path(tmp) / "out.json"
    inp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")  # 비밀 값이 든 파일은 끝나면 지워진다
    execute(here / "main.py", inp, out)
    res = json.loads(out.read_text(encoding="utf-8"))
if res.get("error"):
    res["error"].pop("traceback", None)
res["steps_done"] = ", ".join(f"{s['name']}:{s['status']}" for s in res.get("steps", []))
Path(os.environ["A360PY_OUT"]).write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
'''


def _url_part(url: str, prev_url: str | None) -> str:
    """page.expect(url=...)에 넣을 부분. 주소 전체 대신 경로만 써서 서버 주소가 바뀌어도 맞게 한다."""
    u = urlparse(url)
    part = u.path or "/"
    if prev_url and urlparse(prev_url).path == u.path and u.query:
        part += "?" + u.query
    return part


def _input_name(key: str, used: dict[str, int]) -> str:
    base = slug(key.rsplit(".", 1)[-1].replace("-", "_"), "value")
    n = used.get(base, 0) + 1
    used[base] = n
    return base if n == 1 else f"{base}_{n}"


def _title_re(title: str) -> str:
    return "^" + re.escape(title) + "$"


def render_desktop(b: Builder, *, mode: str, task_name: str, desktop: dict[str, Any] | None = None
                   ) -> tuple[str, dict[str, Any], list[str]]:
    """데스크톱 프로그램 과제의 main.py. 웹과 같은 조작 목록을 a360kit.desktop 호출로 옮긴다."""
    desktop = desktop or {}
    sys_name = next(iter(b.selectors), "APP.x.y").split(".")[0] if b.selectors else "APP"
    lines: list[str] = []
    todos: list[str] = list(dict.fromkeys(b.warnings))
    inputs: dict[str, Any] = {}
    used_names: dict[str, int] = {}
    uses_secret = any(a.get("secret") for a in b.actions)
    first_title = title_of(b.start_url or "")
    part = (desktop.get("window") or "").strip()
    start_re = ".*" + re.escape(part) + ".*" if part else _title_re(first_title)

    def emit(s: str = "", d: int = 2) -> None:
        lines.append("    " * d + s if s else "")

    def attach(title: str) -> None:
        emit(f"win = desktop.attach(ctx, title_re={_title_re(title)!r}, selectors=selectors)  # 이 창으로 넘어갔는지")

    groups: list[tuple[str, list[dict[str, Any]]]] = []
    cur = b.start_url or ""
    for a in b.actions:
        name = a.get("step") or f"{screen_of(a.get('screen_url') or cur)} 창"
        if not groups or groups[-1][0] != name:
            groups.append((name, []))
        groups[-1][1].append(a)
        cur = a.get("url_after") or (a["url"] if a.get("do") == "goto" else cur)

    emit('with step("프로그램 창 찾기"):', 1)
    emit("win = desktop.attach(ctx, title_re=WINDOW_TITLE_RE, start=START_CMD, selectors=selectors)", 2)
    cur = b.start_url or ""
    changed = False
    for n, (name, acts) in enumerate(groups, 1):
        emit("", 1)
        emit(f"with step({f'{n}. {name}'!r}):", 1)
        for a in acts:
            do, key = a["do"], a.get("key")
            if do == "click":
                emit(f"win.click({key!r}{', critical=True' if a.get('critical') else ''})")
            elif do == "fill":
                if a.get("secret"):
                    emit(f"win.type({key!r}, ctx.secret({sys_name!r}).{a['secret']})")
                else:
                    nm = _input_name(key, used_names)
                    inputs[nm] = a.get("value") or ""
                    emit(f"win.type({key!r}, inputs[{nm!r}])")
            elif do == "select":
                nm = _input_name(key, used_names)
                inputs[nm] = a.get("label") or a.get("value") or ""
                emit(f"win.locate({key!r}).select(inputs[{nm!r}])")
            elif do == "press":
                emit(f"win.locate({key!r}).type_keys({KEYS.get(str(a.get('value') or 'Enter'), '{ENTER}')!r})")
            elif do == "goto":
                attach(title_of(a["url"]))
                cur, changed = a["url"], True
            elif do == "expect" and a.get("text"):
                if a["text"] in title_of(cur):  # 창 제목에 있는 글자면 제목으로, 아니면 화면 안의 요소 이름으로 확인한다
                    emit(f"win.expect(title={a['text']!r})")
                else:
                    # 같은 글자가 여러 요소에 있어도 되게 첫 번째 것으로 확인한다. (?s): 여러 줄 글자도 맞게
                    emit(f"win.expect(visible={{'title_re': {'(?s).*' + re.escape(a['text']) + '.*'!r}, 'found_index': 0}})")
            if a.get("url_after") and a["url_after"] != cur:
                attach(title_of(a["url_after"]))
                cur, changed = a["url_after"], True
    if not b.actions:
        todos.append("녹화된 조작이 없습니다")
    todos.append("창 제목이 main.py에 들어갑니다. 제목에 사용자 이름, 문서 이름 같은 것이 있으면 WINDOW_TITLE_RE와 title_re에서 지워 주세요")
    if changed:
        todos.append("창 제목에 문서 이름, 날짜처럼 매번 달라지는 글자가 있으면 main.py의 title_re를 고쳐 주세요")
    emit("", 1)
    emit('return {"status": "done"}', 1)

    head = [f'"""{task_name}: {"화면 시연 녹화로" if mode == "record" else "말로 지시하며 한 단계씩 실행해서"} 만든 데스크톱 프로그램 과제 (a360studio {__version__}).',
            "",
            "검토 포인트",
            "- 입력값은 inputs로 받는다. 녹화 때 넣은 예시 값은 input.sample.json에 있다 (코드에는 넣지 않음).",
            f"- 로그인 ID와 비밀번호는 저장하지 않는다. A360 Credential Vault -> PyRunner 입력 -> ctx.secret({sys_name!r})로 받는다." if uses_secret else "- 비밀번호 입력이 없었다.",
            "- 프로그램이 이미 떠 있어야 한다. 스크립트가 직접 실행하게 하려면 START_CMD에 실행 명령을 적는다.",
            "- 창이 바뀌는 조작 뒤에는 desktop.attach(title_re=...)로 새 창을 다시 잡는다. 창 제목이 매번 달라지면 title_re를 고친다.",
            "- 실행하는 PC에 로그인된 화면이 있어야 한다 (화면이 잠겨 있으면 클릭이 되지 않는다).",
            '"""',
            "from pathlib import Path",
            "",
            "from a360kit import desktop, step, task",
            "from a360kit.selectors import FileSelectorProvider",
            "",
            f"WINDOW_TITLE_RE = {start_re!r}",
            f"START_CMD = {(desktop.get('start') or None)!r}",
            "",
            "",
            "@task",
            "def run(ctx, inputs):",
            '    selectors = FileSelectorProvider(Path(__file__).with_name("selectors.json"))']
    return "\n".join(head + lines) + "\n", inputs, todos


def render(b: Builder, *, mode: str, task_name: str, desktop: dict[str, Any] | None = None
           ) -> tuple[str, dict[str, Any], list[str]]:
    """main.py 본문, 입력 예시(inputs), 사람이 확인할 것 목록."""
    if is_win(b.start_url) or desktop:
        return render_desktop(b, mode=mode, task_name=task_name, desktop=desktop)
    sys_name = next(iter(b.selectors), "SYSTEM.x.y").split(".")[0] if b.selectors else "SYSTEM"
    lines: list[str] = []
    todos: list[str] = list(dict.fromkeys(b.warnings))
    inputs: dict[str, Any] = {}
    used_names: dict[str, int] = {}
    uses_secret = any(a.get("secret") for a in b.actions)

    def emit(s: str = "", d: int = 2) -> None:
        lines.append("    " * d + s if s else "")

    groups: list[tuple[str, list[dict[str, Any]]]] = []
    cur_url = b.start_url or ""
    for a in b.actions:
        name = a.get("step") or f"{screen_of(a.get('screen_url') or cur_url)} 화면"
        if not groups or groups[-1][0] != name:
            groups.append((name, []))
        groups[-1][1].append(a)
        if a.get("url_after"):
            cur_url = a["url_after"]
        elif a.get("do") == "goto":
            cur_url = a["url"]

    emit('with step("브라우저 열기"):', 1)
    emit("page = web.open(ctx, START_URL, selectors=selectors)", 2)
    cur_url = b.start_url or ""
    for n, (name, acts) in enumerate(groups, 1):
        emit("", 1)
        emit(f"with step({f'{n}. {name}'!r}):", 1)
        for a in acts:
            do, key = a["do"], a.get("key")
            if a.get("frame_url"):
                emit(f"# TODO(studio): 이 요소는 iframe({a['frame_url']}) 안에 있다. a360kit Page는 아직 iframe을 직접 다루지 않는다")
                todos.append(f"iframe 안 요소: {key}")
            if do == "click":
                emit(f"page.click({key!r}{', critical=True' if a.get('critical') else ''})")
            elif do == "fill":
                if a.get("secret"):
                    emit(f"page.fill({key!r}, ctx.secret({sys_name!r}).{a['secret']})")
                else:
                    nm = _input_name(key, used_names)
                    inputs[nm] = a.get("value") or ""
                    emit(f"page.fill({key!r}, inputs[{nm!r}])")
            elif do == "select":
                nm = _input_name(key, used_names)
                inputs[nm] = a.get("label") or a.get("value") or ""
                emit(f"page.locate({key!r}).select_option(label=inputs[{nm!r}])")
            elif do == "press":
                emit(f"page.locate({key!r}).press({a.get('value', 'Enter')!r})")
            elif do == "goto":
                emit(f"page.goto({a['url']!r})")
                emit(f"page.expect(url={_url_part(a['url'], cur_url)!r})")
                cur_url = a["url"]
            elif do == "expect":
                args = []
                if a.get("url"):
                    args.append(f"url={a['url']!r}")
                if a.get("text"):
                    args.append(f"text={a['text']!r}")
                if args:
                    emit(f"page.expect({', '.join(args)})")
            if a.get("url_after") and a["url_after"].split("#")[0] != cur_url.split("#")[0]:
                emit(f"page.expect(url={_url_part(a['url_after'], cur_url)!r})  # 기대한 화면으로 넘어갔는지")
                cur_url = a["url_after"]
    if not b.actions:
        todos.append("녹화된 조작이 없습니다")
    emit("", 1)
    emit('return {"status": "done"}', 1)

    head = [f'"""{task_name}: {"화면 시연 녹화로" if mode == "record" else "말로 지시하며 한 단계씩 실행해서"} 만든 과제 (a360studio {__version__}).',
            "",
            "검토 포인트",
            "- 입력값은 inputs로 받는다. 녹화 때 넣은 예시 값은 input.sample.json에 있다 (코드에는 넣지 않음).",
            f"- 로그인 ID와 비밀번호는 저장하지 않는다. A360 Credential Vault -> PyRunner 입력 -> ctx.secret({sys_name!r})로 받는다." if uses_secret else "- 비밀번호 입력이 없었다.",
            "- 화면이 바뀌는 조작 뒤에는 page.expect(url=...)를 넣었다. 화면 글자 확인(text=...)을 더하면 더 안전하다.",
            "- '# TODO(studio)' 표시가 있으면 사람이 확인해야 한다.",
            '"""',
            "from pathlib import Path",
            "",
            "from a360kit import step, task, web",
            "from a360kit.selectors import FileSelectorProvider",
            "",
            f"START_URL = {(b.start_url or 'about:blank')!r}",
            "",
            "",
            "@task",
            "def run(ctx, inputs):",
            '    selectors = FileSelectorProvider(Path(__file__).with_name("selectors.json"))']
    return "\n".join(head + lines) + "\n", inputs, todos


def write_task(b: Builder, out_dir: Path, *, mode: str = "record", task_name: str | None = None,
               template: Path | None = None, events: list[dict[str, Any]] | None = None,
               desktop: dict[str, Any] | None = None) -> dict[str, Any]:
    out_dir = Path(out_dir)
    task_name = task_name or out_dir.name
    tpl = Path(template) if template else TEMPLATE_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    if tpl.is_dir():
        for item in tpl.iterdir():
            if item.name in ("main.py", "__pycache__") or (out_dir / item.name).exists():
                continue
            if item.is_dir():
                shutil.copytree(item, out_dir / item.name, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(item, out_dir / item.name)
    src, inputs, todos = render(b, mode=mode, task_name=task_name, desktop=desktop)
    (out_dir / "main.py").write_text(src, encoding="utf-8")
    (out_dir / "pyrunner_run.py").write_text(PYRUNNER_BRIDGE, encoding="utf-8")
    (out_dir / "selectors.json").write_text(json.dumps(b.selectors, ensure_ascii=False, indent=2), encoding="utf-8")
    sys_name = next(iter(b.selectors)).split(".")[0] if b.selectors else "SYSTEM"
    old_path = out_dir / "input.sample.json"
    if old_path.exists():  # 다시 만들 때 사람이 채워 둔 예시 값은 살린다
        try:
            old = json.loads(old_path.read_text(encoding="utf-8")).get("inputs") or {}
            inputs = {k: (v if v not in ("", None) else old.get(k, v)) for k, v in inputs.items()}
        except (OSError, ValueError):
            pass
    sample = {"task": task_name, "inputs": inputs}
    if any(a.get("secret") for a in b.actions):
        sample["secrets"] = {sys_name: {"user": "", "password": ""}}  # 값은 비워 둔다. 시험 때만 채우고 저장하지 말 것
    (out_dir / "input.sample.json").write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
    if events is not None:
        # 입력값(로그인 ID 포함)은 남기지 않는다. 예시 값은 input.sample.json에만 있다
        safe = [{k: v for k, v in ev.items() if not (k == "value" and ev.get("kind") == "input")} for ev in events]
        rec: dict[str, Any] = {"mode": mode, "events": safe}
        if desktop:
            rec["desktop"] = desktop
        (out_dir / "recording.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
    return {"dir": str(out_dir), "actions": len(b.actions), "selectors": len(b.selectors), "inputs": list(inputs),
            "todos": todos}
