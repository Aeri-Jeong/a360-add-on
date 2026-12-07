"""bot JSON 노드 트리를 Python 코드로 내보낸다."""
from __future__ import annotations

import collections
import json
from dataclasses import dataclass, field
from typing import Any, Callable

from .expr import Expr, pyname

Node = dict[str, Any]


def attrs(node: Node) -> dict[str, Any]:
    return {a["name"]: a for a in node.get("attributes", []) or []}


def aval(node: Node, name: str) -> dict | None:
    a = attrs(node).get(name)
    return a.get("value") if a else None


def sub_attrs(a: dict) -> dict[str, Any]:
    return {x["name"]: x.get("value") for x in a.get("attributes", []) or []}


@dataclass
class Report:
    total: int = 0
    converted: int = 0
    unsupported: collections.Counter = field(default_factory=collections.Counter)
    used: collections.Counter = field(default_factory=collections.Counter)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        rate = round(self.converted / self.total * 100, 1) if self.total else 100.0
        return {"total_actions": self.total, "converted": self.converted, "coverage_pct": rate,
                "unsupported": dict(self.unsupported.most_common()),
                "actions_used": {f"{k[0]}.{k[1]}": v for k, v in self.used.most_common()},
                "warnings": sorted(set(self.warnings))}


Handler = Callable[["Emitter", Node, int], None]
HANDLERS: dict[tuple[str, str], Handler] = {}
CONDITIONS: dict[tuple[str, str], Callable[["Emitter", dict], str]] = {}


def handles(pkg: str, *cmds: str):
    def deco(fn: Handler) -> Handler:
        for c in cmds:
            HANDLERS[(pkg.lower(), c.lower())] = fn
        return fn
    return deco


def condition(pkg: str, *names: str):
    def deco(fn):
        for n in names:
            CONDITIONS[(pkg.lower(), n.lower())] = fn
        return fn
    return deco


class Emitter:
    def __init__(self, bot: dict[str, Any]):
        self.bot = bot
        self.var_types = {v["name"]: v.get("type", "") for v in bot.get("variables", [])}
        self.x = Expr(self.var_types)
        self.lines: list[str] = []
        self.report = Report()
        self.imports: set[str] = set()

    # ---- 출력 도우미 ----------------------------------------------------
    def w(self, depth: int, line: str) -> None:
        self.lines.append("    " * depth + line)

    def comment(self, depth: int, text: str) -> None:
        for ln in str(text).splitlines() or [""]:
            self.w(depth, "# " + ln if ln else "#")

    def ret(self, node: Node) -> str | None:
        r = node.get("returnTo")
        if r and r.get("type") == "VARIABLE":
            return pyname(r["variableName"])
        return None

    def assign(self, depth: int, node: Node, expr: str) -> None:
        target = self.ret(node)
        self.w(depth, f"{target} = {expr}" if target else expr)

    def v(self, node: Node, name: str, default: str = "None") -> str:
        val = aval(node, name)
        return default if val is None else self.x.value(val)

    # ---- 트리 ----------------------------------------------------------
    def block(self, nodes: list[Node], depth: int) -> None:
        start = len(self.lines)
        for n in nodes or []:
            self.node(n, depth)
        if len(self.lines) == start or all(l.strip().startswith("#") for l in self.lines[start:]):
            self.w(depth, "pass")

    def node(self, n: Node, depth: int) -> None:
        pkg, cmd = n.get("packageName", ""), n.get("commandName", "")
        if n.get("disabled"):
            self.w(depth, f"# (비활성 action 생략) {pkg}.{cmd}")
            return
        key = (pkg.lower(), cmd.lower())
        self.report.total += 1
        self.report.used[(pkg, cmd)] += 1
        h = HANDLERS.get(key)
        if h is None:
            self.unsupported(n, depth)
            return
        try:
            h(self, n, depth)
            self.report.converted += 1
        except Exception as exc:  # 규칙은 있지만 이 노드의 속성 조합을 처리 못함
            self.report.warnings.append(f"{pkg}.{cmd}: {exc}")
            self.unsupported(n, depth, reason=str(exc))

    def unsupported(self, n: Node, depth: int, reason: str = "") -> None:
        pkg, cmd = n.get("packageName", ""), n.get("commandName", "")
        self.report.unsupported[f"{pkg}.{cmd}"] += 1
        self.w(depth, f"# TODO(convert): {pkg}.{cmd} 변환 규칙 없음{' - ' + reason if reason else ''}")
        a = {k: v.get("value") for k, v in attrs(n).items()}
        for ln in json.dumps(a, ensure_ascii=False)[:600].splitlines():
            self.w(depth, f"#   원본 속성: {ln}")
        if n.get("returnTo"):
            self.w(depth, f"#   결과 변수: {json.dumps(n['returnTo'], ensure_ascii=False)}")
        self.w(depth, f"raise NotImplementedError({f'{pkg}.{cmd}'!r})")
        for b in n.get("branches", []) or []:
            self.w(depth, f"# (위 action의 하위 분기 {b.get('commandName')} 생략)")

    def cond(self, a: dict) -> str:
        v = a.get("value") or {}
        key = ((v.get("packageName") or "").lower(), (v.get("conditionalName") or "").lower())
        fn = CONDITIONS.get(key)
        if fn is None:
            name = f"{v.get('packageName')}.{v.get('conditionalName')}"
            self.report.warnings.append(f"조건 미대응: {name}")
            self.report.unsupported[f"조건 {name}"] += 1
            self.imports.add("compat")
            # 조용히 False로 넘어가지 않고 실행 시 바로 실패하게 한다
            return f"compat.unsupported_condition({name!r}, {json.dumps(sub_attrs(a), ensure_ascii=False)[:300]!r})"
        return fn(self, a)


