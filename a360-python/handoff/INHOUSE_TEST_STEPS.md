# 사내 시험 순서: PyRunner 패키지 -> 스튜디오(새 과제 개발 도구)

공통 코드 0.1.5 기준. 위에서부터 차례로 한다. 단계마다 **할 일 / 성공하면 / 실패하면 보낼 것**이 있다.
보낼 때 회사 이름, 서버 주소, 계정 이름은 지우고 보낸다.

이 문서에서 `<폴더>`는 ZIP을 푼 곳의 `a360-python` 폴더 전체 경로다.
(탐색기에서 그 폴더를 열고 위쪽 주소창을 클릭하면 나오는 글자. 예: `C:\a360\a360-add-on-main\a360-python`)

---

## 0. 준비

**할 일**
1. GitHub ZIP을 다시 받아 **지난번과 같은 위치에 덮어쓰기**로 푼다. 같은 위치면 설치(pip)를 다시 할 필요가 없다.
2. `<폴더>\VERSION` 파일을 메모장으로 열어 `0.1.5`인지 본다.
3. 명령 창(cmd)에서 `where python`을 입력해 나오는 첫 줄(예: `C:\Python311\python.exe`)을 메모해 둔다. 아래에서 "python 전체 경로"라고 부른다.

**성공하면**: VERSION이 0.1.5, python 전체 경로를 메모함.

---

## 1. PyRunner 패키지 올리기 (Control Room)

**할 일**
1. Control Room 로그인 -> 왼쪽 메뉴 **Manage -> Packages** -> 오른쪽 위 **Add package**(패키지 추가).
2. 파일: `<폴더>\a360-package\dist\PyRunner-0.1.0.jar` 선택 -> 업로드. 묻는 창이 나오면 수락(Accept, enable).

**성공하면**: 패키지 목록에 **PyRunner 0.1.0**이 보인다.
**실패하면 보낼 것**: 화면에 나온 오류 문장 그대로 (예: 서명, 버전 관련 문장).

---

## 2. 시험용 bot과 변수 만들기

**할 일**
1. **Automation -> Create -> Task Bot**, 이름 `PyRunner_test`.
2. 왼쪽 **Variables(변수)**에서 두 개를 만든다.
   - `dIn`: 종류 **Dictionary**, 하위 종류 **String**. 기본값에 키 두 개: `name` = `홍길동`, `memo` = `아무 글`
   - `dOut`: 종류 **Dictionary**, 하위 종류 **String**. 기본값 없음
3. 왼쪽 **Actions** 검색창에 `PyRunner`를 쓴다.

**성공하면**: 액션 3개가 보인다: 입력 확인 (Python 없이), Python 파일 실행, Python 과제 실행 (launcher).
**실패하면 보낼 것**: 검색했을 때 보이는 것 (아무것도 없음 / 영어 이름으로 보임 등).

---

## 3. 입력 확인 액션 (Python 없이)

**할 일**
1. **입력 확인 (Python 없이)**를 끌어다 놓는다. 입력(사전) = `dIn`, 긴 글 = 아무 글, 비밀값 = **Insecure string**에 `test1234`, 결과 = `dOut`.
2. 그 아래 **Message box**: `$dOut{status}$ / $dOut{name}$ / $dOut{_secret_length}$`
3. 저장 -> **Run**.

**성공하면**: `success / 홍길동 / 8`
**실패하면 보낼 것**: 메시지 창 내용 또는 bot 오류 문장.

---

## 4. Python 파일 실행 (hello.py)

**할 일**
1. 3단계 두 줄을 끄거나 지우고, **Python 파일 실행**을 놓는다.
   - Python 실행 파일 = 0단계의 python 전체 경로
   - .py 파일 경로 = `<폴더>\a360-package\examples\hello.py`
   - 입력(사전) = `dIn`, 자격 증명 이름 = `TEST`, 사용자 이름 = Insecure string `a`, 비밀번호 = Insecure string `b`
   - 결과 = `dOut`
2. Message box: `$dOut{status}$ / $dOut{greeting}$ / $dOut{secret_names}$`
3. Run.

**성공하면**: `success / 안녕하세요, 홍길동님 / TEST`
**실패하면 보낼 것**: Message box를 `$dOut{summary}$ / $dOut{stderr_tail}$`로 바꿔 다시 돌린 결과.

---

## 5. 중지(Stop)했을 때 Python이 남는지

**할 일**
1. 4단계 액션의 .py 파일 경로만 `<폴더>\a360-package\examples\wait60.py`로 바꾸고 Run.
2. 10초쯤 뒤 bot 실행 창의 **Stop**(또는 Control Room의 실행 중 작업에서 Stop)을 누른다.
3. 바로 **Ctrl+Shift+Esc**(작업 관리자) -> **세부 정보** 탭 -> 이름 순 정렬 -> `python.exe`가 있는지 본다. 30초 뒤 한 번 더 본다.

**성공하면**: Stop 뒤에 `python.exe`가 없다.
**보낼 것**: 남았는지 / 없어졌는지, 몇 초 뒤에 봤는지. (남아 있으면 작업 관리자에서 끝내기로 정리)

> "Python 과제 실행 (launcher)" 시험은 사내 GitHub 과제 저장소, 토큰, a360kit 배포 준비가 필요해 이번에는 하지 않는다. 아래 9단계에서 같은 패키지로 스튜디오가 만든 과제를 대신 돌려 본다.

---

## 6. 스튜디오: LLM 연결 점검

