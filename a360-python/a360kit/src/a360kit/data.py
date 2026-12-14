"""엑셀, CSV 파일을 줄 단위로 읽고 쓴다. 과제에서 "파일의 줄마다 반복"할 때 쓴다.

    from a360kit import data
    for row in data.read_rows(inputs["excel_path"]):   # 첫 줄은 제목, 그다음 줄부터 {"거래처": "...", "금액": "..."}
        page.fill("ERP.voucher.vendor", row["거래처"])

엑셀(.xlsx)은 openpyxl이 필요하다 (pip install openpyxl). CSV는 따로 설치할 것이 없다.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))  # 엑셀의 15000.0 -> "15000"
    return str(v).strip()


def latest(path: str | Path) -> Path:
    """파일 이름에 *나 ?가 있으면 그 폴더에서 이름이 맞는 파일 중 가장 최근에 바뀐 것을 고른다.

        data.latest(r"C:\\자료\\거래처_*.xlsx")  ->  C:\\자료\\거래처_20261214.xlsx  (가장 최근 파일)

    날짜가 붙어 날마다 이름이 달라지는 파일에 쓴다. 폴더 이름에는 *를 쓸 수 없다 (파일 이름에만).
    *가 없으면 그 경로 그대로. 맞는 파일이 없으면 FileNotFoundError. 엑셀이 열어 둔 임시 파일(~$...)은 뺀다.
    """
    import fnmatch

    text = str(path).strip().strip('"')
    p = Path(text)
    if not any(ch in p.name for ch in "*?"):
        return p
    folder = p.parent
    if any(ch in str(folder) for ch in "*?"):
        raise FileNotFoundError(f"폴더 이름에는 *를 쓸 수 없습니다 (파일 이름에만 씁니다): {text}")
    if not folder.is_dir():
        raise FileNotFoundError(f"폴더가 없습니다: {folder}")
    pat = p.name.lower()
    hits = [f for f in folder.iterdir()
            if f.is_file() and not f.name.startswith("~$") and fnmatch.fnmatchcase(f.name.lower(), pat)]
    if not hits:
        raise FileNotFoundError(f"이름이 맞는 파일이 없습니다: {text}")
    return max(hits, key=lambda f: (f.stat().st_mtime, f.name))


def read_rows(path: str | Path, sheet: str | int | None = None) -> list[dict[str, str]]:
    """첫 줄을 제목으로 보고, 나머지 줄을 {제목: 값} 사전의 목록으로 돌려준다. 값은 모두 글자. 빈 줄은 뺀다.

    파일 이름에 *가 있으면 이름이 맞는 가장 최근 파일을 읽는다 (latest 참고).
    """
    p = latest(path)
    if not p.is_file():
        raise FileNotFoundError(f"파일이 없습니다: {p}")
    if p.suffix.lower() in (".csv", ".txt"):
        raw = p.read_bytes()
        for enc in ("utf-8-sig", "cp949"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("utf-8", errors="replace")
        table = [r for r in csv.reader(text.splitlines())]
    else:
        try:
            import openpyxl
        except ImportError as exc:
            raise RuntimeError("엑셀 파일을 읽으려면 openpyxl이 필요합니다 (pip install openpyxl). CSV 파일은 그냥 읽을 수 있습니다.") from exc
        wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
        try:
            ws = wb[sheet] if isinstance(sheet, str) else wb.worksheets[sheet or 0]
            table = [list(r) for r in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    table = [[_text(c) for c in r] for r in table]
    table = [r for r in table if any(r)]
    if not table:
        return []
    head = [h or f"열{i + 1}" for i, h in enumerate(table[0])]
    return [{h: (r[i] if i < len(r) else "") for i, h in enumerate(head)} for r in table[1:]]


def headers(path: str | Path, sheet: str | int | None = None) -> list[str]:
    """제목 줄만 읽는다. 파일 이름에 *가 있으면 이름이 맞는 가장 최근 파일."""
    p = latest(path)
    if p.suffix.lower() not in (".csv", ".txt"):
        try:
            import openpyxl
        except ImportError as exc:
            raise RuntimeError("엑셀 파일을 읽으려면 openpyxl이 필요합니다 (pip install openpyxl).") from exc
        wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
        try:
            ws = wb[sheet] if isinstance(sheet, str) else wb.worksheets[sheet or 0]
            for r in ws.iter_rows(values_only=True):
                if any(c is not None for c in r):
                    return [_text(c) or f"열{i + 1}" for i, c in enumerate(r)]
            return []
        finally:
            wb.close()
    rows = read_rows(p)
    if rows:
        return list(rows[0])
    text = p.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    return [h.strip() for h in next(csv.reader(text[:1]), [])]


def write_rows(path: str | Path, rows: list[dict[str, Any]]) -> str:
    """줄마다의 결과를 CSV로 남긴다 (엑셀에서 열린다). 저장한 경로를 돌려준다."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    cols: list[str] = []
    for r in rows:
        cols += [k for k in r if k not in cols]
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    return str(p)


def number(value) -> float:
    """화면에서 읽은 글자를 숫자로: "1,250,000원" -> 1250000.0. 숫자가 없으면 BusinessError."""
    import re

    from .errors import BusinessError

    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", str(value if value is not None else ""))
    if not m:
        raise BusinessError(f"숫자로 읽을 수 없는 값입니다 (글자 수 {len(str(value or ''))})", code="NOT_A_NUMBER")
    return float(m.group(0).replace(",", ""))
