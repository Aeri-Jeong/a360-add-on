"""웹 자동화 action 변환 규칙: Universal Web Automation 패키지, Recorder(웹 캡처)."""
from __future__ import annotations

import base64
import json
import re
from typing import Any
from urllib.parse import urlparse

from .convert import Emitter, Node, aval, handles

UWA = "Universal Web Automation"
_SEL_PREFIX = {"css": "css=", "xpath": "xpath=", "text": "text="}


def _session(e: Emitter, n: Node) -> str:
    return e.v(n, "sessionName", repr("Default"))


def _selector(e: Emitter, n: Node, type_attr: str = "selectorType", value_attr: str = "selectorValue") -> str:
    t = ((aval(n, type_attr) or {}).get("string") or "xpath").lower()
    raw = e.v(n, value_attr)
    pre = _SEL_PREFIX.get(t)
    if pre is None:
        raise ValueError(f"셀렉터 타입 미대응: {t}")
    return f"{pre!r} + {raw}"


def _ok(e: Emitter, n: Node, d: int, expr: str) -> None:
    """UWA action은 {result, status, ...} 딕셔너리를 돌려준다. 이후 $dResult{result}$ 참조가 그대로 동작하도록 유지."""
    target = e.ret(n)
    if target:
        e.w(d, f"{target} = {{'result': compat.to_str({expr}), 'status': 'success', 'error_message': ''}}")
    else:
        e.w(d, expr)
    e.imports.add("compat")


@handles(UWA, "LaunchBrowser")
def _launch(e: Emitter, n: Node, d: int) -> None:
    e.imports.add("web")
    headless = ((aval(n, "visibleMode") or {}).get("string", "false")).lower() == "true"
    browser = ((aval(n, "browserType") or {}).get("string") or "chromium").lower()
    e.w(d, f"_browsers[{_session(e, n)}] = web.open(ctx, {e.v(n, 'pageURL')}, headless={headless}, browser={browser!r})")
    _ok(e, n, d, f"_browsers[{_session(e, n)}].title()")


@handles(UWA, "MaximizeBrowser")
def _max(e: Emitter, n: Node, d: int) -> None:
    e.w(d, f"_browsers[{_session(e, n)}].set_viewport_size({{'width': 1920, 'height': 1080}})")
    _ok(e, n, d, "'maximized'")


@handles(UWA, "NavigateToUrl")
def _nav(e: Emitter, n: Node, d: int) -> None:
    url = e.v(n, "targetURL", e.v(n, "url"))
    e.w(d, f"_browsers[{_session(e, n)}].goto({url})")
    _ok(e, n, d, f"_browsers[{_session(e, n)}].url")


@handles(UWA, "Wait")
def _wait(e: Emitter, n: Node, d: int) -> None:
    kind = ((aval(n, "waitType") or {}).get("string") or "fixed_time").lower()
    secs = e.v(n, "seconds", "30")
    s = _session(e, n)
    if kind in ("element_visible", "element_hidden"):
        sel = _selector(e, n, value_attr="condition")
        if kind == "element_visible":  # A360의 '요소가 보일 때까지 대기'는 화면 확인으로 옮긴다 (실패 시 ScreenMismatchError)
            e.w(d, f"_browsers[{s}].expect(visible={sel}, timeout_ms=int(float({secs}) * 1000))")
        else:
            e.w(d, f"_browsers[{s}].locate({sel}).wait_for(state='hidden', timeout=float({secs}) * 1000)")
    elif kind == "network_idle":
        e.w(d, f"_browsers[{s}].wait_for_load_state('networkidle', timeout=float({secs}) * 1000)")
    elif kind == "dom_stable":
        e.w(d, f"_browsers[{s}].wait_for_load_state('domcontentloaded', timeout=float({secs}) * 1000)")
    elif kind == "custom_condition":
        e.w(d, f"_browsers[{s}].wait_for_function({e.v(n, 'condition')}, timeout=float({secs}) * 1000)")
    elif kind == "fixed_time":
        e.w(d, f"compat.delay({secs})")
    else:
        raise ValueError(f"Wait 종류 미대응: {kind}")
    _ok(e, n, d, "'ok'")


@handles(UWA, "ClickObject")
def _click(e: Emitter, n: Node, d: int) -> None:
    e.w(d, f"_browsers[{_session(e, n)}].click({_selector(e, n)})")
    _ok(e, n, d, "'clicked'")


@handles(UWA, "SetText", "SetRichText")
def _settext(e: Emitter, n: Node, d: int) -> None:
    e.w(d, f"_browsers[{_session(e, n)}].fill({_selector(e, n)}, {e.v(n, 'textToType', repr(''))})")
    _ok(e, n, d, "'filled'")