# ====================================================================
# 흐름 제어
# ====================================================================
@handles("Step", "step")
def _step(e: Emitter, n: Node, d: int) -> None:
    e.imports.add("step")
    e.w(d, f"with step({e.v(n, 'title', repr('단계'))}):")
    e.block(n.get("children", []), d + 1)


@handles("Comment", "Comment")
def _comment(e: Emitter, n: Node, d: int) -> None:
    val = aval(n, "comment") or {}
    e.comment(d, val.get("string") or val.get("expression") or "")


@handles("If", "if")
def _if(e: Emitter, n: Node, d: int) -> None:
    c = attrs(n).get("condition")
    e.w(d, f"if {e.cond(c) if c else 'False'}:")
    e.block(n.get("children", []), d + 1)
    for b in n.get("branches", []) or []:
        bc = (b.get("commandName") or "").lower()
        if bc == "elseif":
            c2 = attrs(b).get("condition")
            e.w(d, f"elif {e.cond(c2) if c2 else 'False'}:")
        elif bc == "else":
            e.w(d, "else:")
        else:
            raise ValueError(f"If 분기 미대응: {bc}")
        e.block(b.get("children", []), d + 1)


@handles("ErrorHandler", "try")
def _try(e: Emitter, n: Node, d: int) -> None:
    e.w(d, "try:")
    e.block(n.get("children", []), d + 1)
    branches = n.get("branches", []) or []
    if not branches:
        e.w(d, "finally:")
        e.w(d + 1, "pass")
    for b in branches:
        bc = (b.get("commandName") or "").lower()
        if bc == "catch":
            exc = (aval(b, "exceptionType") or {}).get("exceptionName", "BotException")
            e.w(d, f"except Exception as _err:  # A360 {exc}")
            for name, var in (("lineNumber", attrs(b).get("lineNumber")), ("message", attrs(b).get("exceptionMessage"))):
                if var and (var.get("value") or {}).get("type") == "VARIABLE":
                    tgt = pyname(var["value"]["variableName"])
                    e.w(d + 1, f"{tgt} = {'getattr(_err, \"__traceback__\", None) and _err.__traceback__.tb_lineno' if name == 'lineNumber' else 'str(_err)'}")
            e.block(b.get("children", []), d + 1)
        elif bc == "finally":
            e.w(d, "finally:")
            e.block(b.get("children", []), d + 1)
        else:
            raise ValueError(f"ErrorHandler 분기 미대응: {bc}")


@handles("ErrorHandler", "throw")
def _throw(e: Emitter, n: Node, d: int) -> None:
    e.imports.add("BusinessError")
    e.w(d, f"raise BusinessError({e.v(n, 'exceptionMessage', repr('A360 Throw'))})")


