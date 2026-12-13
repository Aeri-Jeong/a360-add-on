# 사내 시험 순서: PyRunner 패키지 -> A360 스튜디오 앱(새 과제 개발 도구)

공통 코드 0.1.7 기준. 위에서부터 차례로 한다. 단계마다 **할 일 / 성공하면 / 실패하면 보낼 것**이 있다.
보낼 때 회사 이름, 서버 주소, 계정 이름은 지우고 보낸다.

이 문서에서 `<폴더>`는 ZIP을 푼 곳의 `a360-python` 폴더 전체 경로다.
(탐색기에서 그 폴더를 열고 위쪽 주소창을 클릭하면 나오는 글자. 예: `C:\a360\a360-add-on-main\a360-python`)

---

## 0. 준비

**할 일**
1. GitHub ZIP을 다시 받아 **지난번과 같은 위치에 덮어쓰기**로 푼다. 같은 위치면 설치(pip)를 다시 할 필요가 없다.
2. `<폴더>\VERSION` 파일을 메모장으로 열어 `0.1.7`인지 본다.
3. 명령 창(cmd)에서 `where python`을 입력해 나오는 첫 줄(예: `C:\Python311\python.exe`)을 메모해 둔다. 아래에서 "python 전체 경로"라고 부른다.

**성공하면**: VERSION이 0.1.7, python 전체 경로를 메모함.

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

> "Python 과제 실행 (launcher)" 시험은 사내 GitHub 과제 저장소, 토큰, a360kit 배포 준비가 필요해 이번에는 하지 않는다. 아래 10단계에서 같은 패키지로 스튜디오가 만든 과제를 대신 돌려 본다.

---

## 6. 스튜디오 앱 열기

**할 일**
1. `<폴더>`에서 명령 창(cmd)을 열고 (주소창에 `cmd` + Enter) 한 번만: `python -m a360studio shortcut`
2. 바탕화면에 생긴 **A360 스튜디오** 아이콘을 더블클릭한다.

**성공하면**: 주소창 없는 앱 창에 "새 과제 만들기" 화면이 뜬다.
**실패하면 보낼 것**: 아이콘이 안 생기면 1번의 명령 창 마지막 줄. 아이콘은 생겼는데 창이 안 뜨면, `<폴더>\studio\A360스튜디오_실행.bat`을 더블클릭해서 검은 창에 나온 글.

---

## 7. 스튜디오: LLM 연결

사내 LLM API 형식은 다른 도구(Demo2SkillStudio)에서 본 것을 넣어 두었다. **진짜 사내 형식과 같은지 여기서 확인한다.**

**할 일**
1. 사내 LLM API 키를 환경 변수로 한 번만 등록한다 (키는 파일에 저장하지 않기 위해). 명령 창에서:
   `setx A360STUDIO_INHOUSE_KEY 키값`
   그다음 스튜디오 앱 창을 닫고 1분 뒤 아이콘으로 다시 연다.
2. 앱 위쪽 **LLM 설정** -> **사내 형식** 칸에 사내 LLM API 주소, 모델 이름, 그리고 사내에서 받은 시스템 이름(send-system-name), 사용자 ID(user-id), 사용자 구분(user-type)을 넣는다. 키 칸에는 `A360STUDIO_INHOUSE_KEY`(이름)만 그대로 둔다.
3. **저장하고 연결 시험**.

**성공하면**: 아래에 초록색 `inhouse 연결됨`. 그러면 사내 형식이 맞는 것이다. (Claude Code나 opencode가 있으면 그 줄도 나온다)
**사내 형식이 실패하면**:
- 사내 LLM이 OpenAI 형식 주소(보통 `/v1`로 끝남)도 주면: `setx A360KIT_LLM_API_KEY 토큰값` 후 앱을 다시 열고, "사내 LLM API (OpenAI 호환)" 칸에 주소와 모델을 넣어 다시 시험한다.
- Claude Code나 opencode 줄이 초록이면 그것으로도 다음 단계를 할 수 있다.
**보낼 것**: 줄마다 초록/빨강, 빨간 줄의 `실패:` 뒤 문장 (주소, 키, ID는 지우고). 사내 형식이 실패했으면 사내 LLM 사용 안내서에 있는 요청 헤더 이름과 답 모양(값 말고 이름만)도.

---

## 8. 스튜디오: 시연 녹화

시험용 쇼핑몰(저장소에 들어 있는 가짜 쇼핑몰)로 한다. 사내 업무 화면은 아직 쓰지 않는다.

