"""LLM이 시연 전체를 보고 과제 코드(main.py)를 통째로 쓰고, TEST 실행에서 실패한 단계만 고친다.

흐름
    시연 녹화(또는 말로 지시) -> 업무 설명 -> LLM 초안(분기, 반복, 예외 포함) -> 검사 -> 사람이 적용
    -> TEST 실행(단계별로 실제 실행) -> 실패하면 실패한 단계, 오류, 실패 순간 화면의 요소 목록을 LLM에 보내 고치기 -> 다시 TEST

LLM에 보내지 않는 것: 녹화 때 넣은 입력값, 고른 값, 비밀번호, 로그인 ID. 코드에도 넣지 않는다 (inputs, ctx.secret으로만 받음).
LLM 답은 그대로 쓰지 않는다: 문법, @task 규약, 셀렉터 키, 회사 규정(regulation/check.py)을 검사하고 사람이 '적용'해야 바뀐다.
"""
from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from .desk import is_win, title_of
from .recording import Builder, candidates, fingerprint

_NO_REG = "__규정 검사 못 함__"
_FILE_RE = re.compile(r"\.(xlsx?|xlsm|csv|txt|pdf|json|zip|hwpx?|docx?|pptx?|png|jpe?g|log|xml|html?)$", re.I)
KEY_RE = re.compile(r"^[A-Za-z][\w-]*\.[\w-]+\.[\w-]+$")

API_GUIDE = """a360kit 과제 코드 규칙 (반드시 지킨다)
- 맨 위: from a360kit import step, task, web, BusinessError 와 from a360kit.selectors import FileSelectorProvider, from pathlib import Path
- @task 를 붙인 def run(ctx, inputs): 함수가 정확히 1개. 결과는 dict로 return.
- 업무 단위마다 with step("이름"): 블록. 실패하면 어느 step에서 멈췄는지 기록된다.
- selectors = FileSelectorProvider(Path(__file__).with_name("selectors.json"))
  page = web.open(ctx, START_URL, selectors=selectors)
- 화면 요소는 '셀렉터 키'로만 가리킨다 (아래 목록에 있는 키만). 직접 css/xpath를 쓰지 않는다.
  page.click(키), page.click(키, critical=True)  # 제출, 승인처럼 되돌릴 수 없는 클릭
  page.fill(키, 값), page.text(키) -> 글자, page.locate(키) -> 그 요소 하나의 Playwright Locator (select_option, check, press 등)
  page.exists(키) -> True/False  # 요소가 보이는지 (없어도 오류 없음). "결과가 없으면 ..." 같은 갈림에 쓴다
  page.expect(url="/경로", title="...", text="화면 글자", visible=키, value=(키, 값))  # 기대한 화면인지 확인. 화면이 바뀌는 조작 뒤에 넣는다
  click, fill, text, locate, expect는 요소나 화면이 나타날 때까지 기본 15초 기다린다. 조회가 오래 걸리는 화면은 timeout_ms=60000 처럼 늘린다. time.sleep은 쓰지 않는다.
  사이트가 띄우는 알림/확인 창(alert, confirm)은 자동으로 '확인'을 누른다. 따로 처리하는 코드를 쓰지 않는다.
  page.table(키) -> 그 요소가 든 표 전체 (줄마다 칸 글자의 목록). 표의 줄마다 반복하거나 합계를 낼 때 쓴다.
  page.download(키, inputs.get("save_dir")) -> 내려받은 파일 경로, page.upload(파일 선택 칸 키, 파일 경로)
  새창 = page.click_popup(키)  # 누르면 새 창이 열릴 때. 새창.click(키) 처럼 page와 같이 쓴다
  요소가 iframe 안에 있어도 키만 쓰면 된다 (셀렉터에 iframe 정보가 들어 있다).
- 화면에서 읽은 값은 values["이름"]에 담고 return {"status": "done", **values} 로 돌려준다 (지금 코드에 values가 있으면 그대로 쓴다).
- 실패하면 다시 시도하는 단계: for attempt in step.attempts("3. 조회", retries=2, on_fail="stop"): 다음 줄에 with attempt: 를 쓰고 그 안에 조작을 넣는다. on_fail은 "stop" 멈춤, "skip" 이 단계만 건너뜀, "next" 이 건은 그만두고 다음 건(반복 안에서만. 반복문 안을 try: ... except SkipItem: 으로 감싼다. from a360kit import SkipItem). 제출, 결재 단계에는 다시 시도를 걸지 않는다.
- 표에서 줄을 찾아 읽기: page.cell(키, "기준 열 제목", 찾을 값) -> 그 줄에서 키와 같은 열의 글자. 맞는 줄이 없으면 BusinessError.
- 읽은 글자를 숫자로: data.number("1,250,000원") -> 1250000.0
- 엑셀이나 CSV의 줄마다 반복: from a360kit import data 후 for n, row in enumerate(data.read_rows(inputs["excel_path"]), 1): ... row["열 제목"]. 반복 안의 step 이름에는 f"... (줄 {n})"처럼 줄 번호를 넣는다.
  page.wait_for_load_state(), page.goto(주소) 등 Playwright Page 기능도 그대로 쓸 수 있다
- 입력값은 inputs["이름"] 또는 inputs.get("이름", 기본값). 로그인 ID와 비밀번호는 ctx.secret("시스템").user / .password. 값을 코드에 적지 않는다.
- 업무상 정상적인 중단(데이터 없음 등)은 raise BusinessError("이유", code="NO_DATA").
- 반복: 셀렉터 키는 요소 하나만 가리킨다 (표의 모든 줄을 한 키로 세거나 돌 수 없다). 표의 줄마다 반복해야 하는데 맞는 키가 없으면 지어내지 말고 questions에 적는다. 조건: if 문. 예외: try/except는 꼭 필요할 때만, 삼키지 말고 다시 raise.
- import 는 a360kit, pathlib, re, datetime, time, json, math 정도만. os.system, subprocess, eval, exec 금지.
"""

