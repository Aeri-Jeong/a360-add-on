"""배포 전 규정 검수. CI와 로컬에서 같은 명령으로 돈다.

    python regulation/check.py [--policy regulation/policy.yaml] [--root .] [--json report.json]

종료 코드: 0 통과(경고만 있음), 1 차단 위반 있음
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlparse

try:
    import yaml  # PyYAML
except ImportError:  # pragma: no cover
    sys.exit("PyYAML이 필요합니다: pip install pyyaml")

SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "regulation", "tests", ".github"}
SECRET_NAME = re.compile(r"(pass(word|wd)?|pwd|secret|token|api[_-]?key|credential)", re.I)
SECRET_VALUE = re.compile(r"(ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{20,}\.)")
URL = re.compile(r"https?://[^\s'\"<>]+")


@dataclass
class Finding:
    rule: str
    severity: str
    file: str
    line: int
    message: str


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _host_allowed(host: str, allowed: list[str]) -> bool:
    """허용 주소 표기: aeri.net (그 도메인과 하위 도메인 전부), *.aeri.net (하위 도메인 전부와 aeri.net),
    erp-*.aeri.net 처럼 * 를 섞은 표기, 10.20.*.* 같은 IP 표기."""
    import fnmatch

    host = host.lower().split(":")[0]
    for a in allowed:
        a = str(a).strip().lower()
        if not a:
            continue
        if "*" in a or "?" in a:
            if fnmatch.fnmatchcase(host, a) or (a.startswith("*.") and host == a[2:]):
                return True
        elif host == a or host.endswith("." + a):
            return True
    return False


def _extra_hosts(policy_path: Path) -> list[str]:
    """policy.yaml 옆의 allowed_hosts.txt (한 줄에 하나, # 뒤는 설명). 도메인 목록만 따로 관리할 때 쓴다."""
    p = Path(policy_path).with_name("allowed_hosts.txt")
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [ln.split("#")[0].strip() for ln in lines if ln.split("#")[0].strip()]


def check_python(path: Path, rel: str, pol: dict, out: list[Finding]) -> ast.Module | None:
    src = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(src, filename=rel)
    except SyntaxError as e:
        out.append(Finding("syntax", "block", rel, e.lineno or 0, f"문법 오류: {e.msg}"))
        return None
    fi, fc = pol.get("forbidden_imports", {}), pol.get("forbidden_calls", {})
    hosts, secrets = pol.get("allowed_hosts", {}), pol.get("hardcoded_secrets")
    banned_mod = set(fi.get("modules", []))
    banned_call = set(fc.get("calls", []))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)) and banned_mod:
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for n in names:
                if n.split(".")[0] in banned_mod:
                    out.append(Finding("forbidden_imports", fi.get("severity", "block"), rel, node.lineno, f"금지 모듈 import: {n}"))
        elif isinstance(node, ast.Call):
            name = _dotted(node.func)
            if name in banned_call:
                out.append(Finding("forbidden_calls", fc.get("severity", "block"), rel, node.lineno, f"금지 함수 호출: {name}()"))
            if fc.get("shell_true_forbidden") and name.startswith("subprocess."):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        out.append(Finding("forbidden_calls", fc.get("severity", "block"), rel, node.lineno, "subprocess shell=True 금지"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if hosts:
                for url in URL.findall(node.value):
                    h = urlparse(url).hostname or ""
                    if not _host_allowed(h, hosts.get("hosts", [])):
                        out.append(Finding("allowed_hosts", hosts.get("severity", "block"), rel, node.lineno, f"허용되지 않은 호스트: {h}"))
            if secrets and SECRET_VALUE.search(node.value):
                out.append(Finding("hardcoded_secrets", secrets.get("severity", "block"), rel, node.lineno, "토큰/키로 보이는 문자열"))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and secrets:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            val = node.value
            if isinstance(val, ast.Constant) and isinstance(val.value, str) and len(val.value) >= 4:
                for t in targets:
                    if SECRET_NAME.search(_dotted(t) or ""):
                        out.append(Finding("hardcoded_secrets", secrets.get("severity", "block"), rel, node.lineno,
                                           f"'{_dotted(t)}'에 문자열 직접 대입. ctx.secret()을 쓰세요"))
        elif isinstance(node, ast.keyword) and secrets and node.arg and SECRET_NAME.search(node.arg):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) and len(node.value.value) >= 4:
                out.append(Finding("hardcoded_secrets", secrets.get("severity", "block"), rel, node.value.lineno,
                                   f"인자 '{node.arg}'에 문자열 직접 전달. ctx.secret()을 쓰세요"))
    lim = pol.get("limits", {})
    n = src.count("\n") + 1
    if lim.get("max_file_lines") and n > lim["max_file_lines"]:
        out.append(Finding("limits", lim.get("severity", "warn"), rel, 1, f"파일이 {n}줄입니다 (권장 {lim['max_file_lines']} 이하)"))
    return tree


def check_contract(root: Path, trees: dict[str, ast.Module], pol: dict, out: list[Finding]) -> None:
    c = pol.get("contract")
    if not c:
        return
    sev, entry = c.get("severity", "block"), c.get("entry", "main.py")
    tree = trees.get(entry)
    if tree is None:
        out.append(Finding("contract", sev, entry, 0, "진입 스크립트가 없거나 파싱할 수 없습니다"))
        return
    tasks = [f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)
             and any(_dotted(d) in ("task", "a360kit.task") for d in f.decorator_list)]
    if c.get("require_single_task") and len(tasks) != 1:
        out.append(Finding("contract", sev, entry, 0, f"@task 함수는 1개여야 합니다 (현재 {len(tasks)}개)"))
    if c.get("require_steps"):
        uses_step = any(isinstance(n, ast.Call) and _dotted(n.func) in ("step", "a360kit.step")
                        for t in trees.values() for n in ast.walk(t))
        if not uses_step:
            out.append(Finding("contract", sev, entry, 0, "step()을 하나도 쓰지 않았습니다. 실패 위치 추적을 위해 단계를 나누세요"))


