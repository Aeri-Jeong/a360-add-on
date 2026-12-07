"""selectors.json(변환기, 시연 툴 출력)을 저장소에 제안으로 올린다.

    python -m selector_api.import_selectors selectors.json --api http://localhost:8700 --source converter
    (관리자 토큰과 --approve-as 이름을 주면 올린 제안을 바로 승인까지 한다. 최초 적재용)

토큰은 환경 변수 SELECTOR_API_TOKEN, SELECTOR_API_ADMIN_TOKEN에서 읽는다.
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .store import KEY_RE


def _call(api: str, path: str, body: dict[str, Any], token: str | None) -> dict[str, Any]:
    req = urllib.request.Request(api.rstrip("/") + path, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{path} 실패 ({e.code}): {e.read().decode('utf-8', 'replace')[:300]}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="selector_api.import_selectors")
    ap.add_argument("file")
    ap.add_argument("--api", default=os.environ.get("A360KIT_SELECTOR_API_URL", "http://127.0.0.1:8700"))
    ap.add_argument("--source", default="converter", choices=["converter", "demo_tool", "manual"])
    ap.add_argument("--approve-as", default="", help="이 이름으로 바로 승인 (관리자 토큰 필요)")
    args = ap.parse_args(argv)
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    token, admin = os.environ.get("SELECTOR_API_TOKEN"), os.environ.get("SELECTOR_API_ADMIN_TOKEN")
    done = skipped = 0
    for key, item in data.items():
        if not KEY_RE.match(key) or not item.get("candidates"):
            print(f"건너뜀: {key} (키 형식이 다르거나 후보가 없음)")
            skipped += 1
            continue
        change = {"candidates": item["candidates"], "fingerprint": item.get("fingerprint") or {}}
        pid = _call(args.api, "/v1/proposals", {"element_key": key, "change": change, "source": args.source,
                                                "evidence": {"file": Path(args.file).name}}, token or admin)["id"]
        if args.approve_as:
            _call(args.api, f"/v1/proposals/{pid}/approve", {"decided_by": args.approve_as}, admin)
        done += 1
    print(f"제안 {done}건 등록{' 및 승인' if args.approve_as else ''}, 건너뜀 {skipped}건")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
