# A360 Python 전환 코드

| 폴더 | 내용 | 확인한 것 |
| --- | --- | --- |
| `a360kit/` | 모든 과제가 쓰는 공통 라이브러리. 실행 규약, step, 로그, 실패 기록, 사내 LLM, 셀렉터 조회(파일/API), 브라우저(Playwright, Edge 지원), 셀렉터 자동 복구, 데스크톱(pywinauto), 실패 진단 | 테스트 24개 통과, Windows 전용 1개 건너뜀 (실제 브라우저 포함). 데스크톱은 로직만 확인, 실제 Windows 조작은 미확인 |
| `a360-package/` | 자체 A360 패키지 PyRunner (`dist/PyRunner-0.1.0.jar`). 기본 Python Script 대신 bot 1줄로 launcher나 .py 실행. 입력은 사전·자격 증명, 결과는 사전 | 테스트 7개 통과 (실제 Python 프로세스, 한글, 20만 자 입력, 자격 증명, 시간 초과, 실제 launcher). Control Room 업로드는 미확인 |
| `launcher/` | PyRunner 런처. 자체 패키지에서 `--stdin`으로 호출 (공식 Python Script 액션 방식도 유지). 승인 태그 소스 받기(`latest`면 최신 정식 Release), venv, 하위 프로세스 실행, 타임아웃, 실행 기록 공용 폴더 업로드, Edge 기본 설정 | 테스트 8개 통과. 가짜 GitHub 서버로 최신 Release 선택, a360kit wheel 설치, 실패 기록 업로드까지 한 번에 확인 |
| `task-template/` | 새 과제 저장소 템플릿 + 배포 전 규정 검수 (policy.yaml, check.py, GitHub Actions) | 테스트 4개 통과 |
| `converter/` | A360 taskbot JSON -> Python 변환기 (`python -m a360convert bot.json -o out/ --system ERP`). Recorder 셀렉터는 저장소 키와 자동 복구 지문 형식으로 바로 저장. 사내 패키지 jar와 변환기 지원 범위 비교 도구(`python -m a360convert.packages`, 절차는 `handoff/PACKAGES_TASK.md`) | 테스트 20개 통과, 2개는 이 환경에 Playwright·a360kit이 없어 건너뜀. 패키지 도구는 가짜 jar로만 확인. 공개 샘플 4개 변환, 변환 결과를 모의 쇼핑몰에서 끝까지 실행, Recorder 캡처(웹·데스크톱) 키·지문 변환 |
| `studio/` | 새 과제 개발 도구. 화면 시연 녹화(`record`) 또는 말로 지시하며 LLM이 한 단계씩 실행(`guide`)해서 과제 폴더를 만든다. LLM은 자동 연결(사내 API -> PC의 Claude Code -> opencode -> 채팅창 붙여 넣기), 안 될 때만 설정 파일. 사용법은 `studio/README.md` | 테스트 10개 통과. 모의 쇼핑몰에서 녹화 -> 생성 -> 생성된 코드 실행까지, 가짜 LLM 서버로 API·Claude Code·opencode 실제 호출 확인. 사내 화면, 사내 LLM은 미확인 |
| `selector-store/` | 셀렉터 저장소. DB 스키마(PostgreSQL, 시험용 SQLite) + 조회 API 서버 + 승인 화면 | 테스트 6개가 SQLite, PostgreSQL 16 양쪽에서 통과. 승인 화면 브라우저 확인 |
| `samples/bot-json/` | 공개 저장소에서 모은 A360 bot JSON 샘플 6개 | |
| `handoff/`, `CLAUDE.md`, `.claude/commands/` | 회사 안 Claude Code가 작업일지를 쓰고 `/handoff`로 짧은 전달 메모를 만드는 설정. 사용법은 `handoff/GUIDE.md` | 메모 점검 스크립트(`handoff/check_memo.py`) 수동 확인 |

공통 코드 버전은 `VERSION` 파일에 있다. 회사 전용 코드와 메모는 `inhouse/`에만 두며 이 폴더는 저장소에 올라가지 않는다(`.gitignore`).

사내에서 아직 확인하지 못한 것: 실제 Control Room에서의 PoC bot 실행, 사내 LLM API 형식, 사내 bot JSON 변환률, 실제 사내 화면에서의 자동 복구, Windows 데스크톱 조작.

## 전체 흐름

