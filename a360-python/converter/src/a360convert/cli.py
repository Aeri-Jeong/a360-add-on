from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .generate import convert_file


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="a360convert", description="A360 taskbot JSON -> a360kit Python")
    ap.add_argument("bots", nargs="+", type=Path, help="bot JSON 파일(들)")
    ap.add_argument("-o", "--out", type=Path, default=Path("converted"))
    ap.add_argument("--system", help="Recorder 셀렉터 키의 시스템 이름 (예: ERP). 없으면 주소에서 추정")
    a = ap.parse_args(argv)
    summary = []
    for b in a.bots:
        out = a.out / b.stem if len(a.bots) > 1 else a.out
        try:
            r = convert_file(b, out, a.system)
            summary.append({"bot": b.name, "coverage_pct": r["coverage_pct"], "total": r["total_actions"],
                            "unsupported": sum(r["unsupported"].values()), "syntax_ok": r["syntax_ok"]})
        except Exception as exc:
            summary.append({"bot": b.name, "error": str(exc)})
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if all("error" not in s and s.get("syntax_ok") for s in summary) else 1


if __name__ == "__main__":
    sys.exit(main())