**할 일**
1. `<폴더>`에서 명령 창(cmd)을 연다 (주소창에 `cmd` + Enter).
2. 사내 LLM API를 쓰려면 같은 창에서 먼저 세 줄 (값은 사내 정보로):
   ```
   set A360KIT_LLM_BASE_URL=사내 LLM API 주소 (보통 /v1 로 끝남)
   set A360KIT_LLM_MODEL=모델 이름
   set A360KIT_LLM_API_KEY=토큰
   ```
   모르면 건너뛴다. Claude Code나 opencode가 있으면 그쪽이 자동으로 잡힌다.
3. `python -m a360studio llm-check`

**성공하면**: `[api] 연결됨`, `[claude] 연결됨`, `[opencode] 연결됨` 중 하나 이상.
**실패하면 보낼 것**: `api / claude / opencode` 줄의 `찾음/없음`과, 각 `실패:` 뒤 문장 (주소는 지우고).

---

## 7. 스튜디오: 시연 녹화 (record)

시험용 쇼핑몰(저장소에 들어 있는 가짜 쇼핑몰)로 한다. 사내 업무 화면은 아직 쓰지 않는다.

**할 일**
1. 명령 창을 **하나 더** 열고 (`<폴더>`에서) 아래를 실행한 뒤 그 창은 닫지 않고 둔다.
   ```
   python -m http.server 8000 --directory converter\tests\fixtures\mockshop
   ```
2. 첫 번째 명령 창에서:
   ```
   python -m a360studio record --url http://127.0.0.1:8000/index.html --system SHOP -o C:\a360test\shop_record
   ```
3. 열린 Edge에서: Username `standard_user`, Password `secret_sauce` 입력 -> Login -> 정렬 상자에서 `Price (high to low)` -> 첫 상품 **Add to cart** -> 왼쪽 위 장바구니 숫자 클릭.
4. 명령 창으로 돌아와 Enter.

**성공하면**: `과제 폴더를 만들었습니다`, `조작 6개` 안팎. `C:\a360test\shop_record\main.py`를 메모장으로 열면 `secret_sauce`가 없고 `ctx.secret('SHOP')`이 있다.
**실패하면 보낼 것**: 명령 창 마지막 10줄.

---

## 8. 스튜디오: 말로 지시하기 (guide)

**할 일**
1. 첫 번째 명령 창에서 (6단계에서 `set`을 했다면 같은 창):
   ```
   python -m a360studio guide --url http://127.0.0.1:8000/index.html --system SHOP -o C:\a360test\shop_guide
   ```
2. 처음에 `LLM 연결: ...` 줄을 본다.
3. `지시>`에 차례로 입력한다. 묻는 말에는 Enter(예) 또는 값을 넣는다.
   - `로그인해줘` -> 할 일 목록이 나오면 Enter -> 아이디를 물으면 `standard_user`, 비밀 값을 물으면 `secret_sauce` -> 화면이 상품 목록이면 Enter(맞음)
   - `가격 높은 순으로 정렬해줘` -> Enter -> 값을 물으면 `Price (high to low)` -> Enter(맞음)
   - `첫 상품 장바구니에 담아줘` -> Enter -> 이번에는 `n` (틀렸다고 하고 버리기)
   - `시험` -> 시험용 user/password를 물으면 `standard_user` / `secret_sauce` -> 새 Edge가 처음부터 돈다
   - `끝`

**성공하면**: `시험 결과: 성공`, `n`으로 버린 단계는 `C:\a360test\shop_guide\main.py`에 없다.
**실패하면 보낼 것**: 어느 지시에서 막혔는지, 명령 창에 나온 `LLM:` 줄과 `실행 중 문제:` 또는 `LLM 답을 이해하지 못했습니다` 줄.

---

## 9. 스튜디오가 만든 과제를 PyRunner로 실행

7단계에서 만든 과제를 A360 bot에서 돌린다. 쇼핑몰 창(7단계 1번)은 켜 둔 채로 한다.

**할 일**
1. `C:\a360test\shop_record\input.sample.json`을 메모장으로 열어 `inputs` 안의 키 이름을 본다 (예: `product_sort_container`).
2. bot 변수 `dShop`: Dictionary / String, 기본값에 그 키 = `Price (high to low)`.
3. `PyRunner_test` bot의 **Python 파일 실행** 액션을 이렇게 바꾼다.
   - .py 파일 경로 = `C:\a360test\shop_record\pyrunner_run.py`
   - 입력(사전) = `dShop`, 자격 증명 이름 = `SHOP`, 사용자 이름 = Insecure string `standard_user`, 비밀번호 = Insecure string `secret_sauce`
   - 제한 시간 = 300
4. Message box: `$dOut{status}$ / $dOut{steps_done}$`
5. Run.

**성공하면**: Edge가 열려 혼자 로그인, 정렬, 장바구니까지 하고 `success / 브라우저 열기:success, 1. index 화면:success, 2. inventory 화면:success`.
**실패하면 보낼 것**: Message box를 `$dOut{error_type}$ / $dOut{error_step}$ / $dOut{error_message}$`로 바꿔 돌린 결과.

---

## 결과 보내는 형식 (한 번에)

```
0 준비: 성공/실패
1 업로드: 성공/실패 (오류 문장)
2 액션 3개 보임: 예/아니오
3 입력 확인: (메시지 창 내용)
4 hello.py: (메시지 창 내용)
5 Stop 뒤 python.exe: 남음/없음 (몇 초 뒤)
6 llm-check: api ?, claude ?, opencode ?
7 record: 성공/실패
8 guide: 성공/실패 (막힌 지시)
9 PyRunner로 실행: (메시지 창 내용)
```