_ACTIONS = {"click", "select_option", "select", "keys"}  # 다른 화면으로 넘어가게 할 수 있는 조작


def check_screen_checks(trees: dict[str, ast.Module], pol: dict, out: list[Finding]) -> None:
    """화면을 바꿀 수 있는 조작(클릭, 선택) 뒤에 '기대한 화면인가' 확인(.expect)이 있는지 본다.

    같은 단계나 바로 다음 단계에 .expect()가 없으면 알린다. 잘못 고른 화면으로 몇 줄 더 진행하다가
    엉뚱한 곳에서 오류가 나는 것을 줄이려는 규칙이다. 실행 시점에 LLM을 쓰지 않는 일반 코드 검사다.
    """
    r = pol.get("screen_checks")
    if not r:
        return
    sev = r.get("severity", "warn")
    for rel, tree in trees.items():
        steps = sorted((n for n in ast.walk(tree) if isinstance(n, ast.With) and any(
            isinstance(it.context_expr, ast.Call) and _dotted(it.context_expr.func) in ("step", "a360kit.step")
            for it in n.items)), key=lambda n: n.lineno)

        def calls(node: ast.AST) -> set[str]:
            return {n.func.attr for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}

        info = [calls(st) for st in steps]
        for i, st in enumerate(steps):
            if not (info[i] & _ACTIONS):
                continue
            nxt = info[i + 1] if i + 1 < len(steps) else set()
            if "expect" not in info[i] and "expect" not in nxt:
                name = st.items[0].context_expr.args[0].value if st.items[0].context_expr.args and isinstance(
                    st.items[0].context_expr.args[0], ast.Constant) else "?"
                out.append(Finding("screen_checks", sev, rel, st.lineno,
                                   f"'{name}' 단계에 클릭·선택이 있지만 이 단계나 다음 단계에 화면 확인(.expect)이 없습니다"))


def check_lock(root: Path, pol: dict, out: list[Finding]) -> None:
    d = pol.get("dependencies")
    if not d:
        return
    sev, lock = d.get("severity", "block"), root / "requirements.lock"
    if not lock.is_file():
        out.append(Finding("dependencies", sev, "requirements.lock", 0, "requirements.lock이 없습니다"))
        return
    allowed = {p.lower() for p in d.get("allowed_packages", [])}
    for i, raw in enumerate(lock.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#")[0].strip()
        if not line or line.startswith(("--hash", "-")):
            continue
        m = re.match(r"^([A-Za-z0-9_.\-]+)(\[[^\]]*\])?\s*(==\s*[\w.\-+]+)?", line)
        name = (m.group(1) if m else line).lower().replace("_", "-")
        if d.get("require_pinned") and not (m and m.group(3)):
            out.append(Finding("dependencies", sev, "requirements.lock", i, f"버전 고정 필요: {line}"))
        if allowed and name not in allowed:
            out.append(Finding("dependencies", sev, "requirements.lock", i, f"허용 목록 밖 패키지: {name}"))


def run(root: Path, policy: Path) -> list[Finding]:
    pol = yaml.safe_load(policy.read_text(encoding="utf-8")) or {}
    extra = _extra_hosts(policy)
    if extra and isinstance(pol.get("allowed_hosts"), dict):
        pol["allowed_hosts"]["hosts"] = list(pol["allowed_hosts"].get("hosts") or []) + extra
    out: list[Finding] = []
    trees: dict[str, ast.Module] = {}
    for p in sorted(root.rglob("*.py")):
        if SKIP_DIRS & set(p.relative_to(root).parts):
            continue
        rel = p.relative_to(root).as_posix()
        t = check_python(p, rel, pol, out)
        if t is not None:
            trees[rel] = t
    check_contract(root, trees, pol, out)
    check_screen_checks(trees, pol, out)
    check_lock(root, pol, out)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".", type=Path)
    ap.add_argument("--policy", default=None, type=Path)
    ap.add_argument("--json", dest="json_out", type=Path)
    a = ap.parse_args(argv)
    policy = a.policy or a.root / "regulation" / "policy.yaml"
    findings = run(a.root, policy)
    blocks = [f for f in findings if f.severity == "block"]
    for f in findings:
        print(f"[{f.severity.upper()}] {f.rule} {f.file}:{f.line} {f.message}")
    print(f"\n규정 검수: 차단 {len(blocks)}건, 경고 {len(findings) - len(blocks)}건 -> {'실패' if blocks else '통과'}")
    if a.json_out:
        a.json_out.write_text(json.dumps([asdict(f) for f in findings], ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if blocks else 0


if __name__ == "__main__":
    sys.exit(main())