API_GUIDE_DESKTOP = """a360kit 데스크톱 프로그램 과제 코드 규칙 (반드시 지킨다)
- 맨 위: from a360kit import desktop, step, task, BusinessError 와 from a360kit.selectors import FileSelectorProvider, from pathlib import Path
- @task 를 붙인 def run(ctx, inputs): 함수가 정확히 1개. 결과는 dict로 return.
- 업무 단위마다 with step("이름"): 블록. 실패하면 어느 step에서 멈췄는지 기록된다.
- selectors = FileSelectorProvider(Path(__file__).with_name("selectors.json"))
  win = desktop.attach(ctx, path=프로그램_PATH, selectors=selectors)  # 실행 파일 경로로 찾는다. 떠 있으면 붙고 없으면 실행한다
  같은 프로그램의 다른 창(대화 상자, 다음 화면 창)으로 넘어가면 win = desktop.attach(ctx, path=프로그램_PATH, title_re="^창 제목$", selectors=selectors) 로 다시 잡는다.
  다른 프로그램이나 브라우저를 쓰다가 돌아올 때는 win.front() 로 창을 앞으로 가져온다.
- 화면 요소는 '셀렉터 키'로만 가리킨다 (아래 목록에 있는 키만).
  win.click(키), win.click(키, critical=True)  # 저장, 승인처럼 되돌릴 수 없는 클릭
  win.type(키, 값)  # 입력칸에 값 넣기
  win.text(키) -> 글자
  win.locate(키) -> pywinauto 요소 (select("항목 글자"), type_keys("{ENTER}"), get_toggle_state(), item_count(), texts() 등)
  win.keys("^s")  # 창에 단축키 보내기
  win.exists(키) -> True/False  # 요소가 있는지 (없어도 오류 없음)
  win.expect(title="창 제목 일부", visible=키, value=(키, 값))  # 기대한 화면인지 확인. 창이나 화면이 바뀌는 조작 뒤에 넣는다
- 입력값은 inputs["이름"] 또는 inputs.get("이름", 기본값). 로그인 ID와 비밀번호는 ctx.secret("시스템").user / .password. 값을 코드에 적지 않는다.
- 업무상 정상적인 중단(데이터 없음 등)은 raise BusinessError("이유", code="NO_DATA").
- 조건: if 문. 예외: try/except는 꼭 필요할 때만, 삼키지 말고 다시 raise. 화면이 늦게 뜨면 time.sleep 대신 win.expect(visible=키, timeout_s=초)로 기다린다.
- import 는 a360kit, pathlib, re, datetime, time, json, math 정도만. os.system, subprocess, eval, exec 금지.
"""

