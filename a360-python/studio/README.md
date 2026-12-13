# a360studio: 새 과제 개발 도구 (A360 스튜디오)

새 과제를 처음부터 만드는 **앱**이다. 업무 화면을 한 번 보여 주거나 말로 설명하면, 변환기와 같은 모양의 과제 폴더(`main.py`, `selectors.json`, `input.sample.json`, `pyrunner_run.py`, 과제 템플릿의 규정 검수 파일)가 만들어진다.

## 여는 방법

| 방법 | 어떻게 |
| --- | --- |
| 바탕화면 아이콘 (권장) | 한 번만 `python -m a360studio shortcut` -> 바탕화면에 **A360 스튜디오** 아이콘이 생긴다. 앱 창을 닫고 1분 뒤 스스로 꺼진다 |
| 더블클릭 | `studio\A360스튜디오_실행.bat`. 검은 창이 같이 뜨며, 그 창을 닫으면 꺼진다 (문제가 생겼을 때 오류를 보기 좋다) |
| 명령 | `python -m a360studio` |

앱 창은 Edge 앱 모드(주소창 없는 창)로 열린다. 업무 화면용 Edge는 따로 하나 더 열린다.

## 앱 화면

1. **새 과제**: 과제 이름, 시작 주소, 시스템 이름(셀렉터 앞 이름, 예: ERP), 저장 폴더를 넣고 방식을 고른다.
2. **시연 녹화로 만들기**: 업무용 Edge에서 업무를 한 번 하면 왼쪽에 조작이 바로 쌓인다. '녹화 끝내고 코드 만들기'.
3. **말로 지시해서 만들기**: "로그인해줘"처럼 쓰면 할 일 목록이 나오고(비밀 값은 따로 가려서 받음), '실행' -> 결과 화면을 보고 '맞아요'/'아니요, 되돌리기'. 맞다고 한 단계만 왼쪽에 쌓인다.
   - LLM 없이: 오른쪽 '화면 요소'에서 버튼, 입력칸을 골라 바로 실행하거나, 브라우저에서 직접 한 뒤 '직접 조작을 단계로 넣기'.
4. **코드 만들기**: 결과 화면에 main.py, selectors.json, input.sample.json이 보인다. '시험 실행'은 시험 계정을 넣으면 새 브라우저로 처음부터 돌려 단계별 성공/실패를 보여 준다 (계정은 저장하지 않음).
5. **LLM 초안 쓰기** (결과 화면): 하려는 업무를 한두 줄로 적으면, LLM이 시연 전체를 보고 main.py를 통째로 다시 쓴다 (조건, 반복, 예외 처리 포함). 바꿀 내용이 diff로 먼저 보이고, '적용하고 시험 실행'을 눌러야 파일이 바뀐다. 바꾸기 전 main.py는 `.studio/history/`에 남는다.
   - LLM 답은 적용 전에 자동으로 검사한다: 문법, `@task` 하나, 없는 셀렉터 이름, 규정 검수(check.py). 틀리면 그 오류를 붙여 한 번 다시 묻는다.
6. **LLM으로 실패한 단계 고치기**: 시험 실행이 실패하면 버튼이 나온다. 실패한 단계, 오류, 실패 순간의 화면 요소 목록을 LLM에 보내 그 부분만 고친 코드를 받는다. 새 셀렉터가 필요하면 실패 화면의 요소에서 만들어 selectors.json에 더한다. 다시 diff 확인 -> 적용하고 시험 실행. 성공할 때까지 반복.
7. **LLM 설정**: 위쪽 버튼. 비워 두면 자동 연결, 안 될 때만 채운다. '연결 시험'으로 바로 확인.

## 구조 (나중에 웹으로 옮길 때)

| 부분 | 파일 | 하는 일 | 웹으로 옮기면 |
| --- | --- | --- | --- |
| 화면 | `web/` (HTML, CSS, JS) | 버튼, 단계 목록, 코드 보기 | 사내 웹 서버로 그대로 옮김 |
| 앱 서버 | `server.py` | 화면과 엔진 사이 연결. 이 PC 안(127.0.0.1)에서만 열리고, 실행마다 바뀌는 열쇠(token)로 다른 웹 페이지의 접근을 막음 | 사내 웹 서버 + 사용자 PC 엔진 연결로 바꿈 |
| 엔진 | `engine.py`, `guide.py`, `browser.py`, `recorder.js` | 사용자 PC에서 업무 화면 브라우저를 열고 조작, 녹화 | **사용자 PC에 남음** (업무 화면은 사용자 PC 브라우저로 열어야 하므로) |
| 코드 생성 | `recording.py`, `codegen.py` | 조작 목록 -> main.py, 셀렉터 | 어느 쪽에 둬도 됨 |
| LLM 초안, 고치기 | `author.py` | 시연 -> LLM 질문, 답 검사, 적용(백업) | 웹 서버 쪽으로 옮기기 쉬움 |
| LLM 연결 | `brains.py` | 사내 API, Claude Code, opencode, 붙여 넣기 | 웹 서버 쪽으로 옮기기 쉬움 |

