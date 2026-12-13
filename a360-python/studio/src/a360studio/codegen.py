"""조작 목록 -> 과제 폴더 (main.py, selectors.json, input.sample.json, recording.json + 과제 템플릿)."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import __version__
from .desk import KEYS, title_of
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
    # 주소 뒤의 ?검색어=값 부분은 넣지 않는다. 사람이 넣은 값이 들어 있을 수 있고 실행 때마다 달라진다
    return u.path or "/"


def _input_name(key: str, used: dict[str, int]) -> str:
    base = slug(key.rsplit(".", 1)[-1].replace("-", "_"), "value")
    n = used.get(base, 0) + 1
    used[base] = n
    return base if n == 1 else f"{base}_{n}"


def _title_re(title: str) -> str:
    return "^" + re.escape(title) + "$"


def _ident(name: str) -> str:
    return re.sub(r"\W", "_", name)


def use_multi(targets: list[dict[str, Any]] | None) -> bool:
    """대상이 여러 개거나 데스크톱 프로그램이 있으면 여러 대상용 코드로 만든다."""
    return bool(targets) and (len(targets) > 1 or any(t["kind"] == "desktop" for t in targets))


def render_multi(b: Builder, *, mode: str, task_name: str, targets: list[dict[str, Any]]
                 ) -> tuple[str, dict[str, Any], list[str]]:
    """사이트 여러 개, 데스크톱 프로그램 여러 개를 오가는 과제의 main.py.

    사이트는 한 브라우저의 탭 하나씩(page 변수), 프로그램은 실행 파일 경로로 붙는 창 하나씩(win 변수).
    대상은 처음 쓰는 자리에서 연다. 다른 대상으로 넘어갈 때는 그 탭이나 창을 앞으로 가져온다.
    """
    specs = {t["name"]: t for t in targets}
    webs = [t["name"] for t in targets if t["kind"] == "web"]
    desks = [t["name"] for t in targets if t["kind"] == "desktop"]
    used = [n for n in dict.fromkeys(a.get("target") for a in b.actions) if n in specs]
    var = {n: ("page" if len(webs) == 1 else f"page_{_ident(n).lower()}") for n in webs}
    var.update({n: ("win" if len(desks) == 1 else f"win_{_ident(n).lower()}") for n in desks})
    const = {n: f"{_ident(n).upper()}_{'URL' if specs[n]['kind'] == 'web' else 'PATH'}" for n in specs}
    lines: list[str] = []
    todos: list[str] = list(dict.fromkeys(b.warnings))
    inputs: dict[str, Any] = {}
    used_names: dict[str, int] = {}
    secret_targets = list(dict.fromkeys(a["target"] for a in b.actions if a.get("secret") and a.get("target")))
    cur: dict[str, str] = {n: b.starts.get(n) or "" for n in specs}
    opened: list[str] = []
    title_changed = False

    def emit(s: str = "", d: int = 2) -> None:
        lines.append("    " * d + s if s else "")

    def is_desk(n: str) -> bool:
        return specs[n]["kind"] == "desktop"

    def open_target(n: str) -> None:
        emit("", 1)
        if is_desk(n):
            emit(f"with step({n + ' 프로그램 창 찾기'!r}):", 1)
            emit(f"{var[n]} = desktop.attach(ctx, path={const[n]}, selectors=selectors)  # 떠 있으면 붙고, 없으면 실행한다")
        else:
            emit(f"with step({n + ' 열기'!r}):", 1)
            first = next((o for o in opened if not is_desk(o)), None)
            if first is None:
                emit(f"{var[n]} = web.open(ctx, {const[n]}, selectors=selectors)")
            else:
                emit(f"{var[n]} = {var[first]}.new_tab({const[n]})  # 같은 브라우저의 새 탭 (로그인 상태를 같이 쓴다)")
        opened.append(n)

    def attach(n: str, title: str) -> None:
        emit(f"{var[n]} = desktop.attach(ctx, path={const[n]}, title_re={_title_re(title)!r}, launch=False, "
             "selectors=selectors)  # 이 창으로 넘어갔는지 (프로그램을 새로 실행하지는 않는다)")

    groups: list[tuple[str, list[dict[str, Any]]]] = []
    loc = dict(cur)
    for a in b.actions:
        n = a.get("target")
        if n not in specs:
            continue
        name = a.get("step") or f"{n} {screen_of(a.get('screen_url') or loc[n])} {'창' if is_desk(n) else '화면'}"
        if not groups or groups[-1][0] != name:
            groups.append((name, []))
        groups[-1][1].append(a)
        loc[n] = a.get("url_after") or (a["url"] if a.get("do") == "goto" else loc[n])

    prev: str | None = None
    num = 0
    for name, acts in groups:
        for n in dict.fromkeys(a["target"] for a in acts):
            if n not in opened:
                open_target(n)
                prev = n
        num += 1
        emit("", 1)
        emit(f"with step({f'{num}. {name}'!r}):", 1)
        for a in acts:
            n, do, key = a["target"], a["do"], a.get("key")
            v = var[n]
            if n != prev:  # 다른 대상으로 넘어간다: 그 탭이나 창을 앞으로
                emit(f"{v}.front()" if is_desk(n) else f"{v}.bring_to_front()")
                prev = n
            if a.get("frame_url"):
                emit(f"# TODO(studio): 이 요소는 iframe({a['frame_url']}) 안에 있다. a360kit Page는 아직 iframe을 직접 다루지 않는다")
                todos.append(f"iframe 안 요소: {key}")
            if do == "click":
                emit(f"{v}.click({key!r}{', critical=True' if a.get('critical') else ''})")
            elif do == "fill":
                fn = "type" if is_desk(n) else "fill"
                if a.get("secret"):
                    emit(f"{v}.{fn}({key!r}, ctx.secret({n!r}).{a['secret']})")
                else:
                    nm = _input_name(key, used_names)
                    inputs[nm] = a.get("value") or ""
                    emit(f"{v}.{fn}({key!r}, inputs[{nm!r}])")
            elif do == "select":
                nm = _input_name(key, used_names)
                inputs[nm] = a.get("label") or a.get("value") or ""
                emit(f"{v}.locate({key!r}).select(inputs[{nm!r}])" if is_desk(n)
                     else f"{v}.locate({key!r}).select_option(label=inputs[{nm!r}])")
            elif do == "press":
                k = str(a.get("value") or "Enter")
                emit(f"{v}.locate({key!r}).type_keys({KEYS.get(k, '{ENTER}')!r})" if is_desk(n)
                     else f"{v}.locate({key!r}).press({k!r})")
            elif do == "goto":
                if is_desk(n):
                    attach(n, title_of(a["url"]))
                    title_changed = True
                else:
                    emit(f"{v}.goto({a['url']!r})")
                    emit(f"{v}.expect(url={_url_part(a['url'], cur[n])!r})")
                cur[n] = a["url"]
            elif do == "expect":
                if is_desk(n) and a.get("text"):
                    if a["text"] in title_of(cur[n]):  # 창 제목에 있는 글자면 제목으로, 아니면 화면 안의 요소 이름으로 확인한다
                        emit(f"{v}.expect(title={a['text']!r})")
                    else:
                        # 같은 글자가 여러 요소에 있어도 되게 첫 번째 것으로 확인한다. (?s): 여러 줄 글자도 맞게
                        emit(f"{v}.expect(visible={{'title_re': {'(?s).*' + re.escape(a['text']) + '.*'!r}, 'found_index': 0}})")
                elif not is_desk(n):
                    args = ([f"url={a['url']!r}"] if a.get("url") else []) + ([f"text={a['text']!r}"] if a.get("text") else [])
                    if args:
                        emit(f"{v}.expect({', '.join(args)})")
            if a.get("dialog"):
                emit(f"# 여기서 사이트가 알림/확인 창을 띄웠다: {a['dialog']!r}. 실행 때 자동으로 '확인'을 누른다")
            after = a.get("url_after")
            if after and is_desk(n) and after != cur[n]:
                attach(n, title_of(after))
                cur[n], title_changed = after, True
            elif after and not is_desk(n) and after.split("#")[0] != cur[n].split("#")[0]:
                emit(f"{v}.expect(url={_url_part(after, cur[n])!r})  # 기대한 화면으로 넘어갔는지")
                cur[n] = after
    if not b.actions:
        todos.append("녹화된 조작이 없습니다")
    for n in specs:
        if n not in used:
            todos.append(f"대상 '{n}'에서는 기록된 조작이 없어 코드에 넣지 않았습니다")
    if desks:
        todos.append("데스크톱 프로그램은 실행하는 PC에 같은 경로로 깔려 있어야 합니다. 다르면 main.py 위쪽의 _PATH 값을 고쳐 주세요")
    if title_changed:
        todos.append("창 제목이 main.py의 title_re에 들어갑니다. 사용자 이름, 문서 이름처럼 매번 달라지거나 남기면 안 되는 글자는 지워 주세요")
    emit("", 1)
    emit('return {"status": "done"}', 1)

    kinds = [k for k, has in (("사이트", any(n in webs for n in used)), ("데스크톱 프로그램", any(n in desks for n in used))) if has]
    mods = ", ".join(sorted({"step", "task"} | ({"web"} if any(n in webs for n in used) else set())
                            | ({"desktop"} if any(n in desks for n in used) else set())))
    head = [f'"""{task_name}: {"화면 시연 녹화로" if mode == "record" else "말로 지시하며 한 단계씩 실행해서"} 만든 과제 (a360studio {__version__}).',
            "",
            f"대상: {', '.join(used) or '(없음)'}  ({' + '.join(kinds) or '없음'})",
            "",
            "검토 포인트",
            "- 입력값은 inputs로 받는다. 녹화 때 넣은 예시 값은 input.sample.json에 있다 (코드에는 넣지 않음).",
            ("- 로그인 ID와 비밀번호는 저장하지 않는다. A360 Credential Vault -> PyRunner 입력 -> ctx.secret(대상 이름)으로 받는다: "
             + ", ".join(secret_targets)) if secret_targets else "- 비밀번호 입력이 없었다.",
            "- 사이트는 한 브라우저의 탭 하나씩 쓴다 (new_tab). 화면이 바뀌는 조작 뒤에는 expect(url=...)를 넣었다.",
            "- 프로그램은 실행 파일 경로로 찾는다. 떠 있으면 그 창에 붙고 없으면 실행한다. 창이 바뀌면 title_re로 다시 잡는다.",
            "- 데스크톱 조작은 로그인된 화면이 있어야 한다 (화면이 잠겨 있으면 클릭이 되지 않는다).",
            "- '# TODO(studio)' 표시가 있으면 사람이 확인해야 한다.",
            '"""',
            "from pathlib import Path",
            "",
            f"from a360kit import {mods}",
            "from a360kit.selectors import FileSelectorProvider",
            ""]
    for n in used:
        t = specs[n]
        head.append(f"{const[n]} = {t['url']!r}" if t["kind"] == "web" else f"{const[n]} = {_path_literal(t['path'])}")
    head += ["", "", "@task", "def run(ctx, inputs):",
             '    selectors = FileSelectorProvider(Path(__file__).with_name("selectors.json"))']
    return "\n".join(head + lines) + "\n", inputs, todos