ANSWER_FORMAT = """반드시 JSON 하나로만 답한다:
{"code": "main.py 전체 내용", "inputs": {"입력 이름": "무슨 값인지 한 줄 설명"}, "notes": "사람이 확인할 점 (한국어, 짧게)",
 "questions": ["업무 설명이 부족해 정하지 못한 것이 있으면 질문"], "new_selectors": {"새 셀렉터 키": 실패 화면 요소 번호}}
new_selectors는 고칠 때 실패 화면 요소 목록에서 새 요소가 필요할 때만 쓴다 (키 형식: 시스템.화면.요소)."""

SYSTEM_DRAFT = "너는 A360 RPA 업무를 Python(a360kit)으로 옮기는 개발자다. 사람이 시연한 조작 기록과 업무 설명을 보고 과제 코드 전체를 쓴다.\n" + API_GUIDE + "\n" + ANSWER_FORMAT
SYSTEM_REPAIR = "너는 A360 RPA Python(a360kit) 과제 코드를 고치는 개발자다. TEST 실행에서 실패한 단계만 고치고, 잘 된 단계는 그대로 둔다.\n" + API_GUIDE + "\n" + ANSWER_FORMAT


_ROLE_DRAFT = "너는 A360 RPA 업무를 Python(a360kit)으로 옮기는 개발자다. 사람이 시연한 조작 기록과 업무 설명을 보고 과제 코드 전체를 쓴다.\n"
_ROLE_REPAIR = "너는 A360 RPA Python(a360kit) 과제 코드를 고치는 개발자다. TEST 실행에서 실패한 단계만 고치고, 잘 된 단계는 그대로 둔다.\n"


API_GUIDE_MIXED = """여러 대상을 오가는 과제 규칙
- 이 과제는 대상 여러 개(사이트, 데스크톱 프로그램)를 오간다. 대상마다 변수 하나를 쓴다 (지금 코드의 변수 이름을 그대로 쓴다).
- 사이트가 여러 개면 첫 사이트만 web.open으로 열고, 나머지는 첫_page.new_tab(주소)로 같은 브라우저의 새 탭에 연다.
  다른 대상을 쓰다가 그 탭으로 돌아올 때는 page.bring_to_front().
- 셀렉터 키의 맨 앞 이름이 대상 이름이다. 그 대상의 변수로만 쓴다 (ERP.* 키는 ERP 사이트의 page로, SAP.* 키는 SAP 프로그램의 win으로).
- ctx.secret(대상 이름)으로 대상마다 다른 계정을 받는다.
- 한 대상에서 읽은 값을 다른 대상에 넣을 때는 Python 변수에 담아 넘긴다.
"""


def system_for(kind: str, kinds: set[str] | None = None, multi: bool = False) -> str:
    """LLM에게 주는 규칙. kind: draft(초안) | repair(고치기). kinds: 과제에 있는 대상 종류 {"web", "desktop"}."""
    kinds = kinds or {"web"}
    if kinds == {"web"} and not multi:
        return SYSTEM_DRAFT if kind == "draft" else SYSTEM_REPAIR
    guide = (API_GUIDE + "\n" if "web" in kinds else "") + (API_GUIDE_DESKTOP + "\n" if "desktop" in kinds else "")
    if len(kinds) > 1 or multi:
        guide += API_GUIDE_MIXED + "\n"
    return (_ROLE_DRAFT if kind == "draft" else _ROLE_REPAIR) + guide + ANSWER_FORMAT