@handles(UWA, "GetText")
def _gettext(e: Emitter, n: Node, d: int) -> None:
    _ok(e, n, d, f"_browsers[{_session(e, n)}].text({_selector(e, n)})")


@handles(UWA, "SelectDropdown")
def _select(e: Emitter, n: Node, d: int) -> None:
    mode = ((aval(n, "mode") or {}).get("string") or "value").lower()
    opt = e.v(n, "option")
    arg = {"value": f"value={opt}", "text": f"label={opt}", "label": f"label={opt}", "index": f"index=int({opt})"}.get(mode)
    if not arg:
        raise ValueError(f"드롭다운 선택 방식 미대응: {mode}")
    e.w(d, f"_browsers[{_session(e, n)}].locate({_selector(e, n)}).select_option({arg})")
    if mode == "value":  # 고른 값이 실제로 선택됐는지 확인
        e.w(d, f"_browsers[{_session(e, n)}].expect(value=({_selector(e, n)}, compat.to_str({opt})))")
    _ok(e, n, d, "'selected'")


@handles(UWA, "InsertKeystrokes")
def _keys(e: Emitter, n: Node, d: int) -> None:
    text = e.v(n, "keystrokes", e.v(n, "text", e.v(n, "textToType")))
    e.w(d, f"_browsers[{_session(e, n)}].keyboard.type({text})")
    _ok(e, n, d, "'typed'")


@handles(UWA, "ExecuteJavaScript")
def _js(e: Emitter, n: Node, d: int) -> None:
    _ok(e, n, d, f"_browsers[{_session(e, n)}].evaluate('() => {{' + {e.v(n, 'script')} + '}}')")


@handles(UWA, "CloseBrowser")
def _close(e: Emitter, n: Node, d: int) -> None:
    e.w(d, f"_browsers.pop({_session(e, n)}, None)  # 브라우저 종료는 a360kit 정리 단계가 담당")
    _ok(e, n, d, "'closed'")


@handles(UWA, "FullSelfDrivingTypeSafe", "FullSelfDrivingMultiTurn")
def _fsd(e: Emitter, n: Node, d: int) -> None:
    raise ValueError("외부 AI(FSD) action: 사내 LLM 기반 로직으로 다시 설계 필요")


# ---- Recorder: UIOBJECT blob에서 셀렉터 후보와 지문을 뽑는다 ----------------------
# 저장소 키(시스템.화면.요소)와 자동 복구용 지문(a360kit.healing 형식)으로 바로 만든다.
# 그래서 selectors.json을 그대로 selector_api.import_selectors에 넣을 수 있다.
_SLUG = re.compile(r"[^\w-]+", re.UNICODE)
_ATTR = re.compile(r'\b(placeholder|aria-label|title)\s*=\s*"([^"]*)"', re.I)
_WEB_ROLE = {"a": "link", "button": "button", "select": "combobox", "textarea": "textbox"}
_INPUT_ROLE = {"checkbox": "checkbox", "radio": "radio", "button": "button", "submit": "button"}


def decode_uiobject(v: dict) -> dict:
    blob = ((v or {}).get("uiObject") or {}).get("blob")
    if not blob:
        return {}
    try:
        return json.loads(base64.b64decode(blob + "=" * (-len(blob) % 4)).decode("utf-8", "replace"))
    except Exception:
        return {}


def slug(text: Any, default: str = "x") -> str:
    s = _SLUG.sub("_", str(text or "").strip()).strip("_")[:40]
    return s or default


def _props(node: dict) -> dict[str, str]:
    return {p.get("name"): p.get("value") or "" for p in node.get("properties") or [] if isinstance(p, dict)}


