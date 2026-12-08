# PyRunner: 자체 A360 Python 실행 패키지

기본 Python Script 패키지 대신 쓰는 A360 커스텀 패키지입니다. Bot Agent PC에서 Python을 하위 프로세스로 실행합니다.

| | 기본 Python Script | PyRunner |
| --- | --- | --- |
| 입력 | 문자열 1개 | 사전(문자열·숫자·참거짓·목록·사전), 긴 글, 자격 증명 |
| 결과 | 문자열 1개 (직접 파싱) | 사전 (키마다 값이 바로 나옴) |
| 비밀번호 | 문자열로 바꿔 인자에 넣어야 함 | 자격 증명 칸에 Credential Vault 값을 그대로 |
| 실패 판단 | 결과 문자열을 파싱해서 Throw | "실패하면 bot을 오류로 멈춤" 체크 |
| bot 줄 수 | Open, Execute, 파싱, Close (4줄 이상) | 1줄 |

완성 파일: `dist/PyRunner-0.1.0.jar` (Control Room에 이 파일을 올립니다).

## 액션 3개

1. **입력 확인 (Python 없이)**: 받은 입력을 그대로 돌려줍니다. 패키지가 잘 깔렸는지, 사전·긴 글·자격 증명이 잘 넘어가는지 Python 없이 확인합니다. 비밀값은 글자 수(`_secret_length`)만 돌려줍니다.
2. **Python 파일 실행**: 아무 `.py` 파일을 실행합니다. 예제: `examples/hello.py`.
3. **Python 과제 실행 (launcher)**: `launcher.py --stdin`으로 승인된 과제를 받아 실행합니다. 기본 Python Script 4줄을 대신합니다.

모든 액션의 결과는 **문자열 사전**입니다. A360에서 Dictionary(String) 변수를 만들어 받으세요.

## 결과 사전에 항상 있는 키

| 키 | 뜻 |
| --- | --- |
| `status` | `success` 또는 `error` |
| `summary` | 한 줄 요약 (실패 이유) |
| `error_message`, `error_type`, `error_step` | 실패했을 때 |
| `exit_code`, `timed_out` | Python 종료 코드, 시간 초과 여부 |
| `stdout_tail`, `stderr_tail` | Python 화면 출력과 오류 출력의 끝부분 (최대 4,000자) |
| `raw_json` | Python이 쓴 결과 원문 |

Python 결과의 `result`가 객체면 그 안의 키도 바로 나옵니다 (예: `result.greeting` -> 사전의 `greeting`). 숫자는 `"4"`처럼 글자로, 목록·사전은 JSON 글자로 들어갑니다.

## Python 쪽 약속

- 입력: 표준 입력으로 JSON 한 덩어리 `{"inputs": {...}, "secrets": {"이름": {"user": "...", "password": "..."}}}` (launcher 액션은 launcher 인자 형식)
- 결과: 환경 변수 `A360PY_OUT`이 가리키는 파일에 JSON 객체를 UTF-8로 쓴다. `status`가 `success`가 아니면 실패
- 결과 파일을 안 쓰면 종료 코드 0이면 성공, 아니면 실패로 봅니다
- 명령줄에 값을 넣지 않으므로 길이 제한이 없고 비밀번호가 프로세스 목록에 보이지 않습니다

## 빌드 (바깥에서 해서 jar를 드립니다. 사내에서 다시 빌드할 때만)

JDK 11 + Gradle 6.9.x:

```
gradle clean build shadowJar
```

결과: `build/libs/PyRunner-<버전>.jar`. `libs/`의 jar는 Automation Anywhere 공개 샘플 저장소에 있는 Package SDK 파일입니다.
테스트 7개(실제 Python 프로세스로 입력/출력 왕복, 한글, 20만 자 입력, 자격 증명, 실패, 시간 초과, 실제 launcher 연결)는 `gradle test`로 돌립니다 (python3 필요, 다른 이름이면 환경 변수 `PYRUNNER_TEST_PYTHON`).

## 아직 확인 못 한 것 (사내 테스트)

- Control Room v.29 업로드와 액션 화면 표시
- Windows Bot Agent에서의 실행 (경로, 한글, Python 위치)
- 서명 안 된 패키지 허용 여부 (업로드 가능하다고 확인함)