# ---- 질문 만들기 ---------------------------------------------------------------------
def _element_line(key: str, sel: dict[str, Any]) -> str:
    fp = sel.get("fingerprint") or {}
    parts = [f"{k}={fp[k]!r}" for k in ("tag", "role", "label", "text", "placeholder", "name") if fp.get(k)]
    if fp.get("type") == "password":
        parts.append("비밀번호 칸")
    if fp.get("tag") == "select":
        parts = [p for p in parts if not p.startswith("text=")]
    return f"- {key}: " + ", ".join(parts)


def _action_line(i: int, a: dict[str, Any], input_names: dict[str, str]) -> str:
    """녹화된 조작 한 줄. 넣은 값은 보내지 않고 어느 입력으로 받는지만 적는다."""
    do, key = a["do"], a.get("key", "")
    s = a.get("src") or {}
    given = {"var": f"values[{s.get('name')!r}] (앞에서 읽은 값)", "row": f"row[{s.get('name')!r}] (엑셀 열)",
             "fixed": "고정값 (지금 코드에 적힌 그대로 둔다)"}.get(s.get("type"))
    if do == "fill":
        src = given or (f"ctx.secret().{a['secret']}" if a.get("secret") else f"inputs[{input_names.get(key, '?')!r}]")
        line = f"{i}. 입력 {key} <- {src}"
    elif do == "select":
        line = f"{i}. 선택 {key} <- {given or 'inputs[' + repr(input_names.get(key, '?')) + ']'} (보이는 항목 글자)"
    elif do == "read":
        line = f"{i}. 값 읽기 {key} -> values[{a.get('var')!r}]" + (" (표 전체)" if a.get("what") == "table" else "")
    elif do == "upload":
        line = f"{i}. 파일 넣기 {key} <- {given or '입력으로 받는 파일 경로'}"
    elif do == "click":
        line = f"{i}. 클릭 {key}" + (" (되돌릴 수 없는 버튼)" if a.get("critical") else "")
    elif do == "press":
        line = f"{i}. {a.get('value', 'Enter')} 키 {key}"
    elif do == "goto":
        line = f"{i}. 주소 이동 {_no_query(a.get('url') or '')}"
    elif do == "expect":
        line = f"{i}. 화면 확인 글자 {a.get('text')!r}"
    else:
        line = f"{i}. {do} {key}"
    if do == "goto" and is_win(a.get("url")):
        line = f"{i}. 창이 바뀜 -> '{title_of(a['url'])}'"
    if a.get("target"):
        line = line.replace(f"{i}. ", f"{i}. [{a['target']}] ", 1)
    if a.get("url_after"):
        nxt = a["url_after"]
        line += f" -> 다음 창 '{title_of(nxt)}'" if is_win(nxt) else f" -> 다음 화면 {_no_query(re.sub(r'^https?://[^/]+', '', nxt))}"
    if a.get("opens_popup"):
        line += " (누르면 새 창이 열림)"
    if a.get("popup"):
        line += " (새 창 안에서)"
    if a.get("download") is not None:
        line += " (파일을 내려받음)"
    if a.get("dialog"):
        line += f" (알림/확인 창이 뜸: {a['dialog']!r}, 자동으로 '확인')"
    if a.get("step"):
        line += f"   [단계: {a['step']}]"
    return line


def _no_query(url: str) -> str:
    """주소의 ?뒤(검색어 등 사람이 넣은 값이 들어갈 수 있는 부분)는 LLM에 보내지 않는다."""
    return url.split("?", 1)[0] + ("?..." if "?" in url else "")


def input_names_from_code(code: str) -> dict[str, str]:
    """생성된 main.py에서 셀렉터 키 -> 입력 이름을 읽는다 (page.fill(키, inputs['이름']))."""
    out: dict[str, str] = {}
    for m in re.finditer(r"""(?:page|win)\w*\.(?:fill|locate|type)\(\s*'([^']+)'.*?inputs\['([^']+)'\]""", code):
        out.setdefault(m.group(1), m.group(2))
    return out