엔진은 `submit(명령, 내용)`과 `snapshot()`(상태) 두 가지로만 화면과 이야기한다. 웹으로 옮길 때 이 두 가지를 네트워크로 잇기만 하면 된다.

## 명령 창 방식 (자동화, 시험용)

| 방식 | 명령 |
| --- | --- |
| 시연 녹화 | `python -m a360studio record --url 시작주소 --system ERP -o 과제폴더` |
| 말로 지시하기 | `python -m a360studio guide --url 시작주소 --system ERP -o 과제폴더` |
| LLM 연결 점검 | `python -m a360studio llm-check` |
| 다시 만들기 | `python -m a360studio rebuild 과제폴더/recording.json --system ERP -o 과제폴더` |

## 설치 (사내 PC)

```
pip install -e a360kit[web]
pip install -e studio
```

브라우저는 PC에 있는 Edge를 쓴다 (`playwright install`은 필요 없음). Chrome을 쓰려면 `--channel chrome`.

## 만들어지는 코드의 규칙
- 화면(주소)이 바뀔 때마다 단계(`step`)가 하나씩 나뉜다.
- 화면이 바뀌는 클릭 뒤에는 `page.expect(url=...)`가 자동으로 들어간다. 로그인이 실패하는 등 엉뚱한 화면이면 그 자리에서 멈춘다.
- 입력한 글자는 코드에 넣지 않고 `inputs[...]`로 받는다. 녹화 때 넣은 값은 `input.sample.json`에 예시로만 남는다.
- 비밀번호 칸은 값을 아예 기록하지 않고 `ctx.secret("ERP").password`로 바꾼다. 비밀번호 칸 바로 앞 입력칸은 로그인 ID로 보고 `ctx.secret("ERP").user`로 바꾼다.
- "제출, 승인, 결재, 상신, 저장, 삭제, 등록" 같은 글자의 버튼은 `critical=True`가 붙는다 (자동 복구 기준이 더 엄격해짐).
- 셀렉터마다 후보 여러 개(고유한 css, xpath, 글자)와 자동 복구용 지문이 `selectors.json`에 저장된다. 셀렉터 저장소에 올리는 방법은 `../README.md`의 "전체 흐름" 2번과 같다 (`--source demo_tool`).

## LLM 연결

LLM 연결은 **자동**이다 (`--llm` 생략 = `auto`). 아래 순서로 찾아서 처음 되는 것을 쓰고, 실패하면 다음 것으로 넘어간다.

| 순서 | 방식 | 자동으로 잡히는 조건 |
| --- | --- | --- |
| 1 | 사내 LLM API (사내 형식) | 'LLM 설정'의 "사내 형식" 주소가 있거나 환경 변수 `A360STUDIO_INHOUSE_URL`이 있을 때. 적은 주소로 바로 POST하고, 헤더 `x-dep-ticket`(키), `send-system-name`, `user-id`, `user-type`, 본문 `model` + `messages`로 보낸다. 키는 환경 변수 `A360STUDIO_INHOUSE_KEY`(이름은 설정에서 바꿀 수 있음)에서 읽는다. 답은 OpenAI 형식(`choices[0].message.content`)을 먼저 보고, 없으면 `content`, `answer`, `response`, `output`, `text`, `result`, `message`, `data` 순으로 찾는다 |
| 2 | 사내 LLM API (OpenAI 호환) | 환경 변수 `A360KIT_LLM_BASE_URL`, `A360KIT_LLM_MODEL`(토큰은 `A360KIT_LLM_API_KEY`)이 있거나 설정 파일 `api`에 주소가 있을 때 |
| 3 | Claude Code | PC에서 `claude` 명령이 실행될 때. 그 PC의 Claude Code 로그인과 설정(사내 LLM 연결 포함)을 그대로 쓴다 |
| 4 | opencode | PC에서 `opencode` 명령이 실행될 때. 그 PC의 opencode 설정(사내 LLM 연결 포함)을 그대로 쓴다 |
| 5 | 붙여 넣기 | 위가 모두 안 될 때. 질문이 화면과 `과제폴더/.studio/llm_question.txt`에 나오면 채팅창에 붙여 넣고, 답(JSON)을 터미널에 붙여 넣은 뒤 마지막 줄에 `끝` |

