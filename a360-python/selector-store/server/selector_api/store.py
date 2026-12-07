"""저장소 업무 로직: 조회, 실행 이벤트 기록, 변경 제안, 승인/반려.

원칙: 셀렉터는 제안 -> 사람 승인으로만 바뀐다. 자동 복구(healing) 결과도 제안으로만 쌓인다.
"""
from __future__ import annotations

import re
from typing import Any

from .db import DB, Tx, dumps, loads

KEY_RE = re.compile(r"^[A-Za-z][\w-]*\.[\w-]+\.[\w-]+$")
CANDIDATE_TYPES = {"css", "xpath", "text", "role", "uia"}
EVENTS = {"fallback", "healed", "not_found"}
SOURCES = {"demo_tool", "converter", "healing", "manual"}


class BadRequest(ValueError):
    pass


class NotFound(LookupError):
    pass


def _check_key(key: str) -> None:
    if not isinstance(key, str) or not KEY_RE.match(key):
        raise BadRequest("키는 '시스템.화면.요소' 형식이어야 합니다 (예: ERP.login.user_id).")


def _check_candidates(cands: Any) -> list[dict[str, str]]:
    if not isinstance(cands, list) or not cands:
        raise BadRequest("candidates는 비어 있지 않은 목록이어야 합니다.")
    out = []
    for c in cands:
        if not isinstance(c, dict) or c.get("type") not in CANDIDATE_TYPES or not c.get("value"):
            raise BadRequest(f"후보 형식 오류: {c!r} (type은 {sorted(CANDIDATE_TYPES)} 중 하나, value 필수)")
        out.append({"type": c["type"], "value": str(c["value"])})
    return out