def draft_prompt(description: str, b: Builder, code: str, system: str,
                 targets: list[dict[str, Any]] | None = None) -> str:
    names = input_names_from_code(code)
    lines = ["업무 설명 (사람이 쓴 것):", description.strip() or "(설명 없음. 시연한 그대로 옮기되 화면 확인을 넣는다)", ""]
    if targets and (len(targets) > 1 or targets[0]["kind"] == "desktop"):
        lines.append("대상 (이름은 셀렉터 키의 맨 앞이고 ctx.secret(이름)의 이름이다):")
        for t in targets:
            first = b.starts.get(t["name"]) or ""
            lines.append(f"- {t['name']}: 데스크톱 프로그램, 처음 창 제목 '{title_of(first)}'" if t["kind"] == "desktop"
                         else f"- {t['name']}: 사이트, 시작 주소 {t['url']}")
        lines.append("")
    else:
        lines += [f"시스템 이름: {system}  (ctx.secret({system!r}))", f"시작 주소: {b.start_url}", ""]
    lines += [
             "시연한 조작 (넣은 값은 보안상 빼고, 어느 입력으로 받을지만 적음):"]
    lines += [_action_line(i, a, names) for i, a in enumerate(b.actions, 1)]
    lines += ["", "쓸 수 있는 셀렉터 키와 요소 특징:"] + [_element_line(k, v) for k, v in b.selectors.items()]
    lines += ["", "지금 코드 (시연을 그대로 옮긴 것. 이것을 업무 설명에 맞게 완성한다):", "```python", code, "```"]
    return "\n".join(lines)


def repair_prompt(description: str, code: str, test: dict[str, Any], selectors: dict[str, Any],
                  screen: dict[str, Any] | None) -> str:
    err = test.get("error") or {}
    steps = test.get("steps") or []
    lines = ["업무 설명:", description.strip() or "(없음)", "", "TEST 실행 결과 (단계별):"]
    lines += [f"- {s['name']}: {'성공' if s.get('status') == 'success' else '실패'}" for s in steps]
    # 오류 글은 첫 줄만 보낸다 (뒤쪽의 자세한 기록에는 화면에 넣던 값이 섞일 수 있다)
    msg = (str(err.get("message") or "").splitlines() or [""])[0][:400]
    lines += ["", f"실패한 단계: {err.get('step') or '(step 밖)'}", f"오류: {err.get('type')}: {msg}"]
    tb = [ln for ln in (err.get("traceback") or "").splitlines() if "main.py" in ln][-4:]
    if tb:
        lines += ["오류 위치:"] + tb
    if screen:
        lines += ["", f"실패 순간 화면: {screen.get('title')} ({screen.get('url_path')})", "화면 요소 (번호, 종류, 이름):"]
        lines += screen.get("lines", [])[:360]
    lines += ["", "셀렉터 키:"] + [_element_line(k, v) for k, v in selectors.items()]
    lines += ["", "지금 코드:", "```python", code, "```",
              "", "실패한 단계를 고친 main.py 전체를 답한다. 셀렉터가 화면에 없어서 실패했다면 위 화면 요소 목록에서 맞는 요소를 찾아 new_selectors로 새 키를 만든다."]
    return "\n".join(lines)


# ---- 답 읽기와 검사 -------------------------------------------------------------------
def parse_code_answer(text: str) -> dict[str, Any]:
    s = (text or "").strip()
    data: dict[str, Any] | None = None
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        try:
            data = json.loads(m.group(0))
        except ValueError:
            data = None
    if data is None or not isinstance(data.get("code"), str):
        fence = re.search(r"```(?:python)?\n(.*?)```", s, re.S)  # JSON이 아니어도 코드 블록이 있으면 쓴다
        if not fence:
            raise ValueError("답에서 코드를 찾지 못했습니다")
        data = {"code": fence.group(1), "notes": "", "inputs": {}}
    data["code"] = data["code"].replace("\r\n", "\n").strip() + "\n"
    for k, default in (("inputs", {}), ("notes", ""), ("questions", []), ("new_selectors", {})):
        if not isinstance(data.get(k), type(default)):
            data[k] = default
    return data


