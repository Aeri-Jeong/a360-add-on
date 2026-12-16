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

# PyRunner "Python 파일 실행" 액션으로 이 과제를 바로 돌려 보는 연결 파일 (TEST용. 운영은 launcher)
PYRUNNER_BRIDGE = '''"""PyRunner "Python 파일 실행" 액션으로 이 폴더의 main.py를 바로 돌려 보는 연결 파일 (TEST용).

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


DONE_STEP = "끝났는지 확인"


class _Gen:
    """조작 하나를 코드 줄로 바꾸는 공통 부분 (사이트 하나짜리 코드와 여러 대상 코드가 같이 쓴다)."""

    def __init__(self, plan: dict[str, Any] | None = None):
        self.inputs: dict[str, Any] = {}
        self.used_names: dict[str, int] = {}
        self.todos: list[str] = []
        self.uses_values = False
        self.uses_data = False
        self.plan = plan or {}
        self.downloads = 0
        self.uses_business = False  # 조건에 안 맞으면 멈추기 (BusinessError)
        self.loop_try = False       # 반복 안에 '다음 건으로'가 있어 try/except SkipItem을 쓴다
        self.names: list[str] = []  # 단계 이름 (순서대로). 반복 구간을 따질 때 쓴다

    def value(self, a: dict[str, Any], secret_name: str) -> str:
        """넣는 값을 코드에서 어떻게 적을지: 비밀 값, 고정값, 읽은 값, 엑셀 열, 실행 때 받는 값."""
        src = a.get("src") or {}
        kind = src.get("type") or ("secret" if a.get("secret") else "input")
        if kind == "secret" or a.get("secret"):
            return f"ctx.secret({secret_name!r}).{a.get('secret') or 'password'}"
        if kind == "fixed":
            return repr(str(src.get("value") if src.get("value") is not None else a.get("value") or a.get("label") or ""))
        if kind == "var":
            self.uses_values = True
            return f"values[{src.get('name') or ''!r}]"
        if kind == "row":
            return f"row[{src.get('name') or ''!r}]"
        nm = slug(src.get("name"), "") or _input_name(a["key"], self.used_names)
        self.inputs.setdefault(nm, a.get("label") or a.get("value") or "" if a["do"] == "select" else a.get("value") or "")
        return f"inputs[{nm!r}]"

    def lines(self, a: dict[str, Any], v: str, secret_name: str, desk: bool = False) -> list[str] | None:
        """click, fill, select, press, read, upload 한 조작의 코드 줄. 그 밖의 조작(goto, expect)은 None."""
        do, key = a["do"], a.get("key")
        if a.get("popup"):
            v = f"{v}_pop{a['popup']}"  # 새 창 안의 조작
        crit = ", critical=True" if a.get("critical") else ""
        if do == "click":
            if a.get("opens_popup"):
                return [f"{v}_pop{a['opens_popup']} = {v}.click_popup({key!r}{crit})  # 누르면 새 창이 열린다. 그 창에서 이어서 한다"]
            if a.get("download") is not None and not desk:
                self.downloads += 1
                self.uses_values = True
                name = "내려받은_파일" + ("" if self.downloads == 1 else f"_{self.downloads}")
                return [f"values[{name!r}] = {v}.download({key!r}, inputs.get('save_dir'){crit})  # 파일을 내려받고 저장한 경로를 담는다"]
            return [f"{v}.click({key!r}{crit})"]
        if do == "fill":
            return [f"{v}.{'type' if desk else 'fill'}({key!r}, {self.value(a, secret_name)})"]
        if do == "select":
            val = self.value(a, secret_name)
            return [f"{v}.locate({key!r}).select({val})" if desk else f"{v}.locate({key!r}).select_option(label={val})"]
        if do == "press":
            k = str(a.get("value") or "Enter")
            return [f"{v}.locate({key!r}).type_keys({KEYS.get(k, '{ENTER}')!r})" if desk else f"{v}.locate({key!r}).press({k!r})"]
        if do == "read":
            self.uses_values = True
            m = a.get("match") or {}
            if m.get("col") and not desk and a.get("what") != "table":
                col = str(m["col"]).strip()
                src = dict(m.get("src") or {})
                if (src.get("type") or "input") == "input" and not src.get("name"):
                    src["name"] = "match_value"
                val = self.value({"do": "fill", "key": key, "src": src, "value": ""}, secret_name)
                return [f"values[{a.get('var') or '값'!r}] = {v}.cell({key!r}, {int(col) if col.isdigit() else repr(col)}, {val})"
                        f"  # 표에서 {col + '번째' if col.isdigit() else repr(col)} 열이 이 값인 줄을 찾아, 누른 칸과 같은 열을 읽는다"]
            fn = "table" if a.get("what") == "table" and not desk else "text"
            return [f"values[{a.get('var') or '값'!r}] = {v}.{fn}({key!r})  # 화면에서 읽은 값"
                    + (" (표 전체: 줄마다 칸 글자 목록)" if fn == "table" else "")]
        if do == "upload":
            src = a.get("src") or {}
            if not src:
                a = dict(a, src={"type": "input", "name": "upload_file" if "upload_file" not in self.inputs else ""})
            return [f"{v}.upload({key!r}, {self.value(a, secret_name)})  # 파일 선택 칸에 파일 넣기 (파일 경로)"]
        return None

    # ---- 반복(엑셀 줄마다), 조건, 실패 처리 ----------------------------------------------
    def loop_names(self) -> list[str]:
        """반복 구간에 들어가는 단계 이름."""
        lp = self.plan.get("loop") or {}
        if not lp or lp.get("from") not in self.names:
            return []
        i = self.names.index(lp["from"])
        end = lp.get("to") or lp["from"]
        j = max(self.names.index(end) if end in self.names else i, i)
        return self.names[i:j + 1]

    def loop_open(self, name: str) -> list[str]:
        """반복을 여는 줄들. 마지막 줄 다음부터 한 칸 들여 쓴다 (try가 있으면 두 칸: loop_depth)."""
        lp = self.plan.get("loop") or {}
        if not lp or lp.get("from") != name:
            return []
        self.uses_data = True
        nm = slug(lp.get("input"), "") or "excel_path"
        self.inputs.setdefault(nm, lp.get("sample") or "")
        try:
            mx = max(0, int(lp.get("max") or 0))
        except (TypeError, ValueError):
            mx = 0
        cut = f"[:{mx}]" if mx else ""
        inner = self.loop_names()
        errs, conds = self.plan.get("errors") or {}, self.plan.get("conds") or {}
        self.loop_try = any((errs.get(n) or {}).get("action") == "next" for n in inner)
        out = [f"rows = data.read_rows(inputs[{nm!r}]){cut}  # 엑셀(또는 CSV)의 첫 줄은 제목, 그다음 줄부터 한 줄씩"
               + (f" (한 번에 최대 {mx}줄)" if mx else ""),
               "for n, row in enumerate(rows, 1):"]
        if self.loop_try:
            out.append("    try:")
        return out

    @property
    def loop_depth(self) -> int:
        return 2 if self.loop_try else 1

    def loop_close(self, name: str) -> bool:
        lp = self.plan.get("loop") or {}
        return bool(lp) and (lp.get("to") or lp.get("from")) == name

    def loop_end(self) -> list[str]:
        """반복을 닫는 줄들 (for와 같은 깊이 기준)."""
        out = []
        if self.loop_try:
            self.uses_values = True
            out += ["    except SkipItem:  # 이 건은 그만두고 다음 건으로",
                    '        values.setdefault("건너뛴_줄", []).append(n)']
            self.loop_try = False
        return out

    def _cond_expr(self, c: dict[str, Any], var_of: Any) -> tuple[str, str] | None:
        """(조건 식, 사람이 읽는 설명). 정해지지 않았으면 None."""
        when = c.get("when")
        if when in ("exists", "missing") and c.get("key"):
            return (f"{'not ' if when == 'missing' else ''}{var_of(c['key'])}.exists({c['key']!r})",
                    f"요소 {c['key']}이(가) {'안 보일' if when == 'missing' else '보일'} 때")
        if when == "value" and c.get("var"):
            self.uses_values = True
            var, op, val = str(c["var"]), c.get("op") or "eq", str(c.get("value") if c.get("value") is not None else "")
            got = f"str(values.get({var!r}, '')).strip()"
            word = {"eq": "와 같을", "ne": "와 다를", "contains": "이(가) 들어 있을", "ge": " 이상일", "le": " 이하일"}.get(op, "와 같을")
            say = f"읽은 값 '{var}'이(가) {val!r}{word} 때"
            if op in ("ge", "le"):
                try:
                    num = float(val.replace(",", ""))
                except ValueError:
                    self.todos.append(f"조건의 비교 값 {val!r}이(가) 숫자가 아니라 '같을 때'로 바꿔 넣었습니다")
                    return f"{got} == {val!r}", say
                self.uses_data = True
                lit = int(num) if num == int(num) else num
                return f"data.number(values.get({var!r})) {'>=' if op == 'ge' else '<='} {lit}", say
            if op == "contains":
                return f"{val!r} in {got}", say
            return f"{got} {'!=' if op == 'ne' else '=='} {val!r}", say
        return None

    def done_lines(self, var_of: Any, text_var: Any) -> list[str]:
        """과제 맨 끝의 '끝났는지 확인' (성공 기준). 안 맞으면 성공으로 끝내지 않고 멈춘다.

        plan["done"]: {when: text, text, target} | {when: exists, key} | {when: value, var, op, value}
        text_var(대상 이름) -> 그 사이트의 page 변수 이름 (없으면 None).
        """
        c = self.plan.get("done") or {}
        when = c.get("when")
        if when == "text" and str(c.get("text") or "").strip():
            v = text_var(c.get("target"))
            if not v:
                self.todos.append("성공 기준의 '화면 글자 확인'은 사이트에서만 됩니다. 코드에 넣지 않았습니다")
                return []
            return ["", f"with step({DONE_STEP!r}):", f"    {v}.expect(text={str(c['text']).strip()!r})  # 이 글자가 보여야 성공"]
        if when == "exists" and c.get("key"):
            self.uses_business = True
            return ["", f"with step({DONE_STEP!r}):",
                    f"    if not {var_of(c['key'])}.exists({c['key']!r}, "
                    f"{'timeout_s=10' if var_of(c['key']).startswith('win') else 'timeout_ms=10000'}):  # 이 요소가 보여야 성공",
                    f"        raise BusinessError({'성공 기준에 맞지 않습니다: 요소 ' + c['key'] + '이(가) 보이지 않음'!r}, code=\"NOT_DONE\")"]
        if when == "value":
            expr = self._cond_expr(c, var_of)
            if expr:
                self.uses_business = True
                return ["", f"with step({DONE_STEP!r}):", f"    if not ({expr[0]}):  # {expr[1]}만 성공",
                        f"        raise BusinessError({'성공 기준에 맞지 않습니다: ' + expr[1] + '가 아님'!r}, code=\"NOT_DONE\")"]
        return []

    def step_open(self, num: int, name: str, in_loop: bool, var_of: Any,
                  acts: list[dict[str, Any]] | None = None) -> list[tuple[str, bool]]:
        """단계를 여는 줄들. (줄, 그다음 줄부터 한 칸 더 들여 쓰는지). 맨 끝은 항상 with 줄이다.

        조건: 맞을 때만 실행(건너뛰기) / 안 맞으면 멈춤 / 안 맞으면 다음 건으로(반복 안).
        실패 처리: 다시 시도 0~3번, 그래도 안 되면 멈춤 / 이 단계만 건너뜀 / 다음 건으로(반복 안).
        """
        out: list[tuple[str, bool]] = []
        c = (self.plan.get("conds") or {}).get(name) or {}
        expr = self._cond_expr(c, var_of) if c else None
        if expr:
            code, say = expr
            other = c.get("else") or "skip"
            if other == "next" and not in_loop:
                self.todos.append(f"'{name}' 단계의 '다음 건으로'는 반복 안에서만 됩니다. 건너뛰기로 넣었습니다")
                other = "skip"
            if other == "stop":
                self.uses_business = True
                out += [(f"if not ({code}):  # {say}만 진행한다", False),
                        (f"    raise BusinessError({'조건에 맞지 않아 멈춤: ' + name!r}, code=\"CONDITION\")", False)]
            elif other == "next":
                out += [(f"if not ({code}):  # {say}만 진행한다. 아니면 다음 건으로", False),
                        ('    values.setdefault("건너뛴_줄", []).append(n)', False), ("    continue", False)]
                self.uses_values = True
            else:
                out.append((f"if {code}:  # {say}만 이 단계를 한다", True))
        e = (self.plan.get("errors") or {}).get(name) or {}
        try:
            retries = max(0, min(int(e.get("retries") or 0), 3))
        except (TypeError, ValueError):
            retries = 0
        action = e.get("action") or "stop"
        if action == "next" and not in_loop:
            self.todos.append(f"'{name}' 단계의 '다음 건으로'는 반복 안에서만 됩니다. 멈춤으로 넣었습니다")
            action = "stop"
        label = _step_name(num, name, in_loop)
        if retries or action != "stop":
            if retries and any(a.get("critical") for a in acts or []):
                self.todos.append(f"'{name}' 단계에는 되돌릴 수 없는 버튼이 있는데 다시 시도를 걸었습니다. 같은 제출이 두 번 될 수 있으니 확인해 주세요")
            say = {"stop": "멈춘다", "skip": "이 단계만 건너뛴다", "next": "이 건은 그만두고 다음 건으로 간다"}[action]
            out += [(f"for attempt in step.attempts({label}, retries={retries}, on_fail={action!r}):"
                     f"  # 안 되면 {retries}번 다시 하고, 그래도 안 되면 {say}", True),
                    ("with attempt:", False)]
        else:
            out.append((f"with step({label}):", False))
        return out


def group_names(b: Builder, targets: list[dict[str, Any]] | None = None) -> list[str]:
    """코드의 단계 이름 (번호 없이). 반복 구간과 조건을 고를 때 화면에 보여 준다."""
    out: list[str] = []
    for name in action_groups(b, targets):
        if name is not None and (not out or out[-1] != name):
            out.append(name)
    return out


def action_groups(b: Builder, targets: list[dict[str, Any]] | None = None) -> list[str | None]:
    """조작마다 그 조작이 들어가는 단계 이름 (b.actions와 같은 순서. 코드에 안 들어가는 조작은 None)."""
    multi = use_multi(targets)
    specs = {t["name"]: t for t in targets or []}
    out: list[str | None] = []
    loc: dict[Any, str] = dict(b.starts)
    cur = b.start_url or ""
    for a in b.actions:
        n = a.get("target")
        if multi:
            if n not in specs:
                out.append(None)
                continue
            desk = specs[n]["kind"] == "desktop"
            name = a.get("step") or f"{n} {screen_of(a.get('screen_url') or loc.get(n) or '')} {'창' if desk else '화면'}"
            loc[n] = a.get("url_after") or (a["url"] if a.get("do") == "goto" else loc.get(n) or "")
        else:
            name = a.get("step") or f"{screen_of(a.get('screen_url') or cur)} 화면"
            cur = a.get("url_after") or (a["url"] if a.get("do") == "goto" else cur)
        out.append(name)
    return out


def use_multi(targets: list[dict[str, Any]] | None) -> bool:
    """대상이 여러 개거나 데스크톱 프로그램이 있으면 여러 대상용 코드로 만든다."""
    return bool(targets) and (len(targets) > 1 or any(t["kind"] == "desktop" for t in targets))


def render_multi(b: Builder, *, mode: str, task_name: str, targets: list[dict[str, Any]],
                 plan: dict[str, Any] | None = None) -> tuple[str, dict[str, Any], list[str]]:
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
    g = _Gen(plan)
    todos = g.todos
    todos += list(dict.fromkeys(b.warnings))
    inputs = g.inputs
    depth = 0  # 들여쓰기: 반복(for) 안이면 +1, 조건(if) 안이면 +1
    in_loop = False
    secret_targets = list(dict.fromkeys(a["target"] for a in b.actions if a.get("secret") and a.get("target")))
    cur: dict[str, str] = {n: b.starts.get(n) or "" for n in specs}
    opened: list[str] = []
    title_changed = False

    def emit(s: str = "", d: int = 2) -> None:
        lines.append("    " * (d + depth) + s if s else "")

    def var_of_key(key: str) -> str:
        return var.get(key.split(".")[0], "page")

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

    g.names = [nm for nm, _ in groups]
    prev: str | None = None
    num = 0
    for name, acts in groups:
        for n in dict.fromkeys(a["target"] for a in acts):
            if n not in opened:
                open_target(n)
                prev = n
        num += 1
        emit("", 1)
        opening = g.loop_open(name)
        if opening:
            # 반복 안에서 처음 쓰는 대상은 반복 전에 한 번만 연다
            names = [nm for nm, _ in groups]
            end = (plan or {}).get("loop", {}).get("to") or name
            last_i = max(names.index(end) if end in names else 0, names.index(name))
            for _, inner in groups[names.index(name):last_i + 1]:
                for n in dict.fromkeys(a["target"] for a in inner):
                    if n not in opened:
                        open_target(n)
                        prev = n
            emit("", 1)
            for ln in opening:
                emit(ln, 1)
            in_loop, depth = True, g.loop_depth
            prev = None  # 반복이 돌 때마다 맞는 탭이나 창을 다시 앞으로
        extra = 0
        for text, nest in g.step_open(num, name, in_loop, var_of_key, acts):
            emit(text, 1)
            if nest:
                depth += 1
                extra += 1
        for a in acts:
            n, do, key = a["target"], a["do"], a.get("key")
            v = var[n]
            if n != prev:  # 다른 대상으로 넘어간다: 그 탭이나 창을 앞으로
                emit(f"{v}.front()" if is_desk(n) else f"{v}.bring_to_front()")
                prev = n
            code = g.lines(a, v, n, is_desk(n))
            if code is not None:
                for ln in code:
                    emit(ln)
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
        if extra:
            prev = None  # 건너뛸 수 있는 단계 뒤에는 어느 탭이나 창이 앞에 있는지 모른다
        depth -= extra
        if in_loop and g.loop_close(name):
            depth = 0
            for ln in g.loop_end():
                emit(ln, 1)
            in_loop = False
            prev = None
            emit('values["줄_수"] = len(rows)', 1)
            g.uses_values = True
    if not b.actions:
        todos.append("녹화된 조작이 없습니다")
    for n in specs:
        if n not in used:
            todos.append(f"대상 '{n}'에서는 기록된 조작이 없어 코드에 넣지 않았습니다")
    if desks:
        todos.append("데스크톱 프로그램은 실행하는 PC에 같은 경로로 깔려 있어야 합니다. 다르면 main.py 위쪽의 _PATH 값을 고쳐 주세요")
    if title_changed:
        todos.append("창 제목이 main.py의 title_re에 들어갑니다. 사용자 이름, 문서 이름처럼 매번 달라지거나 남기면 안 되는 글자는 지워 주세요")
    depth = 0
    for ln in g.done_lines(var_of_key, lambda t: var.get(t if t in opened and t in webs else next((n for n in reversed(opened) if n in webs), ""))):
        emit(ln, 1)
    emit("", 1)
    emit('return {"status": "done", **values}' if g.uses_values else 'return {"status": "done"}', 1)

    kinds = [k for k, has in (("사이트", any(n in webs for n in used)), ("데스크톱 프로그램", any(n in desks for n in used))) if has]
    mods = ", ".join(sorted({"step", "task"} | ({"web"} if any(n in webs for n in used) else set())
                            | ({"desktop"} if any(n in desks for n in used) else set())
                            | ({"data"} if g.uses_data else set())
                            | ({"BusinessError"} if g.uses_business else set())
                            | ({"SkipItem"} if "except SkipItem" in "\n".join(lines) else set())))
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
    if g.uses_values:
        head.append("    values = {}  # 화면에서 읽은 값, 내려받은 파일 경로. 결과로도 돌려준다")
    return "\n".join(head + lines) + "\n", inputs, todos


def _step_name(num: int, name: str, in_loop: bool) -> str:
    """단계 이름을 코드 글자로: "3. 이름". 반복 안이면 몇 번째 줄인지 넣는다 (어느 줄에서 멈췄는지 보이게)."""
    if not in_loop:
        return repr(f"{num}. {name}")
    safe = f"{num}. {name}".replace("{", "{{").replace("}", "}}")
    return "f" + repr(safe + " (줄 {n})")


def _path_literal(path: str) -> str:
    """경로를 r"..." 글자로 (역슬래시를 그대로 읽게). 역슬래시로 끝나거나 따옴표가 있으면 보통 글자로 쓴다."""
    return 'r"' + path + '"' if '"' not in path and not path.endswith("\\") else repr(path)


def render(b: Builder, *, mode: str, task_name: str, targets: list[dict[str, Any]] | None = None,
           plan: dict[str, Any] | None = None) -> tuple[str, dict[str, Any], list[str]]:
    """main.py 본문, 입력 예시(inputs), 사람이 확인할 것 목록.

    plan: 사람이 정한 것 {"loop": {"from": 단계, "to": 단계, "input": 입력 이름, "sample": 파일 경로},
                         "conds": {단계: {"when": "exists" | "missing", "key": 셀렉터 키}}}
    """
    if use_multi(targets):
        return render_multi(b, mode=mode, task_name=task_name, targets=targets or [], plan=plan)
    sys_name = next(iter(b.selectors), "SYSTEM.x.y").split(".")[0] if b.selectors else "SYSTEM"
    lines: list[str] = []
    g = _Gen(plan)
    todos = g.todos
    todos += list(dict.fromkeys(b.warnings))
    inputs = g.inputs
    uses_secret = any(a.get("secret") for a in b.actions)
    depth = 0
    in_loop = False

    def emit(s: str = "", d: int = 2) -> None:
        lines.append("    " * (d + depth) + s if s else "")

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

    g.names = [nm for nm, _ in groups]
    emit('with step("브라우저 열기"):', 1)
    emit("page = web.open(ctx, START_URL, selectors=selectors)", 2)
    cur_url = b.start_url or ""
    for n, (name, acts) in enumerate(groups, 1):
        emit("", 1)
        opening = g.loop_open(name)
        if opening:
            for ln in opening:
                emit(ln, 1)
            in_loop, depth = True, g.loop_depth
        extra = 0
        for text, nest in g.step_open(n, name, in_loop, lambda key: "page", acts):
            emit(text, 1)
            if nest:
                depth += 1
                extra += 1
        for a in acts:
            do, key = a["do"], a.get("key")
            code = g.lines(a, "page", sys_name)
            if code is not None:
                for ln in code:
                    emit(ln)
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
        depth -= extra
        if in_loop and g.loop_close(name):
            depth = 0
            for ln in g.loop_end():
                emit(ln, 1)
            in_loop = False
            emit('values["줄_수"] = len(rows)', 1)
            g.uses_values = True
    if not b.actions:
        todos.append("녹화된 조작이 없습니다")
    depth = 0
    for ln in g.done_lines(lambda key: "page", lambda t: "page"):
        emit(ln, 1)
    emit("", 1)
    emit('return {"status": "done", **values}' if g.uses_values else 'return {"status": "done"}', 1)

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
            "from a360kit import " + ", ".join(sorted({"step", "task", "web"} | ({"data"} if g.uses_data else set())
                                                         | ({"BusinessError"} if g.uses_business else set())
                                                         | ({"SkipItem"} if "except SkipItem" in "\n".join(lines) else set()))),
            "from a360kit.selectors import FileSelectorProvider",
            "",
            f"START_URL = {(b.start_url or 'about:blank')!r}",
            "",
            "",
            "@task",
            "def run(ctx, inputs):",
            '    selectors = FileSelectorProvider(Path(__file__).with_name("selectors.json"))']
    if g.uses_values:
        head.append("    values = {}  # 화면에서 읽은 값, 내려받은 파일 경로. 결과로도 돌려준다")
    return "\n".join(head + lines) + "\n", inputs, todos


def write_task(b: Builder, out_dir: Path, *, mode: str = "record", task_name: str | None = None,
               template: Path | None = None, events: list[dict[str, Any]] | None = None,
               targets: list[dict[str, Any]] | None = None, plan: dict[str, Any] | None = None,
               edits: dict[str, Any] | None = None) -> dict[str, Any]:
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
    from .author import sync_hosts

    sync_hosts(out_dir)
    src, inputs, todos = render(b, mode=mode, task_name=task_name, targets=targets, plan=plan)
    main = out_dir / "main.py"
    if main.exists() and main.read_text(encoding="utf-8") != src:
        # 다시 만들면 main.py를 덮어쓴다. LLM이 쓴 코드나 사람이 고친 코드가 사라지지 않게 이전 것을 남긴다
        hist = out_dir / ".studio" / "history"
        hist.mkdir(parents=True, exist_ok=True)
        import time as _time
        shutil.copy2(main, hist / f"main_{_time.strftime('%Y%m%d_%H%M%S')}_before_rebuild.py")
        todos.append("main.py를 새로 만들었습니다. 이전 코드(LLM이 쓴 것 포함)는 .studio/history 폴더에 남겼습니다")
    main.write_text(src, encoding="utf-8")
    from .docgen import write_doc

    write_doc(b, out_dir, task_name=task_name, targets=targets, plan=plan, inputs=inputs, mode=mode)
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
        sample["secrets"] = {n: {"user": "", "password": ""} for n in names}  # 값은 비워 둔다. TEST 때만 채우고 저장하지 말 것
    (out_dir / "input.sample.json").write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
    if events is not None:
        # 입력값(로그인 ID 포함)은 남기지 않는다. 예시 값은 input.sample.json에만 있다
        from .recording import read_facts

        safe = [{k: v for k, v in ev.items() if not (k == "value" and ev.get("kind") == "input")} for ev in events]
        safe = [dict(ev, el=read_facts(ev.get("el") or {})) if ev.get("kind") == "read" else ev for ev in safe]  # 읽은 값도 남기지 않는다
        rec: dict[str, Any] = {"mode": mode, "events": safe}
        if targets:
            rec["targets"] = targets
        if plan:
            rec["plan"] = plan
        if edits:
            # 고정값은 사람이 코드에 적기로 한 값이라 남긴다. 그 밖의 넣은 값은 남기지 않는다
            rec["edits"] = edits
        rec["task_name"] = task_name
        (out_dir / "recording.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
    return {"dir": str(out_dir), "actions": len(b.actions), "selectors": len(b.selectors), "inputs": list(inputs),
            "todos": todos}