0. **새 과제**: `python -m a360studio record|guide --url 시작주소 --system ERP -o 과제폴더` -> 변환 결과와 같은 모양의 과제 폴더 (아래 2번부터 같음)
1. **변환**: `python -m a360convert bot.json -o 과제폴더/ --system ERP` -> `main.py`, `selectors.json`, `conversion_report.json`. Recorder 셀렉터는 `ERP.login.user_id` 같은 저장소 키로 저장되고, 코드에는 그 키를 쓴 제안 코드가 주석으로 남는다
2. **셀렉터 등록**: `python -m selector_api.import_selectors 과제폴더/selectors.json --api http://저장소주소` -> 승인 화면(`/admin`)에서 승인
3. **검수와 배포**: 과제 저장소에 PR -> 규정 검사 통과 -> `release/x.y.z` 태그
4. **실행**: A360 bot -> PyRunner "Python 과제 실행" 액션 1줄 -> `launcher.py` -> 승인 태그 소스만 받아 실행 -> 결과 JSON. bot 인자의 `tag`를 `latest`로 두면 배포할 때마다 bot을 고치지 않아도 최신 정식 Release가 돈다
5. **화면이 바뀌었을 때**: a360kit이 2순위 후보, 그다음 지문으로 다시 찾음 -> 저장소에 제안이 쌓임 -> 사람이 승인하면 모든 과제에 반영
5-1. **엉뚱한 화면으로 들어갔을 때**: 클릭·선택 뒤 `page.expect(url=..., title=..., text=..., visible=..., value=(키, 값))`로 기대한 화면인지 확인하면 잘못 고른 단계에서 바로 `ScreenMismatchError`로 멈춘다. 확인을 넣지 않았어도 각 단계가 끝난 순간의 주소와 제목이 기록되고, launcher가 마지막 성공 실행의 기록을 실패 폴더에 `baseline.json`으로 넣어 두어 진단이 "처음 어긋난 단계"를 짚는다. 둘 다 실행 중 LLM을 쓰지 않는다
6. **실패했을 때**: launcher가 실행 기록을 공용 폴더(`artifact_share`)에 올린다. `python -m a360kit.diagnose --run-dir 공용폴더\저장소\실행번호 --source 과제소스` -> 원인, `fix.patch`, 셀렉터 수정안. 아무것도 자동으로 고치지 않으며 수정은 다시 3번을 거친다

## launcher 설정 (`launcher.config.json`)

| 항목 | 뜻 |
| --- | --- |
| `find_links` | a360kit 같은 사내 패키지 wheel을 둔 폴더(공용 폴더 가능). 사내 PyPI 미러에 올리지 못했을 때 쓴다 |
| `artifact_share` | 실행 기록을 올릴 공용 폴더. `공용폴더\저장소\실행번호`에 output.json, 로그, 스크린샷, HTML, trace가 복사된다. 크리덴셜이 든 input.json은 복사하지 않는다 |
| `share_on` | `failure`(기본), `always`, `never` |
| `share_keep_days` | 공용 폴더에서 이 일수가 지난 기록은 지운다 (기본 30) |
| `task_env` | 과제에 넘길 환경 변수. 기본값 `A360KIT_BROWSER_CHANNEL=msedge` (Runner에는 Playwright 내장 브라우저가 없으므로). Runner 환경 변수가 있으면 그쪽이 우선 |

- 공용 폴더의 스크린샷과 HTML에는 업무 화면이 그대로 담긴다. 폴더 권한을 과제 담당자와 운영자로 제한해야 한다.
- `tag: "latest"`는 검수 통과 정식 Release 중 가장 높은 버전을 고른다. GitHub에 닿지 않으면 그 Runner에 캐시된 최고 버전을 쓴다. 리뷰 승인이 곧 운영 반영이 되므로, 중요한 과제는 지금처럼 버전을 고정하는 편이 안전하다. 결과 JSON에 실제로 돈 버전(`tag`)과 요청 값(`requested_tag`)이 남는다.

## a360kit 배포 (사내 PyPI 미러 또는 공용 wheel 폴더)

과제의 `requirements.lock`에 `a360kit==0.1.0`이 있으므로, Runner가 a360kit을 받을 곳이 있어야 한다.

1. `a360kit/pyproject.toml`의 version을 올린다
2. `a360kit-v0.1.1` 태그를 push하면 `.github/workflows/publish.yml`이 테스트 후 wheel을 만들어 사내 미러(저장소 변수 `PYPI_UPLOAD_URL`)와 공용 폴더(`WHEEL_SHARE`)에 올린다
3. Actions를 못 쓰면 손으로: `pip wheel a360kit --no-deps -w dist` 후 `twine upload --repository-url <사내 업로드 주소> dist/*` 또는 `dist\*.whl`을 launcher `find_links` 폴더에 복사