def validate(code: str, selector_keys: set[str], task_dir: Path, system: str | list[str] | None = None
             ) -> tuple[list[str], list[str]]:
    """(막는 문제, 경고). 막는 문제가 있으면 적용하지 않는다."""
    errors: list[str] = []
    warns: list[str] = []
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"문법 오류 {exc.lineno}번째 줄: {exc.msg}"], []
    tasks = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
             and any((isinstance(d, ast.Name) and d.id == "task") or (isinstance(d, ast.Attribute) and d.attr == "task")
                     for d in n.decorator_list)]
    if len(tasks) != 1:
        errors.append(f"@task 함수가 정확히 1개여야 합니다 (지금 {len(tasks)}개)")
    if "step(" not in code:
        errors.append("with step(...) 단계가 없습니다")
    prefixes = {k.split(".")[0] for k in selector_keys} | (set([system] if isinstance(system, str) else system or []))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and KEY_RE.match(node.value):
            if _FILE_RE.search(node.value):
                continue  # ERP.report.xlsx 같은 파일 이름
            if node.value.split(".")[0] in prefixes and node.value not in selector_keys:
                errors.append(f"셀렉터 목록에 없는 키: {node.value}")
    reg = _regulation(code, task_dir)
    if reg == [_NO_REG]:
        warns.append("규정 검사를 하지 못했습니다 (이 PC에 PyYAML이 없음). 반영 전에 따로 검사해 주세요")
    else:
        errors += reg
    if ".expect(" not in code:
        warns.append("화면 확인(expect)이 하나도 없습니다")
    return list(dict.fromkeys(errors)), warns


def hosts_path() -> Path:
    """이 PC에서 관리하는 허용 주소 목록 (한 줄에 하나. *.aeri.net 처럼 * 를 쓸 수 있다)."""
    from .server import user_config_path

    return user_config_path().with_name("allowed_hosts.txt")


def read_hosts() -> list[str]:
    try:
        lines = hosts_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [ln.split("#")[0].strip() for ln in lines if ln.split("#")[0].strip()]


def sync_hosts(task_dir: Path) -> None:
    """앱에서 관리하는 허용 주소 목록을 과제 폴더의 규정 검사 폴더에 넣는다 (검사가 같이 읽는다)."""
    reg = Path(task_dir) / "regulation"
    hosts = read_hosts()
    if reg.is_dir() and hosts:
        (reg / "allowed_hosts.txt").write_text(
            "# 허용 주소 목록 (A360 스튜디오의 '허용 주소' 설정에서 관리). 한 줄에 하나, * 사용 가능\n" + "\n".join(hosts) + "\n",
            encoding="utf-8")


def _regulation(code: str, task_dir: Path) -> list[str]:
    check = task_dir / "regulation" / "check.py"
    if not check.exists():
        return []
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp) / "task"
        shutil.copytree(task_dir, t, ignore=shutil.ignore_patterns(".studio", ".runs", "__pycache__", "artifacts"))
        (t / "main.py").write_text(code, encoding="utf-8")
        sync_hosts(t)
        rep = Path(tmp) / "rep.json"
        r = subprocess.run([sys.executable, str(t / "regulation" / "check.py"), "--policy", str(t / "regulation" / "policy.yaml"),
                            "--root", str(t), "--json", str(rep)], capture_output=True, text=True, timeout=60)
        if not rep.exists():
            return [_NO_REG] if "PyYAML" in (r.stderr + r.stdout) else [f"규정 검사를 돌리지 못했습니다: {(r.stderr or r.stdout)[-200:]}"]
        data = json.loads(rep.read_text(encoding="utf-8"))
    items = data.get("findings", data) if isinstance(data, dict) else data
    return [f"규정: {f.get('message')} ({f.get('line')}번째 줄)" for f in items if isinstance(f, dict) and f.get("severity") == "block"]


