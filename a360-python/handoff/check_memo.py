"""전달 메모 반출 전 점검.

사용: python handoff/check_memo.py inhouse/memos/out/2026-12-10-2.md
문제가 없으면 "통과"를 출력하고 0으로 끝난다. 문제가 있으면 줄 번호와 이유를 출력하고 1로 끝난다.
기계적인 점검일 뿐이므로, 통과해도 사람이 한 번 읽어 본다.
금지어는 inhouse/금지어.txt (한 줄에 하나, # 으로 시작하면 무시)에서 읽는다.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

MAX_LINES = 40
MAX_CHARS = 1500

PATTERNS = [
    ("주소(URL)", re.compile(r"(?i)\b(?:https?|ftp|file)://|\bwww\.")),
    ("도메인 이름", re.compile(r"(?i)\b[\w-]+\.(?:com|net|org|io|co\.kr|kr|local|internal|corp|lan)\b")),
    ("IP 주소", re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")),
    ("이메일", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("파일 경로", re.compile(r"(?i)\b[a-z]:[\\/]|\\\\[\w.$-]+|(?:^|\s)/(?:home|users|mnt|var|etc|opt)/")),
    ("전화번호", re.compile(r"\b0\d{1,2}-?\d{3,4}-?\d{4}\b")),
    ("주민번호 형태", re.compile(r"\b\d{6}-?[1-4]\d{6}\b")),
    ("카드번호 형태", re.compile(r"\b\d{4}[- ]?\d{4}[- ]?\d{4}[- ]?\d{4}\b")),
    ("비밀값 단어", re.compile(r"(?i)\b(?:password|passwd|pwd|token|secret|api[_-]?key|bearer)\b\s*[:=]|비밀번호\s*[:=]")),
    ("긴 영문·숫자 덩어리(키·토큰 의심)", re.compile(r"\b[A-Za-z0-9_\-]{32,}\b")),
    ("코드 블록", re.compile(r"^\s*```")),
    ("코드처럼 보이는 줄", re.compile(r"^\s*(?:def |class |import |from \S+ import |return |if .*:\s*$|for .*:\s*$)|[;{}]\s*$|\w+\(.*\)\s*$")),
]


def load_banned(root: Path) -> list[str]:
    path = root / "inhouse" / "금지어.txt"
    if not path.exists():
        return []
    words = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            words.append(line)
    return words


def check(text: str, banned: list[str]) -> list[str]:
    problems = []
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        problems.append(f"줄 수 {len(lines)}줄: {MAX_LINES}줄 이내로 줄여 주세요")
    chars = len(text.strip())
    if chars > MAX_CHARS:
        problems.append(f"글자 수 {chars}자: {MAX_CHARS}자 이내로 줄여 주세요")
    for no, line in enumerate(lines, 1):
        for name, pattern in PATTERNS:
            if pattern.search(line):
                problems.append(f"{no}번째 줄 - {name}: {line.strip()[:60]}")
        low = line.lower()
        for word in banned:
            if word.lower() in low:
                problems.append(f"{no}번째 줄 - 금지어 '{word}'")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("사용: python handoff/check_memo.py <메모 파일>")
        return 2
    memo = Path(argv[1])
    root = Path(__file__).resolve().parent.parent
    banned = load_banned(root)
    problems = check(memo.read_text(encoding="utf-8"), banned)
    if not banned:
        print("주의: inhouse/금지어.txt가 없거나 비어 있어 회사·시스템 이름은 점검하지 못했습니다")
    if problems:
        print("고칠 곳이 있습니다:")
        for p in problems:
            print(" - " + p)
        return 1
    print("통과")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