def _path_literal(path: str) -> str:
    """경로를 r"..." 글자로 (역슬래시를 그대로 읽게). 역슬래시로 끝나거나 따옴표가 있으면 보통 글자로 쓴다."""
    return 'r"' + path + '"' if '"' not in path and not path.endswith("\\") else repr(path)


def render(b: Builder, *, mode: str, task_name: str, targets: list[dict[str, Any]] | None = None
           ) -> tuple[str, dict[str, Any], list[str]]:
    """main.py 본문, 입력 예시(inputs), 사람이 확인할 것 목록."""
    if use_multi(targets):
        return render_multi(b, mode=mode, task_name=task_name, targets=targets or [])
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
            if a.get("dialog"):
                emit(f"# 여기서 사이트가 알림/확인 창을 띄웠다: {a['dialog']!r}. 실행 때 자동으로 '확인'을 누른다")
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
               targets: list[dict[str, Any]] | None = None) -> dict[str, Any]:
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
    src, inputs, todos = render(b, mode=mode, task_name=task_name, targets=targets)
    main = out_dir / "main.py"
    if main.exists() and main.read_text(encoding="utf-8") != src:
        # 다시 만들면 main.py를 덮어쓴다. LLM이 쓴 코드나 사람이 고친 코드가 사라지지 않게 이전 것을 남긴다
        hist = out_dir / ".studio" / "history"
        hist.mkdir(parents=True, exist_ok=True)
        import time as _time
        shutil.copy2(main, hist / f"main_{_time.strftime('%Y%m%d_%H%M%S')}_before_rebuild.py")
        todos.append("main.py를 새로 만들었습니다. 이전 코드(LLM이 쓴 것 포함)는 .studio/history 폴더에 남겼습니다")
    main.write_text(src, encoding="utf-8")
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
        names = dict.fromkeys(a.get("target") or sys_name for a in b.actions if a.get("secret"))
        sample["secrets"] = {n: {"user": "", "password": ""} for n in names}  # 값은 비워 둔다. 시험 때만 채우고 저장하지 말 것
    (out_dir / "input.sample.json").write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
    if events is not None:
        # 입력값(로그인 ID 포함)은 남기지 않는다. 예시 값은 input.sample.json에만 있다
        safe = [{k: v for k, v in ev.items() if not (k == "value" and ev.get("kind") == "input")} for ev in events]
        rec: dict[str, Any] = {"mode": mode, "events": safe}
        if targets:
            rec["targets"] = targets
        (out_dir / "recording.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
    return {"dir": str(out_dir), "actions": len(b.actions), "selectors": len(b.selectors), "inputs": list(inputs),
            "todos": todos}