@handles("Loop", "loop.commands.start", "loop")
def _loop(e: Emitter, n: Node, d: int) -> None:
    it = aval(n, "iterator") or {}
    name = (it.get("iteratorName") or "").lower()
    sub = sub_attrs(attrs(n).get("iterator", {}))
    if name in ("times", "ntimes"):
        e.w(d, f"for _ in range(int({e.x.value(sub.get('times'))})):")
    elif name in ("listiterator", "list"):
        tgt = pyname((sub.get("variable") or {}).get("variableName", "item")) if sub.get("variable") else "item"
        e.w(d, f"for {tgt} in {e.x.value(sub.get('list'))}:")
    elif name == "while" or (aval(n, "condition") is not None):
        c = attrs(n).get("condition")
        e.w(d, f"while {e.cond(c) if c else 'False'}:")
    else:
        raise ValueError(f"Loop 반복자 미대응: {name or '?'}")
    e.block(n.get("children", []), d + 1)


@handles("Loop", "continue")
def _continue(e: Emitter, n: Node, d: int) -> None:
    e.w(d, "continue")


@handles("Loop", "break")
def _break(e: Emitter, n: Node, d: int) -> None:
    e.w(d, "break")


@handles("Delay", "delay")
def _delay(e: Emitter, n: Node, d: int) -> None:
    e.imports.add("compat")
    e.w(d, f"compat.delay({e.v(n, 'delayTime', '1')}, {e.v(n, 'timeUnit', repr('SECONDS'))})")


@handles("MessageBox", "messageBox")
def _msg(e: Emitter, n: Node, d: int) -> None:
    e.imports.add("compat")
    e.w(d, f"compat.message_box({e.v(n, 'title', repr(''))}, {e.v(n, 'content', repr(''))})")


# ====================================================================
# 변수 / 문자열 / 숫자 / 리스트 / 날짜
# ====================================================================
@handles("String", "assign")
def _s_assign(e: Emitter, n: Node, d: int) -> None:
    e.assign(d, n, e.v(n, "sourceString", "''"))


@handles("String", "split")
def _s_split(e: Emitter, n: Node, d: int) -> None:
    e.assign(d, n, f"{e.v(n, 'sourceString')}.split({e.v(n, 'delimiter')})")


@handles("String", "trim")
def _s_trim(e: Emitter, n: Node, d: int) -> None:
    e.assign(d, n, f"{e.v(n, 'sourceString')}.strip()")


@handles("String", "replace")
def _s_replace(e: Emitter, n: Node, d: int) -> None:
    e.assign(d, n, f"{e.v(n, 'sourceString')}.replace({e.v(n, 'findString')}, {e.v(n, 'replaceWith', repr(''))})")


@handles("String", "uppercase")
def _s_upper(e: Emitter, n: Node, d: int) -> None:
    e.assign(d, n, f"{e.v(n, 'sourceString')}.upper()")


@handles("String", "lowercase")
def _s_lower(e: Emitter, n: Node, d: int) -> None:
    e.assign(d, n, f"{e.v(n, 'sourceString')}.lower()")


@handles("Boolean", "assign")
def _b_assign(e: Emitter, n: Node, d: int) -> None:
    src = (aval(n, "source") or {}).get("string", "constant")
    if src == "constant":
        e.assign(d, n, repr(((aval(n, "userDefined") or {}).get("string", "false")).lower() == "true"))
    else:
        e.assign(d, n, f"bool({e.v(n, 'variable')})")


@handles("Number", "assign", "assignToNumber")
def _n_assign(e: Emitter, n: Node, d: int) -> None:
    e.imports.add("compat")
    e.assign(d, n, e.v(n, "input", e.v(n, "sourceNumber", "0")))


@handles("Number", "toString")
def _n_tostr(e: Emitter, n: Node, d: int) -> None:
    digits = aval(n, "numFormatDigits")
    nd = e.x.value(digits) if digits else "0"
    e.assign(d, n, f"f'{{{e.v(n, 'input')}:.{{int({nd})}}f}}'")


@handles("Number", "increment")
def _n_inc(e: Emitter, n: Node, d: int) -> None:
    e.assign(d, n, f"{e.v(n, 'number')} + {e.v(n, 'incrementValue', '1')}")


@handles("List", "listSize")
def _l_size(e: Emitter, n: Node, d: int) -> None:
    e.assign(d, n, f"len({e.v(n, 'sourceList')})")


