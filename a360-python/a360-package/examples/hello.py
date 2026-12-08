"""PyRunner "Python 파일 실행" 액션 테스트용 예제.

입력: 표준 입력으로 JSON {"inputs": {...}, "secrets": {"이름": {"user": ..., "password": ...}}}
결과: 환경 변수 A360PY_OUT 이 가리키는 파일에 JSON 객체를 쓴다.
      "status"가 "success"가 아니면 bot은 실패로 본다. "result" 안의 키는 A360 결과 사전에 그대로 나온다.
"""
import json
import os
import sys

data = json.load(sys.stdin)
inputs = data.get("inputs", {})
secrets = data.get("secrets", {})

name = inputs.get("name", "이름 없음")
result = {
    "greeting": f"안녕하세요, {name}님",
    "input_keys": ", ".join(inputs.keys()),
    "memo_length": len(str(inputs.get("memo", ""))),
    "secret_names": ", ".join(secrets.keys()),          # 비밀번호 자체는 돌려주지 않는다
}
print("hello.py 실행 완료")                              # 화면 출력은 결과 사전의 stdout_tail 에 남는다

with open(os.environ["A360PY_OUT"], "w", encoding="utf-8") as f:
    json.dump({"status": "success", "result": result}, f, ensure_ascii=False)