def recorder_target(obj: dict, system: str | None = None) -> dict:
    """캡처 대상 하나를 {kind, system, screen, element, candidates, fingerprint}로 정리한다."""
    node = obj.get("objNode") or obj
    pr = _props(node)
    web = bool(pr.get("DOMXPath") or pr.get("HTML Tag"))
    if web:
        tag = (pr.get("HTML Tag") or "").lower()
        typ = (pr.get("HTML Type") or "").lower()
        html_id, html_name, inner = pr.get("HTML ID", ""), pr.get("HTML Name", ""), pr.get("HTML InnerText", "")
        attrs = {k.lower(): v for k, v in _ATTR.findall(pr.get("outerHTML", ""))}
        cands = []
        if html_id:
            cands.append({"type": "css", "value": "#" + html_id})
        if html_name and tag:
            cands.append({"type": "css", "value": f'{tag}[name="{html_name}"]'})
        if pr.get("DOMXPath"):
            cands.append({"type": "xpath", "value": pr["DOMXPath"]})
        if inner and tag in ("a", "button", "span", "div", "td", "label"):
            cands.append({"type": "text", "value": inner})
        role = _INPUT_ROLE.get(typ, "textbox") if tag == "input" else _WEB_ROLE.get(tag, "")
        fp = {"tag": tag, "type": typ, "role": role, "name": html_name,
              "label": attrs.get("aria-label") or attrs.get("title", ""), "placeholder": attrs.get("placeholder", ""),
              "text": inner if tag not in ("input", "select", "textarea") else ""}
        url = pr.get("HTML FrameSrc") or ""
        host = urlparse(url).hostname or ""
        path = [x for x in urlparse(url).path.split("/") if x]
        sys_name = system or (host.split(".")[0] if host else "")
        screen = slug(path[-1].rsplit(".", 1)[0] if path else "main", "main")
        element = slug(html_id or html_name or inner or node.get("name"), "element")
        kind = "web"
    else:
        auto_id, title, cls = node.get("id") or "", node.get("name") or "", node.get("class") or ""
        cands = []
        if auto_id:
            cands.append({"type": "uia", "value": json.dumps({"auto_id": auto_id}, ensure_ascii=False)})
        if title:
            cands.append({"type": "uia", "value": json.dumps({"title": title, **({"class_name": cls} if cls else {})},
                                                             ensure_ascii=False)})
        fp = {"label": title, "name": auto_id, "class_name": cls, "window": node.get("parent") or node.get("windowTitle") or ""}
        sys_name = system or ""
        screen = slug(fp["window"], "main")
        element = slug(auto_id or title, "element")
        kind = "desktop"
    sys_slug = slug(sys_name, "")
    if not sys_slug or not sys_slug[0].isascii() or not sys_slug[0].isalpha():
        sys_slug = "SYSTEM" if not sys_slug else "S_" + sys_slug
    return {"kind": kind, "system": sys_slug, "system_given": bool(system), "screen": screen, "element": element,
            "candidates": cands, "fingerprint": {k: v for k, v in fp.items() if v not in ("", None)}}


def recorder_candidates(obj: dict) -> list[dict[str, str]]:  # 이전 이름 호환
    return recorder_target(obj)["candidates"]


_REC_ACTION = {"SETTEXT": "fill", "CLICK": "click", "LEFTCLICK": "click", "SELECTITEMBYTEXT": "select",
               "GETPROPERTY": "text", "GETTEXT": "text"}


@handles("Recorder", "capture")
def _recorder(e: Emitter, n: Node, d: int) -> None:
    t = recorder_target(decode_uiobject(aval(n, "uiObject") or {}), getattr(e, "system", None))
    if not t["candidates"]:
        raise ValueError("Recorder 대상에서 셀렉터 후보를 찾지 못함")
    base = f"{t['system']}.{t['screen']}.{t['element']}"
    key, i = base, 2
    used = {x["key"] for x in e.recorder_targets}
    while key in used:
        key, i = f"{base}_{i}", i + 1
    action = ""
    for a in n.get("attributes", []) or []:
        if a.get("name", "").endswith("Action"):
            action = ((a.get("value") or {}).get("string") or "").upper()
    t.update(key=key, uid=n.get("uid"), action=action)
    e.recorder_targets.append(t)
    if not t["system_given"]:
        e.report.warnings.append("Recorder 셀렉터의 시스템 이름을 추정했습니다. --system ERP 처럼 지정하세요")
    verb = _REC_ACTION.get(action, "")
    val = next((e.v(n, nm) for nm in ("value", "valueCV") if aval(n, nm) is not None), "''")
    obj = "page" if t["kind"] == "web" else "win"
    hint = {"fill": f"{obj}.{'fill' if obj == 'page' else 'type'}({key!r}, compat.to_str({val}))",
            "click": f"{obj}.click({key!r})", "text": f"{obj}.text({key!r})",
            "select": f"{obj}.locate({key!r}).select_option(label=compat.to_str({val}))" if obj == "page"
            else f"{obj}.locate({key!r}).select({val})"}.get(verb, f"{obj}.locate({key!r})")
    e.comment(d, f"TODO(convert): Recorder {action or '?'} -> 셀렉터 '{key}'로 저장됨 (selectors.json)")
    e.comment(d, f"제안 코드: {hint}  ({'web.open' if obj == 'page' else 'desktop.attach'}으로 {obj}를 먼저 만들어야 함)")
    raise ValueError(f"Recorder {t['kind']} {action or '?'}: 브라우저/창 세션 연결 필요 (셀렉터는 '{key}'로 저장됨)")