주의: 사내 미러가 공개 PyPI를 대신 받아 주는(proxy) 방식이면, 누군가 공개 PyPI에 같은 이름(a360kit)으로 더 높은 버전을 올렸을 때 그쪽이 설치될 수 있다. 사내 전용(hosted) 저장소에 올리고 버전을 고정하거나, `find_links` 폴더만 쓰는 방식을 권한다.

## 셀렉터 저장소 서버

```
cd selector-store/server
pip install -e ".[postgres]"
set SELECTOR_DB_URL=postgresql://user:pw@host:5432/selectors      (시험은 sqlite:///selectors.db)
set SELECTOR_API_TOKEN=조회용토큰
set SELECTOR_API_ADMIN_TOKEN=승인용토큰
python -m selector_api --init-db
python -m selector_api --host 0.0.0.0 --port 8700
```

- Runner 쪽: 환경 변수 `A360KIT_SELECTOR_API_URL`, `A360KIT_SELECTOR_API_TOKEN`을 두고 과제 코드에서 `ApiSelectorProvider()` 사용. API가 잠깐 죽어도 마지막으로 받은 값으로 계속 돈다.
- 셀렉터는 제안 -> 승인으로만 바뀐다. 자동 복구 결과도 제안으로만 쌓인다.
- 서버는 HTTP로 뜬다. 사내에 띄울 때는 HTTPS를 처리하는 프록시(IIS, nginx 등) 뒤에 두어야 토큰이 평문으로 다니지 않는다.
- MySQL은 아직 지원하지 않는다 (`RETURNING` 문법 차이). MySQL로 정해지면 `db.py`, `store.py`를 손봐야 한다.

## 자동 복구 기준

- 일반 단계 0.75 이상, 중요 단계(`critical=True`: 제출, 승인 등) 0.90 이상, 2등과의 점수 차 0.12 이상일 때만 복구
- 애매하면 복구하지 않고 실패한다. 끄기: 환경 변수 `A360KIT_HEALING=off`
- 복구 기록은 실행 결과의 `healing` 항목과 `artifacts/healing.json`에 남는다

## 실패 진단

- 사내 LLM 설정: `A360KIT_LLM_BASE_URL`, `A360KIT_LLM_MODEL`, `A360KIT_LLM_API_KEY` (OpenAI 호환 형식 가정)
- LLM API를 아직 못 쓰면 `--no-llm`: `prompt.txt`가 만들어지고, 이 내용을 사내 LLM 채팅창에 붙여 넣으면 된다
- LLM에 보내기 전에 주민번호, 카드번호, 전화번호, 이메일, 토큰/비밀번호 형태를 가린다. 화면의 입력값은 보내지 않는다
- LLM 답은 그대로 믿지 않는다. 원문과 정확히 한 번 일치하는 코드 수정만 `fix.patch`로 만든다

## PoC bot 구성 (Control Room v.29)

1. Runner VDI에 Python 3.10 이상 설치, PATH 등록
2. `launcher/launcher.py`와 `launcher.config.json`(example 참고)을 Runner 공용 경로에 배치
3. 사내 GitHub 토큰을 Runner 환경 변수 `A360PY_GITHUB_TOKEN`에 등록 (또는 Credential Vault -> 인자 `github_token`)
4. bot: PyRunner 패키지(`a360-package/`)의 "Python 과제 실행 (launcher)" 1줄. 결과는 사전으로 받는다 (예전 방식: Python Script Open -> Execute function(run, 인자 JSON 문자열) -> 결과 파싱 -> Close)
5. 과제 저장소에서 `release/0.1.0` 태그를 만든 뒤 인자의 `tag`로 지정
6. a360kit wheel을 사내 미러 또는 `find_links` 폴더에 올리고(아래 'a360kit 배포'), 실행 기록용 공용 폴더를 만들어 `artifact_share`에 지정

## v.29 점검 목록

- [ ] Runner Bot Agent 버전 (Python Script 2.17.1 이상 설치 조건: Bot Agent 21.118+)
- [ ] 사내에서 사용 중인 A360 패키지 이름과 버전 (Administration -> Packages. Python Script, Browser, Recorder, Excel, Database, Email 등. 변환기 지원 범위와 Python Script 기능 판단에 필요)
- [ ] Execute function 인자 길이 제한 (JSON 문자열이 길 때)
- [ ] Credential Vault 값을 인자 JSON에 넣을 때의 처리 방식 (Insecure string 변환 필요 여부)
- [ ] REST API 응답 확인: `/v3/activity/list`, `/v3/activity/execution/{id}`, `/v2/repository/files/{id}/content`, `/v1/audit/messages/list`
- [ ] Runner에서 사내 GitHub API, PyPI 미러 접근
- [ ] 사내 GitHub에서 Actions(self-hosted 러너) 사용 가능 여부