**할 일**
1. `<폴더>`에서 명령 창을 열고 아래를 실행한 뒤 **그 창은 닫지 않고** 둔다 (가짜 쇼핑몰 켜기).
   ```
   python -m http.server 8000 --directory converter\tests\fixtures\mockshop
   ```
2. 스튜디오 앱에서: 과제 이름 `shop_record`, 시작 주소 `http://127.0.0.1:8000/index.html`, 시스템 이름 `SHOP`, 저장할 폴더 `C:\a360test\shop_record` -> **시연 녹화로 만들기**.
3. 새로 열린 Edge에서: Username `standard_user`, Password `secret_sauce` -> Login -> 정렬 상자에서 `Price (high to low)` -> 첫 상품 **Add to cart** -> 왼쪽 위 장바구니 숫자 클릭. (앱 왼쪽에 조작이 하나씩 쌓이는지 본다)
4. 앱에서 **녹화 끝내고 코드 만들기**.
5. 결과 화면 오른쪽 **시험 실행**에 `standard_user` / `secret_sauce`를 넣고 **시험 실행**.

6. (7단계에서 초록이 하나라도 있을 때) 같은 결과 화면의 **LLM 초안 쓰기** 칸에 `로그인해서 가격 높은 순으로 정렬하고 첫 상품을 장바구니에 담은 뒤 장바구니로 간다. 장바구니가 비어 있으면 오류로 멈춘다.`라고 쓰고 **LLM 초안 쓰기**.
7. 바뀔 내용(diff)이 나오면 읽어 보고 **적용하고 시험 실행** (시험 계정은 5번과 같음).
8. 시험 실행이 실패하면 **LLM으로 실패한 단계 고치기** -> 다시 **적용하고 시험 실행**. 세 번까지 해 본다.

**성공하면**: 왼쪽 목록의 Password 줄이 `(비밀번호)`로 보이고, main.py에 `secret_sauce`가 없다. 5번 시험 실행 결과가 모두 초록, 마지막에 `시험 실행 성공`. 7, 8번 뒤에도 `시험 실행 성공`.
**실패하면 보낼 것**: 빨간 줄 내용, 또는 화면 오른쪽 아래에 뜬 알림 문장. LLM 초안이면 몇 번 고쳐서 성공했는지(또는 끝까지 실패), 실패한 단계 이름.

---

## 9. 스튜디오: 말로 지시하기

**할 일**
1. 앱 위쪽 **새 과제** -> 과제 이름 `shop_guide`, 시작 주소 같음, 시스템 이름 `SHOP`, 저장할 폴더 `C:\a360test\shop_guide` -> **말로 지시해서 만들기**.
2. 가운데 입력칸에 차례로:
   - `로그인해줘` -> 보내기 -> "이렇게 할게요" 카드가 나오면 값 칸에 아이디 `standard_user`, 비밀 값 `secret_sauce` -> **실행** -> 오른쪽 화면이 상품 목록이면 **맞아요, 단계에 넣기**
   - `가격 높은 순으로 정렬해줘` -> 보내기 -> 값을 물으면 `Price (high to low)` -> 실행 -> 맞아요
   - `첫 상품 장바구니에 담아줘` -> 보내기 -> 실행 -> 이번에는 **아니요, 버리고 되돌리기**
3. 아래 **코드 만들기** -> 결과 화면에서 시험 실행 (`standard_user` / `secret_sauce`).
4. (LLM 없이도 되는지) 단계 화면으로 돌아가서 오른쪽 **화면 요소 -> 불러오기** -> 아무 버튼의 **클릭**을 눌러 본다.

**성공하면**: 왼쪽에 단계 2개만 남고, 시험 실행 성공.
**실패하면 보낼 것**: 어느 지시에서 막혔는지, 화면 오른쪽 아래 알림 문장, "이렇게 할게요" 카드에 나온 내용.

---

## 10. 스튜디오가 만든 과제를 PyRunner로 실행

8단계에서 만든 과제를 A360 bot에서 돌린다. 쇼핑몰 명령 창(8단계 1번)은 켜 둔 채로 한다.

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
6 앱 열기: 성공/실패
7 LLM 연결: inhouse ?, api ?, claude ?, opencode ? (사내 형식 맞음/틀림)
8 시연 녹화 + 시험 실행: 성공/실패, LLM 초안: 성공/실패 (고친 횟수)
9 말로 지시하기 + 시험 실행: 성공/실패 (막힌 지시)
10 PyRunner로 실행: (메시지 창 내용)
```