def new_selector_entries(new: dict[str, Any], screen: dict[str, Any] | None, system: str | list[str],
                         kinds: dict[str, str] | None = None) -> tuple[dict[str, Any], list[str]]:
    """LLM이 실패 화면 요소 번호로 고른 새 셀렉터를 저장소 형식으로 만든다."""
    out: dict[str, Any] = {}
    errs: list[str] = []
    by_idx = {e["idx"]: e for e in (screen or {}).get("elements", [])}
    systems = [system] if isinstance(system, str) else list(system)
    for key, idx in new.items():
        if not KEY_RE.match(str(key)) or str(key).split(".")[0] not in systems:
            errs.append(f"새 셀렉터 키 형식이 틀림: {key}")
            continue
        facts = by_idx.get(idx if isinstance(idx, int) else int(idx) if str(idx).isdigit() else -1)
        if not facts:
            errs.append(f"새 셀렉터 {key}: 실패 화면에 {idx}번 요소가 없음")
            continue
        want = (kinds or {}).get(str(key).split(".")[0])
        if want and want != ("desktop" if facts.get("uia") else "web"):
            errs.append(f"새 셀렉터 {key}: {idx}번 요소는 다른 대상의 화면에 있는 요소임 (키의 맨 앞 이름과 같은 대상의 화면에서 골라야 함)")
            continue
        cands = candidates({**facts, "xpath": ""})
        if not cands:
            errs.append(f"새 셀렉터 {key}: {idx}번 요소로 셀렉터를 만들 수 없음 (id, name 등이 없음)")
            continue
        out[key] = {"candidates": cands, "fingerprint": fingerprint(facts)}
    return out, errs


# ---- 적용 -----------------------------------------------------------------------------
def apply(task_dir: Path, proposal: dict[str, Any]) -> Path:
    """main.py를 바꾸고 이전 것은 .studio/history에 남긴다. 새 입력, 새 셀렉터도 반영."""
    task_dir = Path(task_dir)
    hist = task_dir / ".studio" / "history"
    hist.mkdir(parents=True, exist_ok=True)
    backup = hist / f"main_{time.strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(task_dir / "main.py", backup)
    (task_dir / "main.py").write_text(proposal["code"], encoding="utf-8")
    if proposal.get("selectors_add"):
        sp = task_dir / "selectors.json"
        sel = json.loads(sp.read_text(encoding="utf-8"))
        sel.update(proposal["selectors_add"])
        sp.write_text(json.dumps(sel, ensure_ascii=False, indent=2), encoding="utf-8")
    sample_p = task_dir / "input.sample.json"
    sample = json.loads(sample_p.read_text(encoding="utf-8"))
    used = set(re.findall(r"""inputs(?:\[|\.get\()\s*['"]([^'"]+)['"]""", proposal["code"]))
    for name in used:
        sample.setdefault("inputs", {}).setdefault(name, "")
    sample_p.write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
    return backup


def screen_from_elements(elements: list[dict[str, Any]], url: str, title: str) -> dict[str, Any]:
    from .guide import describe

    return {"elements": elements, "lines": [describe(e) for e in elements], "url_path": re.sub(r"^https?://[^/]+", "", url or ""),
            "title": title}


def screen_from_parts(parts: list[tuple[str, list[dict[str, Any]]]]) -> dict[str, Any]:
    """실패 화면이 여러 개(사이트 탭, 프로그램 창)일 때 하나로 합친다. 요소 번호는 이어서 매긴다."""
    from .guide import describe

    elements: list[dict[str, Any]] = []
    lines: list[str] = []
    per = max(60, 320 // max(1, len(parts)))  # 화면마다 보여 줄 줄 수. 한 화면이 길어도 다른 화면이 잘리지 않게
    for title, els in parts:
        lines.append(f"-- {title} --")
        for n, e in enumerate(els):
            e = dict(e, idx=len(elements))
            elements.append(e)
            if n < per:
                lines.append(describe(e))
        if len(els) > per:
            lines.append(f"... 그 밖에 {len(els) - per}개 생략")
    return {"elements": elements, "lines": lines, "url_path": "", "title": parts[0][0] if len(parts) == 1 else "화면 여러 개"}
