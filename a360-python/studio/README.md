# a360studio: 새 과제 개발 도구

새 과제를 처음부터 만들 때 쓴다. 결과는 변환기와 같은 모양의 과제 폴더다 (`main.py`, `selectors.json`, `input.sample.json`, 과제 템플릿의 규정 검수 파일).

| 방식 | 명령 | 언제 |
| --- | --- | --- |
| 화면 시연 녹화 | `python -m a360studio record --url 시작주소 --system ERP -o 과제폴더` | 업무 순서를 이미 알고 있어서 한 번 해 보이면 될 때 |
| 말로 지시하기 | `python -m a360studio guide --url 시작주소 --system ERP -o 과제폴더` | "로그인해줘", "이번 달로 조회해줘"처럼 말하면서 한 단계씩 확인하며 만들 때 |
| LLM 연결 점검 | `python -m a360studio llm-check` | guide 전에 어떤 LLM이 잡히는지 확인할 때 |
| 다시 만들기 | `python -m a360studio rebuild 과제폴더/recording.json --system ERP -o 과제폴더` | 생성 규칙이 바뀐 새 버전을 받은 뒤 같은 녹화본으로 다시 만들 때 |

`--system`은 셀렉터 키 맨 앞 이름이다 (`ERP.login.user_id`). 사내 시스템마다 하나로 정해 두고 같은 이름을 쓴다.

## 설치 (사내 PC)

```
pip install -e a360kit[web]
pip install -e studio
```

브라우저는 PC에 있는 Edge를 쓴다 (`playwright install`은 필요 없음). Chrome을 쓰려면 `--channel chrome`.

## 화면 시연 녹화 (record)

1. 명령을 실행하면 Edge가 열린다.
2. 평소처럼 업무를 한 번 한다. 클릭, 글자 입력, 선택 상자, Enter가 기록된다.
3. 다 했으면 터미널에서 Enter를 누르거나 브라우저를 닫는다.

만들어지는 것:
- 화면(주소)이 바뀔 때마다 단계(`step`)가 하나씩 나뉜다.
- 화면이 바뀌는 클릭 뒤에는 `page.expect(url=...)`가 자동으로 들어간다. 로그인이 실패하는 등 엉뚱한 화면이면 그 자리에서 멈춘다.
- 입력한 글자는 코드에 넣지 않고 `inputs[...]`로 받는다. 녹화 때 넣은 값은 `input.sample.json`에 예시로만 남는다.
- 비밀번호 칸은 값을 아예 기록하지 않고 `ctx.secret("ERP").password`로 바꾼다. 비밀번호 칸 바로 앞 입력칸은 로그인 ID로 보고 `ctx.secret("ERP").user`로 바꾼다.
- "제출, 승인, 결재, 상신, 저장, 삭제, 등록" 같은 글자의 버튼은 `critical=True`가 붙는다 (자동 복구 기준이 더 엄격해짐).
- 셀렉터마다 후보 여러 개(고유한 css, xpath, 글자)와 자동 복구용 지문이 `selectors.json`에 저장된다. 셀렉터 저장소에 올리는 방법은 `../README.md`의 "전체 흐름" 2번과 같다 (`--source demo_tool`).

## 말로 지시하기 (guide)

터미널에 지시를 쓰면 LLM이 지금 화면의 요소 목록을 보고 할 일을 정한다. 사람이 "실행할까요?"에 Enter를 누르면 브라우저에서 실제로 실행하고, 결과 화면을 본 뒤 "이 단계가 맞나요?"에 Enter를 누른 단계만 스크립트에 들어간다. `n`이면 그 단계를 버리고 화면을 되돌린다.

LLM 연결은 **자동**이다 (`--llm` 생략 = `auto`). 아래 순서로 찾아서 처음 되는 것을 쓰고, 실패하면 다음 것으로 넘어간다.

| 순서 | 방식 | 자동으로 잡히는 조건 |
| --- | --- | --- |
| 1 | 사내 LLM API (OpenAI 호환) | 환경 변수 `A360KIT_LLM_BASE_URL`, `A360KIT_LLM_MODEL`(토큰은 `A360KIT_LLM_API_KEY`)이 있거나 설정 파일 `api`에 주소가 있을 때 |
| 2 | Claude Code | PC에서 `claude` 명령이 실행될 때. 그 PC의 Claude Code 로그인과 설정(사내 LLM 연결 포함)을 그대로 쓴다 |
| 3 | opencode | PC에서 `opencode` 명령이 실행될 때. 그 PC의 opencode 설정(사내 LLM 연결 포함)을 그대로 쓴다 |
| 4 | 붙여 넣기 | 위가 모두 안 될 때. 질문이 화면과 `과제폴더/.studio/llm_question.txt`에 나오면 채팅창에 붙여 넣고, 답(JSON)을 터미널에 붙여 넣은 뒤 마지막 줄에 `끝` |