@handles("List", "get")
def _l_get(e: Emitter, n: Node, d: int) -> None:
    e.assign(d, n, f"{e.v(n, 'sourceList')}[int({e.v(n, 'itemPositionNumber')})]")


@handles("List", "add")
def _l_add(e: Emitter, n: Node, d: int) -> None:
    e.w(d, f"{e.v(n, 'sourceList')}.append({e.v(n, 'item', e.v(n, 'value'))})")


@handles("Dictionary", "put")
def _d_put(e: Emitter, n: Node, d: int) -> None:
    e.w(d, f"{e.v(n, 'sourceDictionary')}[{e.v(n, 'key')}] = {e.v(n, 'value')}")


@handles("Datetime", "toString")
def _dt_tostr(e: Emitter, n: Node, d: int) -> None:
    pat = (aval(n, "preBuiltPattern") or {}).get("string", "")
    fmt = {"ISO_LOCAL_DATE": "%Y-%m-%d", "ISO_LOCAL_TIME": "%H:%M:%S",
           "ISO_LOCAL_DATE_TIME": "%Y-%m-%dT%H:%M:%S"}.get(pat)
    if not fmt:
        custom = (aval(n, "customFormat") or {}).get("string")
        if not custom:
            raise ValueError(f"날짜 형식 미대응: {pat}")
        fmt = (custom.replace("yyyy", "%Y").replace("MM", "%m").replace("dd", "%d")
               .replace("HH", "%H").replace("mm", "%M").replace("ss", "%S"))
    e.assign(d, n, f"{e.v(n, 'source')}.strftime({fmt!r})")


@handles("Datetime", "subtract", "add")
def _dt_add(e: Emitter, n: Node, d: int) -> None:
    unit = (aval(n, "unit") or {}).get("string", "DAYS").lower()
    sign = "-" if n.get("commandName", "").lower() == "subtract" else "+"
    if unit not in ("days", "hours", "minutes", "seconds", "weeks"):
        raise ValueError(f"날짜 단위 미대응: {unit}")
    e.imports.add("datetime")
    e.assign(d, n, f"{e.v(n, 'source')} {sign} datetime.timedelta({unit}={e.v(n, 'val')})")


# ====================================================================
# 파일 / 폴더 / 로그 / 화면
# ====================================================================
@handles("Folder", "createFolder")
def _f_mk(e: Emitter, n: Node, d: int) -> None:
    e.imports.add("compat")
    e.w(d, f"compat.file_path({e.v(n, 'folderPath')}).mkdir(parents=True, exist_ok=True)")


@handles("File", "createFile")
def _file_create(e: Emitter, n: Node, d: int) -> None:
    e.imports.add("compat")
    over = e.v(n, "isOverwrite", "False")
    e.w(d, f"_p = {e.v(n, 'filePath')}")
    e.w(d, f"if {over} or not _p.exists():")
    e.w(d + 1, "_p.parent.mkdir(parents=True, exist_ok=True)")
    e.w(d + 1, "_p.write_text('', encoding='utf-8')")


@handles("File", "delete", "deleteFiles")
def _file_del(e: Emitter, n: Node, d: int) -> None:
    if (aval(n, "isDate") or {}).get("boolean") or (aval(n, "isSize") or {}).get("boolean"):
        raise ValueError("날짜/크기 조건부 삭제는 수동 확인 필요")
    e.imports.add("compat")
    e.w(d, f"_p = {e.v(n, 'filePath')}")
    e.w(d, "for _f in _p.parent.glob(_p.name):")
    e.w(d + 1, "_f.unlink()")


@handles("LogToFile", "logToFile")
def _log(e: Emitter, n: Node, d: int) -> None:
    e.imports.add("compat")
    e.w(d, f"_p = {e.v(n, 'filePath')}")
    e.w(d, "_p.parent.mkdir(parents=True, exist_ok=True)")
    mode = (aval(n, "logOption") or {}).get("string", "APPEND")
    e.w(d, f"with _p.open({'a' if mode.upper().startswith('APPEND') else 'w'!r}, encoding='utf-8') as _fh:")
    e.w(d + 1, f"_fh.write(compat.to_str({e.v(n, 'logContent', repr(''))}) + '\\n')")
    e.w(d, f"ctx.log.info('log_to_file', path=str(_p))")


