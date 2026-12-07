"""A360 값(attribute value)과 $변수$ 표현식을 Python 식으로 바꾼다."""
from __future__ import annotations

import keyword
import re
from typing import Any

TOKEN = re.compile(r"\$([^$]+)\$")
_IDENT_BAD = re.compile(r"\W", re.UNICODE)


def pyname(name: str) -> str:
    n = _IDENT_BAD.sub("_", name.strip())
    if not n or n[0].isdigit():
        n = "v_" + n
    if keyword.iskeyword(n):
        n += "_"
    return n


class ExprError(ValueError):
    pass


class Expr:
    """표현식 변환기. 사용된 변수와 경고를 모은다."""

    def __init__(self, var_types: dict[str, str]):
        self.var_types = var_types
        self.warnings: list[str] = []

    # ---- $토큰$ 하나 -------------------------------------------------
    def token(self, tok: str) -> str:
        tok = tok.strip()
        if tok.lower().startswith("system:"):
            return f"compat.sysvar({tok.split(':', 1)[1]!r})"
        # 변환 함수: $sVar.String:toNumber$, $nVar.Number:toString$
        m = re.match(r"^(.+?)\.(\w+):(\w+)$", tok)
        if m:
            base, _pkg, fn = m.groups()
            inner = self.token(base)
            if fn.lower() == "tonumber":
                return f"compat.to_number({inner})"
            if fn.lower() in ("tostring", "string"):
                return f"compat.to_str({inner})"
            if fn.lower() == "length":
                return f"len({inner})"
            self.warnings.append(f"변환 함수 미대응: {tok}")
            return f"{inner}  # TODO: {fn}"
        # 딕셔너리 $d{key}$ / 리스트 $l[0]$ / 레코드 $r[1]$
        m = re.match(r"^([^{\[]+)((?:\{[^}]*\}|\[[^\]]*\])+)$", tok)
        if m:
            base, rest = m.groups()
            out = pyname(base)
            for part in re.findall(r"\{[^}]*\}|\[[^\]]*\]", rest):
                key = part[1:-1]
                if part[0] == "{":
                    out += f"[{self.token(key[1:-1]) if TOKEN.fullmatch(key) else repr(key)}]"
                else:
                    idx = self.token(key[1:-1]) if TOKEN.fullmatch(key) else key
                    out += f"[int({idx})]" if not idx.isdigit() else f"[{idx}]"
            return out
        return pyname(tok)

    # ---- 문자열 템플릿 -------------------------------------------------
    def string_template(self, s: str) -> str:
        parts = TOKEN.split(s)  # 짝수 = 리터럴, 홀수 = 토큰
        if len(parts) == 3 and parts[0] == "" and parts[2] == "":
            return self._as_str(parts[1])
        if len(parts) == 1:
            return repr(s)
        out = []
        for i, p in enumerate(parts):
            if i % 2 == 0:
                out.append(p.replace("\\", "\\\\").replace("{", "{{").replace("}", "}}")
                           .replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r"))
            else:
                out.append("{" + self._as_str(p) + "}")
        return 'f"' + "".join(out) + '"'

    def _as_str(self, tok: str) -> str:
        e = self.token(tok)
        t = self.var_types.get(tok.strip(), "")
        return e if t == "STRING" else f"compat.to_str({e})"

    def number_expr(self, s: str) -> str:
        s = s.strip()
        if not TOKEN.search(s):
            return s if re.fullmatch(r"-?\d+(\.\d+)?", s) else f"compat.to_number({s!r})"
        def rep(m: re.Match) -> str:
            tok = m.group(1)
            e = self.token(tok)
            if self.var_types.get(tok.strip()) == "NUMBER" or e.startswith(("compat.to_number(", "len(")):
                return e
            return f"compat.to_number({e})"
        return TOKEN.sub(rep, s)

    # ---- attribute value -> python 식 ----------------------------------
    def value(self, v: dict[str, Any] | None) -> str:
        if v is None:
            return "None"
        t = v.get("type")
        if t == "VARIABLE":
            return pyname(v["variableName"])
        if t == "CREDENTIAL":
            c = v.get("credential", {})
            return f"ctx.secret({c.get('name', '')!r})[{c.get('attributeName', '')!r}]"
        if "expression" in v:
            ex = v["expression"]
            if t == "NUMBER":
                return self.number_expr(ex)
            if t == "BOOLEAN":
                inner = TOKEN.fullmatch(ex.strip())
                return f"bool({self.token(inner.group(1))})" if inner else repr(ex.lower() == "true")
            if t == "FILE":
                return f"compat.file_path({self.string_template(ex)})"
            if t in ("DATETIME", "LIST", "DICTIONARY", "ANY"):
                inner = TOKEN.fullmatch(ex.strip())
                return self.token(inner.group(1)) if inner else self.string_template(ex)
            return self.string_template(ex)
        if t == "STRING":
            return repr(v.get("string", ""))
        if t == "NUMBER":
            n = str(v.get("number", "0"))
            return n if re.fullmatch(r"-?\d+(\.\d+)?", n) else f"compat.to_number({n!r})"
        if t == "BOOLEAN":
            return repr(bool(v.get("boolean")))
        if t == "FILE":
            return f"compat.file_path({v.get('string', '')!r})"
        if t == "LIST":
            return "[" + ", ".join(self.value(x) for x in v.get("list", [])) + "]"
        if t == "DICTIONARY":
            items = v.get("dictionary", [])
            return "{" + ", ".join(f"{it.get('key')!r}: {self.value(it.get('value'))}" for it in items) + "}"
        if t == "SESSION":
            sn = v.get("sessionName")
            return self.value(sn) if isinstance(sn, dict) else repr(sn)
        self.warnings.append(f"값 타입 미대응: {t}")
        return f"None  # TODO: {t}"
