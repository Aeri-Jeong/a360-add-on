"""self-healing 1단계: 저장된 셀렉터 후보가 모두 실패했을 때, 요소의 '지문'으로 다시 찾는다.

원칙
- LLM을 쓰지 않는 결정론적 점수 계산이다. 같은 화면이면 항상 같은 결과가 나온다.
- 1등 점수가 기준 이상이고 2등과 충분히 차이 날 때만 고친다. 애매하면 추측하지 않고 실패시킨다.
- 고친 사실은 항상 기록한다 (로그 + artifacts/healing.json). 셀렉터 저장소 반영은 사람 승인 후.

지문(fingerprint) 형식 - 시연 툴과 변환기가 같은 형식으로 저장한다.
    {"tag": "input", "type": "text", "role": "textbox", "label": "아이디", "text": "",
     "placeholder": "사번", "name": "userId", "prev_text": "로그인", "next_text": "비밀번호",
     "nth_of_type": 1, "total_of_type": 2}
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

# 화면의 상호작용 가능한 요소와 그 주변 정보를 수집한다. 각 요소에 임시 표식(data-a360kit-idx)을 단다.
COLLECT_JS = r"""
(root) => {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim().slice(0, 120);
  const sel = 'a,button,input,select,textarea,[role],[onclick],[contenteditable=true],label,td,th,span,div';
  const interactive = el => {
    const t = el.tagName.toLowerCase();
    if (['a','button','input','select','textarea'].includes(t)) return true;
    if (el.getAttribute('role') || el.hasAttribute('onclick') || el.isContentEditable) return true;
    // 텍스트만 가진 말단 요소 (값 읽기 대상)
    return el.children.length === 0 && norm(el.textContent).length > 0;
  };
  const visible = el => { const r = el.getBoundingClientRect(); const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none'; };
  const labelOf = el => {
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) return norm(l.textContent); }
    const wrap = el.closest('label'); if (wrap) return norm(wrap.textContent);
    const aria = el.getAttribute('aria-label'); if (aria) return norm(aria);
    const by = el.getAttribute('aria-labelledby');
    if (by) { const l = document.getElementById(by); if (l) return norm(l.textContent); }
    // 표 형태 폼: 같은 행의 앞 칸
    const cell = el.closest('td,th'); if (cell && cell.previousElementSibling) return norm(cell.previousElementSibling.textContent);
    return '';
  };
  const ownText = el => norm(el.tagName === 'INPUT' ? (el.type === 'button' || el.type === 'submit' ? el.value : '') : el.textContent);
  const roleOf = el => el.getAttribute('role') || ({a:'link',button:'button',select:'combobox',textarea:'textbox'}[el.tagName.toLowerCase()] ||
    (el.tagName === 'INPUT' ? ({checkbox:'checkbox',radio:'radio',button:'button',submit:'button'}[el.type] || 'textbox') : ''));
  const cssOf = el => {
    if (el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1) return '#' + CSS.escape(el.id);
    const t = el.tagName.toLowerCase();
    for (const a of ['data-testid','data-test','name','aria-label','placeholder']) {
      const v = el.getAttribute(a);
      if (v) { const s = t + '[' + a + '="' + v.replace(/"/g, '\\"') + '"]'; if (document.querySelectorAll(s).length === 1) return s; }
    }
    return '';
  };
  const all = Array.from((root || document).querySelectorAll(sel)).filter(el => interactive(el) && visible(el));
  const byTag = {};
  all.forEach(el => { const k = el.tagName + '|' + (el.getAttribute('type') || ''); (byTag[k] = byTag[k] || []).push(el); });
  return all.map((el, i) => {
    el.setAttribute('data-a360kit-idx', String(i));
    const k = el.tagName + '|' + (el.getAttribute('type') || '');
    return { idx: i, tag: el.tagName.toLowerCase(), type: el.getAttribute('type') || '', role: roleOf(el),
      label: labelOf(el), text: ownText(el), placeholder: el.getAttribute('placeholder') || '',
      name: el.getAttribute('name') || '', id: el.id || '',
      prev_text: i > 0 ? (ownText(all[i-1]) || labelOf(all[i-1])) : '',
      next_text: i < all.length - 1 ? (ownText(all[i+1]) || labelOf(all[i+1])) : '',
      nth_of_type: byTag[k].indexOf(el) + 1, total_of_type: byTag[k].length, css: cssOf(el) };
  });
}
"""

# 필드별 가중치. 지문에 값이 있는 필드만 계산에 들어간다.
WEIGHTS = {"label": 0.30, "text": 0.22, "placeholder": 0.12, "name": 0.12, "role": 0.06, "type": 0.05,
           "prev_text": 0.05, "next_text": 0.05, "nth_of_type": 0.03}
THRESHOLD = 0.75          # 일반 단계 최소 점수
THRESHOLD_CRITICAL = 0.90  # 제출, 승인처럼 되돌릴 수 없는 단계
MIN_GAP = 0.12            # 1등과 2등의 최소 점수 차
_FUZZY = {"label", "text", "placeholder", "prev_text", "next_text"}


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def _sim(a: Any, b: Any) -> float:
    a, b = _norm(a), _norm(b)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return 1.0 if a == b else difflib.SequenceMatcher(None, a, b).ratio()


def score(fingerprint: dict[str, Any], facts: dict[str, Any]) -> tuple[float, list[str]]:
    """지문과 화면 요소의 일치도 (0~1)와 근거."""
    if _norm(fingerprint.get("tag")) and _norm(fingerprint.get("tag")) != _norm(facts.get("tag")):
        return 0.0, ["tag 불일치"]
    total = got = 0.0
    reasons: list[str] = []
    for key, w in WEIGHTS.items():
        want = fingerprint.get(key)
        if want in (None, ""):
            continue
        total += w
        if key in _FUZZY:
            s = _sim(want, facts.get(key))
        elif key == "nth_of_type":
            same_total = fingerprint.get("total_of_type") in (None, facts.get("total_of_type"))
            s = 1.0 if (want == facts.get(key) and same_total) else 0.0
        else:
            s = 1.0 if _norm(want) == _norm(facts.get(key)) else 0.0
        got += w * s
        if s >= 0.85:
            reasons.append(f"{key} 일치")
    # 식별력 있는 필드(라벨, 텍스트, placeholder, name)가 하나도 없으면 믿지 않는다
    if not any(fingerprint.get(k) for k in ("label", "text", "placeholder", "name")):
        return 0.0, ["지문에 식별 정보 부족"]
    return (got / total if total else 0.0), reasons


@dataclass
class HealResult:
    healed: bool
    confidence: float = 0.0
    selector: str = ""               # 고쳐서 찾은 요소의 Playwright 셀렉터
    suggested: dict[str, str] | None = None  # 저장소에 제안할 새 후보
    reasons: list[str] = field(default_factory=list)
    why_not: str = ""
    runner_up: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v not in ("", None, [])}


def rank(fingerprint: dict[str, Any], elements: list[dict[str, Any]]) -> list[tuple[float, list[str], dict[str, Any]]]:
    scored = [(*score(fingerprint, el), el) for el in elements]
    return sorted(scored, key=lambda t: t[0], reverse=True)


def decide(fingerprint: dict[str, Any], elements: list[dict[str, Any]], critical: bool = False) -> HealResult:
    ranked = rank(fingerprint, elements)
    if not ranked or ranked[0][0] <= 0:
        return HealResult(False, why_not="화면에서 비슷한 요소를 찾지 못함")
    best_score, reasons, best = ranked[0]
    second = ranked[1][0] if len(ranked) > 1 else 0.0
    need = THRESHOLD_CRITICAL if critical else THRESHOLD
    if best_score < need:
        return HealResult(False, best_score, why_not=f"최고 점수 {best_score:.2f}가 기준 {need:.2f} 미만", runner_up=second)
    if best_score - second < MIN_GAP:
        return HealResult(False, best_score, why_not=f"후보가 애매함 (1등 {best_score:.2f}, 2등 {second:.2f})", runner_up=second)
    suggested = {"type": "css", "value": best["css"]} if best.get("css") else None
    return HealResult(True, best_score, selector=f'css=[data-a360kit-idx="{best["idx"]}"]', suggested=suggested,
                      reasons=reasons, runner_up=second)


def collect(page: Any) -> list[dict[str, Any]]:
    """메인 문서의 요소 목록. (iframe 내부는 호출하는 쪽에서 frame 단위로 호출)"""
    return page.evaluate(COLLECT_JS)


def capture_fingerprint(page: Any, locator: Any) -> dict[str, Any]:
    """현재 화면에서 요소 하나의 지문을 만든다. 시연 기록 시점이나 첫 성공 시점에 호출한다."""
    elements = collect(page)
    idx = locator.get_attribute("data-a360kit-idx")
    if idx is None:
        raise LookupError("지문을 만들 수 없는 요소입니다 (보이지 않거나 상호작용 대상이 아님)")
    facts = elements[int(idx)]
    return {k: facts[k] for k in ("tag", "type", "role", "label", "text", "placeholder", "name",
                                  "prev_text", "next_text", "nth_of_type", "total_of_type") if facts.get(k) not in ("", None)}