- 먼저 `python -m a360studio llm-check`로 무엇이 잡히고 실제로 답하는지 확인한다.
- Claude Code와 opencode는 빈 임시 폴더에서 질문만 받아 답하게 실행한다 (Claude Code는 도구 끔, opencode는 파일 수정이 막힌 `plan` 에이전트). 과제 파일을 건드리지 않는다. 옛 버전이라 이 옵션을 모르면 기본 옵션으로 다시 시도한다.
- 하나로 정하려면 `--llm inhouse`, `--llm api`, `--llm claude`, `--llm opencode`, `--llm paste`, `--llm none`.
- **자동으로 안 될 때만** 수동 설정: `studio/studio.config.example.json`을 복사해 명령을 실행하는 폴더의 `studio.config.json`(또는 사용자 폴더의 `.a360studio.json`)으로 저장하고 빈 칸만 채운다. 예: `claude` 명령 위치(`cmd`), 사내 API 주소와 모델(`api`), opencode 모델(`provider/model`), 찾는 순서(`order`). 토큰 값은 파일에 쓰지 않고 환경 변수 이름만 적는다.
- 사내 LLM API 형식이 OpenAI와 다르면 `ask(system, prompt) -> str` 함수 하나만 있는 클래스를 만들어 `--llm 모듈:클래스`로 지정한다.
- JSON 강제 옵션(`response_format`)을 모르는 API면 자동으로 빼고 다시 묻는다. 끄려면 설정의 `"json_mode": false`.

명령 창 방식(guide)에서 LLM 없이 쓰는 직접 명령 (`도움`을 입력하면 나옴):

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
- 녹화만으로는 반복, 조건 분기를 만들지 않는다. 결과 화면의 'LLM 초안 쓰기'에 업무 설명을 적으면 LLM이 넣는다 (시험 실행으로 확인 필요).

## 확인한 것

테스트 18개 통과 (`pytest studio/tests`):
- LLM 초안과 고치기: 앱 화면에서 LLM 초안 쓰기 -> 없는 셀렉터를 쓴 답은 자동으로 다시 묻기 -> 적용하고 시험 실행 실패 -> 실패 화면을 보고 고치기(새 셀렉터 추가) -> 다시 시험 실행 성공. LLM 질문에 입력 값, 비밀번호가 없는 것.
- 사내 형식 LLM: 가짜 서버로 헤더(`x-dep-ticket` 등), OpenAI 형식과 다른 모양 답 모두 읽기, 키가 없을 때 환경 변수 이름을 알려 주는 것.
- 앱: 실제 브라우저로 앱 화면을 눌러서 말로 지시하기(값 넣기, 비밀 값 가리기), 화면 요소에서 직접 고르기, 틀린 단계 되돌리기, 코드 만들기, 시험 실행 성공까지. 시연 녹화 화면에서 조작이 바로 쌓이고 코드가 만들어지는 것. LLM이 없을 때 질문 복사/답 붙여 넣기. LLM 설정 저장(토큰 값은 저장 안 함)과 연결 시험. 열쇠 없는 요청은 막힘.
- 녹화 규칙(입력 합치기, 비밀번호·ID 처리, 화면 이동 확인, critical), LLM 답 해석
- 모의 쇼핑몰에서 녹화 -> 생성 -> 생성된 main.py 실행 성공, 틀린 비밀번호면 `ScreenMismatchError`로 멈춤, 규정 검수 통과, PyRunner와 같은 방식으로 `pyrunner_run.py` 실행 성공
- LLM 연결: 가짜 LLM 서버로 API 호출, 실제 Claude Code(2.1), 실제 opencode(1.19) 명령 호출, 자동 연결이 실패한 방식을 건너뛰는 것

Windows에서 앱 창(Edge 앱 모드), 바탕화면 아이콘 만들기, 아이콘으로 켰을 때 스스로 꺼지기는 아직 사내 PC에서 확인하지 못했다.
