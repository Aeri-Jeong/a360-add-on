"""과제 설명서(과제_설명서.md)를 만든다: 과제를 넘겨받는 사람이 코드를 읽지 않고도 무엇을 하는 과제인지 알게.

언제 쓰는 과제인지, 실행할 때 필요한 것, 단계별로 하는 일, 문제가 생기면 어떻게 되는지, 성공 기준을 쉬운 말로 적는다.
실행할 때 받는 값과 비밀번호는 적지 않는다 (사람이 '고정값'으로 정한 값만 코드와 같이 적힌다).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

DOC_NAME = "과제_설명서.md"
VIDEO_NAME = "TEST_영상.avi"
_OPS = {"eq": "와 같을 때", "ne": "와 다를 때", "contains": "이(가) 들어 있을 때", "ge": " 이상일 때", "le": " 이하일 때"}
_ELSE = {"skip": "이 단계만 건너뜁니다", "stop": "과제를 멈춥니다 (업무 오류)", "next": "이 건은 그만두고 다음 건으로 갑니다"}
_FAIL = {"stop": "과제를 멈춥니다", "skip": "이 단계만 건너뜁니다", "next": "이 건은 그만두고 다음 건으로 갑니다"}


def _key_text(key: str, selectors: dict[str, Any]) -> str:
    fp = (selectors.get(key) or {}).get("fingerprint") or {}
    return str(fp.get("label") or fp.get("text") or key.rsplit(".", 1)[-1]).strip()[:40]


def _cond(c: dict[str, Any], selectors: dict[str, Any]) -> str | None:
    when = c.get("when")
    if when in ("exists", "missing") and c.get("key"):
        return f"화면에 '{_key_text(c['key'], selectors)}'이(가) {'안 보일 때' if when == 'missing' else '보일 때'}"
    if when == "value" and c.get("var"):
        return f"읽은 값 '{c['var']}'이(가) '{c.get('value', '')}'{_OPS.get(c.get('op') or 'eq', _OPS['eq'])}"
    if when == "text" and str(c.get("text") or "").strip():
        return f"화면에 '{str(c['text']).strip()}' 글자가 보일 때"
    return None


def _action(a: dict[str, Any], selectors: dict[str, Any], multi: bool) -> str:
    from .guide import action_text

    src = (a.get("src") or {}).get("type")
    safe = dict(a)
    if src != "fixed":  # 만들 때 넣은 예시 값은 적지 않는다
        safe["value"], safe["label"] = None, None
    text = action_text(safe, selectors, multi)
    if a.get("do") in ("fill", "select", "upload") and text.endswith("<- ''"):
        name = (a.get("src") or {}).get("name") or (a.get("key") or "").rsplit(".", 1)[-1]
        text = text[:-2] + f"실행할 때 받는 값 ({name})"
    if a.get("critical"):
        text += "  **(되돌릴 수 없는 버튼)**"
    return text


def render_doc(b: Any, *, task_name: str, targets: list[dict[str, Any]] | None, plan: dict[str, Any] | None,
               inputs: dict[str, Any], mode: str = "record") -> str:
    from . import __version__
    from .codegen import DONE_STEP, action_groups, group_names

    plan = plan or {}
    targets = targets or []
    multi = len(targets) > 1
    names = group_names(b, targets)
    groups = action_groups(b, targets)
    by: dict[str, list[dict[str, Any]]] = {n: [] for n in names}
    for a, g in zip(b.actions, groups):
        if g is not None:
            by.setdefault(g, []).append(a)
    lp = plan.get("loop") or {}
    li = names.index(lp["from"]) if lp.get("from") in names else -1
    lj = names.index(lp["to"]) if lp.get("to") in names else li
    out = [f"# {task_name} 과제 설명서", "",
           f"A360 스튜디오({__version__})가 자동으로 만든 문서입니다. 스튜디오에서 단계나 설정을 바꾸면 다시 만들어집니다.",
           "4번 화면의 '고칠 점 적기'로 LLM이 코드를 고친 경우에는 이 문서와 코드(main.py)가 다를 수 있으니 코드를 기준으로 봅니다.", "",
           "## 무엇을 하는 과제인가", "",
           str(plan.get("about") or "").strip() or ("(설명을 적지 않았습니다. 단계 순서: " + " -> ".join(names) + ")" if names else "(단계가 없습니다)"), ""]
    if targets:
        out += ["## 쓰는 사이트와 프로그램", ""]
        out += [f"- {t['name']}: " + ("사이트 " + str(t.get("url") or "") if t.get("kind") == "web" else "프로그램 " + str(t.get("path") or ""))
                for t in targets]
        out.append("")
    out += ["## 실행할 때 필요한 것", ""]
    need: list[str] = []
    for k in inputs:
        where = next((_action(a, b.selectors, multi).split(" <-")[0] for a in b.actions if a.get("do") in ("fill", "select", "upload")
                      and ((a.get("src") or {}).get("name") == k or (a.get("key") or "").rsplit(".", 1)[-1] == k)), "")
        if k == (lp.get("input") or "excel_path") and lp:
            need.append(f"- 입력 값 `{k}`: 반복에 쓸 엑셀 또는 CSV 파일 경로 (파일 이름에 *를 쓰면 가장 최근 파일)")
        else:
            need.append(f"- 입력 값 `{k}`" + (f": {where}" if where else ""))
    secret = list(dict.fromkeys(a.get("target") or "SYSTEM" for a in b.actions if a.get("secret")))
    need += [f"- 로그인 계정 `{n}`: A360 Credential Vault에서 넘겨줍니다 (이 폴더에는 저장하지 않습니다)" for n in secret]
    out += need or ["- 따로 넣을 값이 없습니다."]
    out += ["", "## 단계별로 하는 일", ""]
    for i, n in enumerate(names):
        out.append(f"### {i + 1}. {n}")
        out += [f"- {_action(a, b.selectors, multi)}" for a in by.get(n, [])]
        c = _cond((plan.get("conds") or {}).get(n) or {}, b.selectors)
        if c:
            out.append(f"- 언제 진행하나: {c}만 합니다. 아니면 {_ELSE.get(((plan.get('conds') or {}).get(n) or {}).get('else') or 'skip')}.")
        if li >= 0 and li <= i <= lj:
            out.append(f"- 반복: 엑셀 줄마다 '{names[li]}'부터 '{names[lj]}'까지 되풀이합니다" + (f" (한 번에 최대 {lp['max']}건)." if lp.get("max") else "."))
        e = (plan.get("errors") or {}).get(n) or {}
        out.append(f"- 문제가 생기면: " + (f"{e['retries']}번 다시 해 보고, 그래도 안 되면 " if e.get("retries") else "")
                   + _FAIL.get(e.get("action") or "stop", _FAIL["stop"]) + ".")
        out.append("")
    out += ["## 끝났는지 확인 (성공 기준)", ""]
    d = _cond(plan.get("done") or {}, b.selectors)
    out += [f"맨 끝에서 {d}만 성공으로 끝냅니다. 아니면 '{DONE_STEP}' 단계에서 실패로 멈춥니다." if d
            else "따로 정하지 않았습니다. 모든 단계가 오류 없이 끝나면 성공입니다.", ""]
    reads = list(dict.fromkeys(a["var"] for a in b.actions if a.get("do") == "read" and a.get("var")))
    gives = [f"- 읽은 값 `{v}`" for v in reads]
    if any(a.get("download") is not None for a in b.actions):
        gives.append("- 내려받은 파일의 경로 `내려받은_파일`")
    if li >= 0:
        gives.append("- 처리한 줄 수 `줄_수`, 건너뛴 줄 번호 `건너뛴_줄`(있을 때)")
    out += ["## 결과로 돌려주는 값", ""] + (gives or ["- 상태(done)만 돌려줍니다."])
    out += ["", "## 이 폴더의 파일", "",
            "- `main.py`: 과제 코드", "- `selectors.json`: 화면 요소를 찾는 정보", "- `input.sample.json`: 입력 값 예시",
            f"- `{VIDEO_NAME}`: TEST 실행이 끝까지 성공했을 때의 브라우저 화면 영상 (성공한 적이 없거나 그 뒤 TEST가 실패하면 없습니다)", ""]
    return "\n".join(out)


def write_doc(b: Any, out_dir: Path, **kw: Any) -> Path:
    path = Path(out_dir) / DOC_NAME
    path.write_text(render_doc(b, **kw), encoding="utf-8")
    return path