- 먼저 `python -m a360studio llm-check`로 무엇이 잡히고 실제로 답하는지 확인한다.
- Claude Code와 opencode는 빈 임시 폴더에서 질문만 받아 답하게 실행한다 (Claude Code는 도구 끔, opencode는 파일 수정이 막힌 `plan` 에이전트). 과제 파일을 건드리지 않는다. 옛 버전이라 이 옵션을 모르면 기본 옵션으로 다시 시도한다.
- 하나로 정하려면 `--llm api`, `--llm claude`, `--llm opencode`, `--llm paste`, `--llm none`.
- **자동으로 안 될 때만** 수동 설정: `studio/studio.config.example.json`을 복사해 명령을 실행하는 폴더의 `studio.config.json`(또는 사용자 폴더의 `.a360studio.json`)으로 저장하고 빈 칸만 채운다. 예: `claude` 명령 위치(`cmd`), 사내 API 주소와 모델(`api`), opencode 모델(`provider/model`), 찾는 순서(`order`). 토큰 값은 파일에 쓰지 않고 환경 변수 이름만 적는다.
- 사내 LLM API 형식이 OpenAI와 다르면 `ask(system, prompt) -> str` 함수 하나만 있는 클래스를 만들어 `--llm 모듈:클래스`로 지정한다.
- JSON 강제 옵션(`response_format`)을 모르는 API면 자동으로 빼고 다시 묻는다. 끄려면 설정의 `"json_mode": false`.

LLM 없이도 쓸 수 있는 직접 명령 (`도움`을 입력하면 나옴):

```
목록              지금 화면의 요소 번호 보기
클릭 3 / 입력 5 홍길동 / 비번 6 / 선택 7 2024년 / 엔터 5 / 이동 https://...
확인 조회 결과      화면에 '조회 결과'가 보이는지 확인하는 단계 넣기
직접              브라우저에서 직접 조작한 것을 한 단계로 넣기 (녹화와 섞어 쓰기)
취소              마지막 단계 빼기
저장 / 시험 / 끝    과제 폴더 만들기 / 새 브라우저로 처음부터 돌려 보기 / 저장하고 끝내기
```

LLM에게 가는 것과 가지 않는 것:
- 가는 것: 지금 화면의 주소, 제목, 버튼·입력칸의 이름과 보이는 글자, 지금까지 한 단계 이름, 사람의 지시.
- 가지 않는 것: 입력칸에 들어 있는 값, 비밀번호. 비밀 값은 LLM이 `{{secret}}`으로만 표시하고, 실제 값은 터미널에서 화면에 보이지 않게 따로 묻는다. 저장하지 않는다.
- 업무 화면 글자가 LLM에 가므로 반드시 사내 LLM만 연결한다.

## 시험 실행

과제 폴더에는 `pyrunner_run.py`도 만들어진다. A360 bot에서 PyRunner "Python 파일 실행" 액션의 .py 경로로 이 파일을 지정하면 그 폴더의 main.py가 바로 돈다 (시험용. 운영은 launcher). 입력 사전의 키는 `input.sample.json`의 inputs와 같게, 자격 증명 이름은 `--system` 값과 같게 넣는다. 결과 사전에 `status`, `steps_done`(단계별 성공 여부)이 나온다.

직접 명령으로:

`guide`의 `시험` 명령, 또는 직접:

```
python -m a360kit.runner --script 과제폴더/main.py --input 시험입력.json --output 결과.json
```

`시험입력.json`은 `input.sample.json`을 복사해 `secrets`에 시험 계정을 넣은 것이다. 시험이 끝나면 지운다.

## 아직 안 되는 것

- iframe 안 요소: 녹화는 되지만 코드에 `TODO(studio)` 표시가 붙는다. a360kit `Page`가 iframe을 직접 다루지 않기 때문이다.
- 새 창(팝업) 안의 조작은 녹화하지 않는다 (경고만 남김).
- 데스크톱 프로그램(pywinauto) 녹화는 없다. 웹만 된다.
- 표에서 "n번째 줄" 같은 반복 처리, 조건 분기는 만들지 않는다. 생성된 코드를 사람이 고친다.

## 확인한 것

테스트 10개 통과 (`pytest studio/tests`), 생성된 과제를 PyRunner와 같은 방식(표준 입력 JSON, A360PY_OUT 결과 파일)으로 `pyrunner_run.py`를 실행해 성공 확인 포함:
- 녹화 규칙(입력 합치기, 비밀번호·ID 처리, 화면 이동 확인, critical), LLM 답 해석
- 로컬 모의 쇼핑몰에서 실제 브라우저로 녹화 -> 생성 -> 생성된 main.py 실행 성공, 틀린 비밀번호면 `ScreenMismatchError`로 멈춤, 생성 결과가 규정 검수 통과
- 말로 지시하기(가짜 LLM)로 3단계를 쌓고 틀린 단계는 버린 뒤 생성된 코드 실행 성공. 비밀 값이 코드, 녹화본, LLM 질문에 들어가지 않음
- LLM 연결: 가짜 LLM 서버를 띄워 API 호출, 실제 Claude Code(2.1) 명령, 실제 opencode(1.19) 명령으로 질문이 가고 답이 돌아오는 것, 자동 연결이 실패한 방식을 건너뛰고 다음 방식(마지막은 붙여 넣기)으로 넘어가는 것, 예시 설정 파일을 그대로 복사해도 동작이 바뀌지 않는 것
