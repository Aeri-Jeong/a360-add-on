"""사내 A360 패키지 정보(목록, 버전, jar)를 변환기와 맞춰 보는 도구.

    python -m a360convert.packages catalog <jar 폴더> [<jar 폴더> ...] -o catalog.json
    python -m a360convert.packages check --catalog catalog.json --list packages.csv -o 결과폴더

catalog: jar 안의 패키지 설명 JSON(보통 package.json)에서 명령, 조건, 반복자와 각 속성 이름·타입을 뽑는다.
check:   변환기가 아는 (패키지, 명령)과 비교해 지원/미지원, 이름 불일치, 변환기가 읽는 속성 이름이
         사내 버전에 없는 경우를 찾는다. 결과는 coverage.json(자세히, 사내 보관)과 summary.md(숫자 요약).
아무것도 고치지 않는다. 사내에서만 돌리는 도구다.
"""
from __future__ import annotations

import argparse
import ast
import csv
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

PY_SCRIPT_MIN = (2, 17, 1)  # README v.29 점검 목록의 Python Script 기준
BOT_AGENT = "21.250"        # 사내 Runner의 Bot Agent 버전 (2026-12 확인)


# ====================================================================
# 1. jar -> 카탈로그
# ====================================================================
def _attr_names(obj: Any, out: dict[str, str]) -> None:
    """attributes 목록을 깊이와 상관없이 모두 모은다 (하위 옵션 속성 포함)."""
    if isinstance(obj, dict):
        for a in obj.get("attributes", []) or []:
            if isinstance(a, dict) and a.get("name"):
                out.setdefault(str(a["name"]), str(a.get("type", "")))
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _attr_names(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _attr_names(v, out)


def _items(desc: dict, key: str) -> list[dict]:
    res = []
    for c in desc.get(key, []) or []:
        if isinstance(c, dict) and c.get("name"):
            attrs: dict[str, str] = {}
            _attr_names(c, attrs)
            item = {"name": str(c["name"]), "label": str(c.get("label", "")),
                    "attributes": dict(sorted(attrs.items()))}
            if c.get("minimumBotAgentVersion"):
                item["min_bot_agent"] = str(c["minimumBotAgentVersion"])
            res.append(item)
    return res


def read_jar(jar: Path) -> dict[str, Any]:
    """jar 하나를 읽어 카탈로그 항목을 돌려준다. 설명 JSON을 못 찾으면 error에 이유를 남긴다."""
    entry: dict[str, Any] = {"jar": jar.name}
    try:
        zf = zipfile.ZipFile(jar)
    except zipfile.BadZipFile:
        entry["error"] = "jar(zip) 파일이 아님"
        return entry
    with zf:
        jsons = [n for n in zf.namelist() if n.lower().endswith(".json")]
        # package.json을 먼저, 그다음 루트에 가까운 순서
        jsons.sort(key=lambda n: (Path(n).name.lower() != "package.json", n.count("/"), n))
        for name in jsons:
            try:
                desc = json.loads(zf.read(name).decode("utf-8-sig"))
            except Exception:
                continue
            if isinstance(desc, dict) and isinstance(desc.get("commands"), list):
                entry.update({
                    "source": name,
                    "name": str(desc.get("name", "")),
                    "label": str(desc.get("label", "")),
                    "version": str(desc.get("packageVersion") or desc.get("version") or ""),
                    "commands": _items(desc, "commands"),
                    "conditionals": _items(desc, "conditionals"),
                    "iterators": _items(desc, "iterators"),
                    "top_level_keys": sorted(desc.keys()),
                })
                return entry
        entry["error"] = "commands 목록이 있는 JSON을 찾지 못함"
        entry["json_files"] = jsons[:30]
    return entry


def build_catalog(*jar_dirs: Path) -> dict[str, Any]:
    jars = sorted({p for d in jar_dirs for p in d.rglob("*.jar")})
    return {"jar_dir_files": len(jars), "packages": [read_jar(j) for j in jars]}


# ====================================================================
# 2. 변환기 규칙에서 (패키지, 명령)과 읽는 속성 이름을 뽑는다
# ====================================================================
def _const(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _deco_keys(fn: ast.FunctionDef, consts: dict[str, str]) -> list[tuple[str, str, str]]:
    keys = []
    for dec in fn.decorator_list:
        if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Name) and dec.func.id in ("handles", "condition"):
            args = [(_const(a) or consts.get(a.id, "") if isinstance(a, ast.Name) else _const(a)) or "" for a in dec.args]
            kind = "command" if dec.func.id == "handles" else "conditional"
            keys += [(kind, args[0], c) for c in args[1:] if c]
    return keys


def _attr_groups(fn: ast.FunctionDef, kind: str) -> list[list[str]]:
    """함수가 읽는 속성 이름. e.v(n,'a', e.v(n,'b')) 처럼 대안이 있으면 한 묶음으로 본다."""
    groups: list[list[str]] = []
    seen: set[int] = set()

    def names_in(call: ast.Call) -> list[str]:
        found = []
        for sub in ast.walk(call):
            if isinstance(sub, ast.Call):
                seen.add(id(sub))
                f = sub.func
                fname = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
                if fname in ("v", "aval") and len(sub.args) >= 2 and _const(sub.args[1]):
                    found.append(_const(sub.args[1]))
        return found

    for node in ast.walk(fn):
        if not isinstance(node, ast.Call) or id(node) in seen:
            continue
        f = node.func
        fname = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
        if fname in ("v", "aval") and len(node.args) >= 2 and _const(node.args[1]):
            g = names_in(node)
            if g:
                groups.append(g)
        elif fname == "get" and isinstance(f, ast.Attribute) and node.args and _const(node.args[0]):
            recv = f.value
            if isinstance(recv, ast.Call) and isinstance(recv.func, ast.Name) and recv.func.id == "attrs":
                groups.append([_const(node.args[0])])
            elif kind == "conditional" and isinstance(recv, ast.Name) and recv.id == "s":
                groups.append([_const(node.args[0])])
        elif fname == "_selector":
            kw = {k.arg: _const(k.value) for k in node.keywords}
            groups.append([kw.get("type_attr") or "selectorType"])
            groups.append([kw.get("value_attr") or "selectorValue"])
        elif fname == "_session":
            groups.append(["sessionName"])
    uniq: list[list[str]] = []
    for g in groups:
        if g not in uniq:
            uniq.append(g)
    return uniq


def converter_rules(src_dir: Path | None = None) -> list[dict[str, Any]]:
    src_dir = src_dir or Path(__file__).parent
    rules = []
    for py in ("convert.py", "web.py"):
        tree = ast.parse((src_dir / py).read_text(encoding="utf-8"))
        consts = {t.id: _const(n.value) for n in tree.body if isinstance(n, ast.Assign)
                  for t in n.targets if isinstance(t, ast.Name) and _const(n.value)}
        for fn in tree.body:
            if isinstance(fn, ast.FunctionDef):
                for kind, pkg, name in _deco_keys(fn, consts):
                    rules.append({"kind": kind, "package": pkg, "name": name, "file": py,
                                  "function": fn.name, "attrs": _attr_groups(fn, kind)})
    return rules


# ====================================================================
# 3. 비교
# ====================================================================
def _ver(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", text.split("-")[0])[:3])


def read_list(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(f)]
    if rows and not {"name", "version"} <= set(rows[0]):
        raise ValueError("packages.csv 첫 줄은 name,version,in_use 여야 합니다")
    return [r for r in rows if r.get("name")]


def compare(catalog: dict[str, Any], rules: list[dict[str, Any]], listed: list[dict[str, str]] | None,
            bot_agent: str = BOT_AGENT) -> dict[str, Any]:
    pkgs = [p for p in catalog.get("packages", []) if "error" not in p]
    by_name: dict[str, list[dict]] = {}
    for p in pkgs:
        by_name.setdefault(p["name"].lower(), []).append(p)
    # 같은 패키지의 jar가 여러 버전이면 가장 높은 버전을 기준으로 본다
    best = {k: max(v, key=lambda p: _ver(p["version"])) for k, v in by_name.items()}

    rule_pkgs = sorted({r["package"] for r in rules}, key=str.lower)
    result: dict[str, Any] = {
        "jar_errors": [{k: p[k] for k in p if k in ("jar", "error", "json_files")}
                       for p in catalog.get("packages", []) if "error" in p],
        "multiple_versions": {k: sorted(p["version"] for p in v) for k, v in by_name.items() if len(v) > 1},
        "converter_packages_missing_in_catalog": [p for p in rule_pkgs if p.lower() not in best],
        "packages": [],
    }
    for key, p in sorted(best.items()):
        mine = [r for r in rules if r["package"].lower() == key]
        info: dict[str, Any] = {"name": p["name"], "version": p["version"], "jar": p["jar"]}
        for kind, field in (("command", "commands"), ("conditional", "conditionals")):
            names = {c["name"].lower(): c for c in p[field]}
            rule_names = {r["name"].lower() for r in mine if r["kind"] == kind}
            info[f"{field}_total"] = len(names)
            info[f"{field}_supported"] = sorted(c["name"] for k, c in names.items() if k in rule_names)
            info[f"{field}_unsupported"] = sorted(c["name"] for k, c in names.items() if k not in rule_names)
            info[f"{field}_rule_not_in_catalog"] = sorted(r["name"] for r in mine if r["kind"] == kind and r["name"].lower() not in names)
        # 변환기가 읽는 속성 이름이 이 버전에 없는 경우 (대안 묶음 중 하나라도 있으면 괜찮음)
        drift = []
        for r in mine:
            items = p["commands"] if r["kind"] == "command" else p["conditionals"]
            item = next((c for c in items if c["name"].lower() == r["name"].lower()), None)
            if not item:
                continue
            have = {a.lower() for a in item["attributes"]}
            for g in r["attrs"]:
                if not any(a.lower() in have for a in g):
                    drift.append({"kind": r["kind"], "name": item["name"], "missing": " 또는 ".join(g),
                                  "rule": f"{r['file']}:{r['function']}", "available": sorted(item["attributes"])})
        info["attribute_drift"] = drift
        # 사내 Bot Agent보다 높은 버전이 필요한 명령 (jar의 minimumBotAgentVersion)
        info["needs_newer_bot_agent"] = sorted(
            f"{c['name']}({c['min_bot_agent']})" for c in p["commands"]
            if c.get("min_bot_agent") and _ver(c["min_bot_agent"]) > _ver(bot_agent))
        result["packages"].append(info)

    if listed is not None:
        cat_names = set(best)
        result["listed_without_jar"] = sorted(r["name"] for r in listed if r["name"].lower() not in cat_names)
        result["jar_not_in_list"] = sorted(p["name"] for k, p in best.items() if k not in {r["name"].lower() for r in listed})
        result["version_mismatch"] = [
            {"name": r["name"], "list_version": r["version"], "jar_version": best[r["name"].lower()]["version"]}
            for r in listed if r["name"].lower() in best and r["version"]
            and _ver(r["version"]) != _ver(best[r["name"].lower()]["version"])]
        result["in_use"] = sorted(r["name"] for r in listed if r.get("in_use", "").lower() in ("y", "yes", "o", "1", "true", "예"))

    ps = best.get("python script")
    result["bot_agent"] = bot_agent
    result["python_script"] = None if not ps else {
        "version": ps["version"], "meets_min": _ver(ps["version"]) >= PY_SCRIPT_MIN,
        "min": ".".join(map(str, PY_SCRIPT_MIN)),
        "commands": {c["name"]: sorted(c["attributes"]) for c in ps["commands"]}}
    return result


def summary_md(res: dict[str, Any]) -> str:
    """전달 메모에 옮길 수 있는 숫자 요약. 패키지 이름과 버전, 개수만 쓴다."""
    L = ["# 패키지 점검 요약", ""]
    ps = res.get("python_script")
    L.append(f"- Python Script: {ps['version']} (기준 {ps['min']} 이상: {'예' if ps['meets_min'] else '아니오'})" if ps
             else "- Python Script: jar 없음")
    L.append(f"- jar 읽기 실패: {len(res['jar_errors'])}개")
    newer = sum(len(p.get("needs_newer_bot_agent", [])) for p in res["packages"])
    L.append(f"- Bot Agent {res.get('bot_agent')}보다 높은 버전이 필요한 명령: {newer}개")
    L.append(f"- 변환기가 아는 패키지 중 카탈로그에 없는 것: {', '.join(res['converter_packages_missing_in_catalog']) or '없음'}")
    if "version_mismatch" in res:
        L.append(f"- 목록과 jar 버전 불일치: {len(res['version_mismatch'])}개")
        L.append(f"- 목록에 있으나 jar 없음: {len(res['listed_without_jar'])}개")
    L += ["", "| 패키지 | 버전 | 명령 지원/전체 | 조건 지원/전체 | 속성 이름 불일치 |", "| --- | --- | --- | --- | --- |"]
    in_use = {n.lower() for n in res.get("in_use", [])}
    for p in res["packages"]:
        mark = " *" if p["name"].lower() in in_use else ""
        L.append(f"| {p['name']}{mark} | {p['version']} | {len(p['commands_supported'])}/{p['commands_total']} | "
                 f"{len(p['conditionals_supported'])}/{p['conditionals_total']} | {len(p['attribute_drift'])} |")
    if in_use:
        L += ["", "`*` 사내 bot이 실제로 쓰는 패키지"]
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="a360convert.packages")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("catalog", help="jar 폴더(여러 개 가능) -> catalog.json")
    c.add_argument("jar_dirs", type=Path, nargs="+")
    c.add_argument("-o", "--out", type=Path, default=Path("catalog.json"))
    k = sub.add_parser("check", help="catalog.json과 변환기 비교")
    k.add_argument("--catalog", type=Path, required=True)
    k.add_argument("--list", type=Path, help="Control Room 패키지 목록 CSV (name,version,in_use)")
    k.add_argument("-o", "--out", type=Path, default=Path("package-check"))
    k.add_argument("--bot-agent", default=BOT_AGENT, help=f"사내 Bot Agent 버전 (기본 {BOT_AGENT})")
    a = ap.parse_args(argv)

    if a.cmd == "catalog":
        missing = [str(d) for d in a.jar_dirs if not d.is_dir()]
        if missing:
            print(f"폴더가 없습니다: {', '.join(missing)}")
            return 2
        cat = build_catalog(*a.jar_dirs)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8")
        ok = [p for p in cat["packages"] if "error" not in p]
        print(json.dumps({"jar_files": cat["jar_dir_files"], "read_ok": len(ok),
                          "read_failed_count": len(cat["packages"]) - len(ok),
                          "read_failed": [p["jar"] for p in cat["packages"] if "error" in p][:20]}, ensure_ascii=False, indent=2))
        return 0 if ok and len(ok) == cat["jar_dir_files"] else 1

    cat = json.loads(a.catalog.read_text(encoding="utf-8"))
    listed = read_list(a.list) if a.list else None
    res = compare(cat, converter_rules(), listed, a.bot_agent)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "coverage.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    (a.out / "summary.md").write_text(summary_md(res), encoding="utf-8")
    print(summary_md(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