@handles("Screen", "captureDesktop", "captureWindow")
def _screen(e: Emitter, n: Node, d: int) -> None:
    e.w(d, f"# 화면 캡처는 a360kit 실패 아티팩트가 대신함 (원래 경로: {json.dumps(aval(n, 'filePath'), ensure_ascii=False)[:120]})")
    e.w(d, "ctx.log.info('screen_capture_skipped')")


# ====================================================================
# JSON 패키지
# ====================================================================
@handles("Json", "StartSession")
def _json_start(e: Emitter, n: Node, d: int) -> None:
    e.imports.add("json")
    sess = (n.get("returnTo") or {}).get("sessionName")
    key = e.x.value(sess) if isinstance(sess, dict) else repr(sess)
    e.w(d, f"_json_sessions[{key}] = json.loads({e.v(n, 'data')})")


@handles("Json", "GetNodeValue")
def _json_get(e: Emitter, n: Node, d: int) -> None:
    path = (aval(n, "nodePath") or {}).get("string", "$")
    if not path.startswith("$."):
        raise ValueError(f"JSON 경로 미대응: {path}")
    keys = "".join(f"[{k!r}]" for k in path[2:].split("."))
    e.assign(d, n, f"compat.to_str(_json_sessions[{e.v(n, 'session')}]{keys})")
    e.imports.add("compat")


@handles("Json", "EndSession")
def _json_end(e: Emitter, n: Node, d: int) -> None:
    e.w(d, f"_json_sessions.pop({e.v(n, 'session')}, None)")


# ====================================================================
# 조건
# ====================================================================
_OPS = {"EQ": "==", "NOT_EQ": "!=", "NE": "!=", "LT": "<", "LTE": "<=", "LE": "<=", "GT": ">", "GTE": ">=", "GE": ">="}


@condition("Boolean", "booleanVariable")
def _c_bool(e: Emitter, a: dict) -> str:
    s = sub_attrs(a)
    op = _OPS.get((s.get("operator") or {}).get("string", "EQ"), "==")
    return f"bool({e.x.value(s.get('variable'))}) {op} {e.x.value(s.get('value'))}"


@condition("String", "stringVariable")
def _c_str(e: Emitter, a: dict) -> str:
    s = sub_attrs(a)
    op = (s.get("operator") or {}).get("string", "EQ")
    left, right = e.x.value(s.get("variable")), e.x.value(s.get("value"))
    if not (s.get("matchCase") or {}).get("boolean", True):
        left, right = f"{left}.lower()", f"{right}.lower()"
    if op in _OPS:
        return f"{left} {_OPS[op]} {right}"
    if op in ("INCLUDES", "CONTAINS"):
        return f"{right} in {left}"
    if op in ("NOT_INCLUDES", "NOT_CONTAINS"):
        return f"{right} not in {left}"
    raise ValueError(f"문자열 조건 연산자 미대응: {op}")


@condition("Number", "numberVariable", "numberCondition")
def _c_num(e: Emitter, a: dict) -> str:
    s = sub_attrs(a)
    op = _OPS.get((s.get("operator") or {}).get("string", "EQ"))
    if not op:
        raise ValueError("숫자 조건 연산자 미대응")
    e.imports.add("compat")
    return f"compat.to_number({e.x.value(s.get('variable'))}) {op} compat.to_number({e.x.value(s.get('value'))})"


@condition("Folder", "folderDoesNotExists", "folderNotExists", "folderExists")
def _c_folder(e: Emitter, a: dict) -> str:
    s = sub_attrs(a)
    e.imports.add("compat")
    neg = "not " if "not" in (a.get("value") or {}).get("conditionalName", "").lower() else ""
    return f"{neg}compat.file_path({e.x.value(s.get('folderPath'))}).is_dir()"


@condition("File", "fileDoesNotExists", "fileNotExists", "fileExists")
def _c_file(e: Emitter, a: dict) -> str:
    s = sub_attrs(a)
    e.imports.add("compat")
    neg = "not " if "not" in (a.get("value") or {}).get("conditionalName", "").lower() else ""
    return f"{neg}compat.file_path({e.x.value(s.get('filePath') or s.get('sourceFilePath'))}).is_file()"


# 웹/Recorder 규칙은 web.py에 있다
from . import web  # noqa: E402,F401
