"""PyRunner 중지 시험용: 60초 동안 기다린다.

실행 중에 Control Room에서 bot을 Stop 한 뒤, 작업 관리자(Ctrl+Shift+Esc) "세부 정보" 탭에
python.exe가 남아 있는지 본다. 남아 있으면 launcher에 '부모가 죽으면 같이 끝내기' 기능을 넣어야 한다.
"""
import json
import os
import sys
import time

json.load(sys.stdin)
print(f"wait60 시작, 프로세스 번호(PID) {os.getpid()}", flush=True)
for i in range(60):
    time.sleep(1)
with open(os.environ["A360PY_OUT"], "w", encoding="utf-8") as f:
    json.dump({"status": "success", "result": {"waited": 60, "pid": os.getpid()}}, f)