class Store:
    def __init__(self, db: DB):
        self.db = db

    # ---- 조회 ---------------------------------------------------------------
    def _entry(self, tx: Tx, row: dict[str, Any]) -> dict[str, Any]:
        cands = tx.q('SELECT type, value FROM selector_candidate WHERE element_id = ? ORDER BY "rank"', (row["id"],))
        return {"key": row["key"], "version": row["version"], "candidates": cands,
                "fingerprint": loads(row["fingerprint"]) or {}}

    def get(self, key: str) -> dict[str, Any]:
        _check_key(key)
        with self.db.tx() as tx:
            row = tx.one('SELECT id, "key", version, fingerprint FROM element WHERE "key" = ?', (key,))
            if not row:
                raise NotFound(f"셀렉터 '{key}'가 저장소에 없습니다.")
            return self._entry(tx, row)

    def list(self, prefix: str = "") -> list[dict[str, Any]]:
        like = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self.db.tx() as tx:
            rows = tx.q('SELECT id, "key", version, fingerprint FROM element WHERE "key" LIKE ? ESCAPE \'\\\' '
                        'ORDER BY "key"', (like,))
            return [self._entry(tx, r) for r in rows]

    # ---- 실행 이벤트 --------------------------------------------------------
    def add_event(self, body: dict[str, Any]) -> dict[str, Any]:
        key, event = body.get("element_key"), body.get("event")
        _check_key(key)
        if event not in EVENTS:
            raise BadRequest(f"event는 {sorted(EVENTS)} 중 하나여야 합니다.")
        if not body.get("run_id"):
            raise BadRequest("run_id가 필요합니다.")
        detail = body.get("detail") or {}
        with self.db.tx() as tx:
            tx.q("INSERT INTO selector_event (element_key, run_id, repo, tag, event, detail) VALUES (?,?,?,?,?,?)",
                 (key, str(body["run_id"]), body.get("repo"), body.get("tag"), event, dumps(detail)))
            el = tx.one('SELECT id FROM element WHERE "key" = ?', (key,))
            proposal_id = None
            if el and event == "fallback" and isinstance(detail.get("rank"), int):
                # 1순위가 깨졌다는 통계: 앞선 후보는 실패, 쓰인 후보는 성공
                tx.q('UPDATE selector_candidate SET miss_count = miss_count + 1 WHERE element_id = ? AND "rank" < ?',
                     (el["id"], detail["rank"]))
                tx.q('UPDATE selector_candidate SET hit_count = hit_count + 1 WHERE element_id = ? AND "rank" = ?',
                     (el["id"], detail["rank"]))
            if el and event in ("healed", "not_found"):
                tx.q("UPDATE selector_candidate SET miss_count = miss_count + 1 WHERE element_id = ?", (el["id"],))
            sug = detail.get("suggested")
            if event == "healed" and isinstance(sug, dict) and sug.get("type") in CANDIDATE_TYPES and sug.get("value"):
                change = {"add_candidate": {"type": sug["type"], "value": str(sug["value"])}, "position": 0}
                evidence = {"run_id": str(body["run_id"]), "repo": body.get("repo"), "tag": body.get("tag"),
                            "confidence": detail.get("confidence"), "reasons": detail.get("reasons"),
                            "url": detail.get("url")}
                proposal_id = self._create_proposal(tx, key, change, "healing", evidence)
            return {"ok": True, "proposal_id": proposal_id}

    # ---- 제안 ---------------------------------------------------------------
    def _create_proposal(self, tx: Tx, key: str, change: dict[str, Any], source: str,
                         evidence: dict[str, Any] | None) -> int:
        same = tx.q("SELECT id, change FROM proposal WHERE element_key = ? AND status = 'pending'", (key,))
        for row in same:  # 같은 내용의 대기 제안이 이미 있으면 새로 만들지 않는다
            if loads(row["change"]) == change:
                return row["id"]
        row = tx.one("INSERT INTO proposal (element_key, change, source, evidence) VALUES (?,?,?,?) RETURNING id",
                     (key, dumps(change), source, dumps(evidence or {})))
        return row["id"]

    def create_proposal(self, body: dict[str, Any]) -> dict[str, Any]:
        key, change, source = body.get("element_key"), body.get("change"), body.get("source", "manual")
        _check_key(key)
        if source not in SOURCES:
            raise BadRequest(f"source는 {sorted(SOURCES)} 중 하나여야 합니다.")
        if not isinstance(change, dict):
            raise BadRequest("change가 필요합니다.")
        if "add_candidate" in change:
            change = {"add_candidate": _check_candidates([change["add_candidate"]])[0],
                      "position": int(change.get("position", 0))}
        elif "candidates" in change:
            clean: dict[str, Any] = {"candidates": _check_candidates(change["candidates"])}
            if isinstance(change.get("fingerprint"), dict):
                clean["fingerprint"] = change["fingerprint"]
            change = clean
        elif isinstance(change.get("fingerprint"), dict):
            change = {"fingerprint": change["fingerprint"]}
        else:
            raise BadRequest("change에는 candidates, add_candidate, fingerprint 중 하나가 있어야 합니다.")
        with self.db.tx() as tx:
            return {"id": self._create_proposal(tx, key, change, source, body.get("evidence"))}

    def list_proposals(self, status: str = "pending") -> list[dict[str, Any]]:
        with self.db.tx() as tx:
            rows = tx.q("SELECT id, element_key, change, source, evidence, status, created_at, decided_by, decided_at "
                        "FROM proposal WHERE status = ? ORDER BY id", (status,))
            out = []
            for r in rows:
                r["change"], r["evidence"] = loads(r["change"]), loads(r["evidence"])
                el = tx.one('SELECT id, "key", version, fingerprint FROM element WHERE "key" = ?', (r["element_key"],))
                r["current"] = self._entry(tx, el) if el else None
                out.append(r)
            return out

    def decide(self, proposal_id: int, approve: bool, decided_by: str) -> dict[str, Any]:
        if not decided_by:
            raise BadRequest("decided_by(결정한 사람)가 필요합니다.")
        with self.db.tx() as tx:
            p = tx.one("SELECT id, element_key, change, source, status FROM proposal WHERE id = ?", (proposal_id,))
            if not p:
                raise NotFound(f"제안 {proposal_id}이 없습니다.")
            if p["status"] != "pending":
                raise BadRequest(f"이미 처리된 제안입니다 ({p['status']}).")
            entry = None
            if approve:
                entry = self._apply(tx, p["element_key"], loads(p["change"]), p["source"])
            tx.q("UPDATE proposal SET status = ?, decided_by = ?, decided_at = CURRENT_TIMESTAMP WHERE id = ?",
                 ("approved" if approve else "rejected", decided_by, proposal_id))
            return {"id": proposal_id, "status": "approved" if approve else "rejected", "entry": entry}

    def _apply(self, tx: Tx, key: str, change: dict[str, Any], source: str) -> dict[str, Any]:
        sys_code, screen_code, el_code = key.split(".")
        el = tx.one('SELECT id, fingerprint FROM element WHERE "key" = ?', (key,))
        if not el:
            if "candidates" not in change:
                raise BadRequest(f"'{key}'가 아직 없어서 후보 전체(candidates)가 있는 제안만 승인할 수 있습니다.")
            s = tx.one("SELECT id FROM system WHERE code = ?", (sys_code,)) or tx.one(
                "INSERT INTO system (code, name) VALUES (?, ?) RETURNING id", (sys_code, sys_code))
            sc = tx.one("SELECT id FROM screen WHERE system_id = ? AND code = ?", (s["id"], screen_code)) or tx.one(
                "INSERT INTO screen (system_id, code) VALUES (?, ?) RETURNING id", (s["id"], screen_code))
            el = tx.one('INSERT INTO element (screen_id, code, "key", fingerprint, version) VALUES (?,?,?,?,0) '
                        "RETURNING id, fingerprint", (sc["id"], el_code, key, "{}"))
        old = tx.q('SELECT type, value, source, hit_count, miss_count FROM selector_candidate WHERE element_id = ? '
                   'ORDER BY "rank"', (el["id"],))
        if "candidates" in change:
            new = [dict(c, source=source) for c in change["candidates"]]
        elif "add_candidate" in change:
            add = change["add_candidate"]
            kept = [c for c in old if (c["type"], c["value"]) != (add["type"], add["value"])]
            pos = max(0, min(int(change.get("position", 0)), len(kept)))
            new = kept[:pos] + [dict(add, source=source)] + kept[pos:]
        else:
            new = old
        stats = {(c["type"], c["value"]): c for c in old}
        tx.q("DELETE FROM selector_candidate WHERE element_id = ?", (el["id"],))
        for rank, c in enumerate(new):
            prev = stats.get((c["type"], c["value"]), {})
            tx.q('INSERT INTO selector_candidate (element_id, "rank", type, value, source, hit_count, miss_count) '
                 "VALUES (?,?,?,?,?,?,?)", (el["id"], rank, c["type"], c["value"], c.get("source", source),
                                            prev.get("hit_count", 0), prev.get("miss_count", 0)))
        fp = change.get("fingerprint") if isinstance(change.get("fingerprint"), dict) else loads(el["fingerprint"])
        tx.q("UPDATE element SET fingerprint = ?, version = version + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
             (dumps(fp or {}), el["id"]))
        row = tx.one('SELECT id, "key", version, fingerprint FROM element WHERE id = ?', (el["id"],))
        return self._entry(tx, row)

    def stats(self) -> dict[str, Any]:
        with self.db.tx() as tx:
            return {"elements": tx.one("SELECT count(*) AS n FROM element")["n"],
                    "pending_proposals": tx.one("SELECT count(*) AS n FROM proposal WHERE status = 'pending'")["n"],
                    "events": tx.one("SELECT count(*) AS n FROM selector_event")["n"]}
