# 작업 지시서: 사내 A360 패키지 정보로 변환기 지원 범위 점검 (사내 LLM용)

- 문서 버전: 2 (2026-12-08, jar를 내려받지 않고 GlobalCache 폴더에서 읽도록 바꿈) / 필요한 공통 코드 버전: `VERSION` 0.1.1 이상
- 읽는 사람: 회사 안 PC에서 이 저장소 폴더를 열고 일하는 LLM
- 사람(사용자)이 준비해 주는 것: 없어도 시작할 수 있음. 있으면 Control Room 패키지 목록, 다른 PC(Runner)의 GlobalCache 폴더 복사본

---

## 0. 이 문서를 읽는 LLM에게 (먼저 끝까지 읽는다)

### 0-1. 일하는 방식
1. **판단하지 않는다.** 이 문서에 적힌 명령, 파일, 문구를 그대로 쓴다. 문서에 없는 일은 하지 않는다.
2. 단계는 **1단계부터 번호 순서대로** 한다. 단계를 건너뛰거나 합치지 않는다.
3. 각 단계는 `입력 → 할 일 → 기대 결과 → 확인 → 실패하면` 순서로 되어 있다. "확인"이 맞지 않으면 다음 단계로 가지 않는다.
4. 문서에 **"멈춤"**이라고 적힌 곳에 오면, 그 자리에서 일을 멈추고 아래 0-3 형식으로 사용자에게 보고한 뒤 답을 기다린다.
5. 이 문서에 적히지 않은 상황(예상 못 한 오류, 기대 결과와 다른 숫자, 파일이 없음 등)도 모두 **멈춤**이다. 추측해서 고치거나 다른 방법을 찾지 않는다.
6. 각 단계를 마치면 사용자에게 한 줄로 알린다: `N단계 완료: <확인 결과 한 줄>`.

### 0-2. 하면 안 되는 일
- `inhouse/` 밖의 파일(공통 코드: `converter/`, `a360kit/`, `launcher/`, `selector-store/`, `task-template/`, `handoff/`, `README.md`, `CLAUDE.md`, `VERSION` 등)을 **고치지 않는다.** 이 작업에서 만드는 파일은 모두 `inhouse/packages/` 아래에 둔다.
- 변환기에 새 변환 규칙을 직접 만들지 않는다. 필요한 변경은 전달 메모(9단계)에 말로 적는 것까지만 한다.
- `pip install`, 인터넷 접속, 파일 업로드를 하지 않는다. jar 파일을 다른 곳으로 복사하거나 git에 올리지 않는다 (`inhouse/`는 `.gitignore`에 있어 올라가지 않는다. 이 설정도 바꾸지 않는다).
- bot을 내보내거나 bot JSON을 다루지 않는다. 사내 bot 변환 테스트는 사용자가 직접 할 일이며 이 문서의 범위가 아니다.
- 비밀번호, 토큰, 계정 이름, 서버 주소를 어떤 파일에도 쓰지 않는다.

### 0-3. 멈춤 보고 형식 (그대로 채워서 보낸다)
```
[멈춤] N단계 - <단계 이름>
- 무엇을 하다가: 
- 기대한 것: 
- 실제로 나온 것: (오류 메시지는 첫 5줄만)
- 지금까지 만든 파일: 
- 사용자에게 필요한 것: (이 문서의 "실패하면"에 적힌 요청을 그대로)
```
사용자가 답하면 **멈춘 단계의 처음부터** 다시 한다.

### 0-4. 명령 실행 규칙
- 모든 명령은 **저장소 맨 위 폴더**(이 문서가 `handoff/PACKAGES_TASK.md`로 보이는 폴더)에서 실행한다. 폴더를 옮기는(`cd`) 명령은 쓰지 않는다.
- 명령은 문서에 적힌 글자 그대로 쓴다. 경로의 `/`는 Windows에서도 그대로 동작하므로 바꾸지 않는다.
- `python`이 없다는 오류가 나면 `python` 대신 `py`로 **한 번만** 다시 실행한다. 그래도 안 되면 멈춤 (0단계의 실패 참고).

---

## 배경 (왜 하는지, 짧게)

- 변환기(`converter/`)는 A360 bot JSON의 각 액션을 `(패키지 이름, 명령 이름)`으로 찾아 Python으로 바꾼다. 규칙은 `converter/src/a360convert/convert.py`와 `web.py`의 `@handles("패키지", "명령")`, 조건은 `@condition(...)`에 있다. 규칙이 없으면 `# TODO(convert)`와 `NotImplementedError`가 남는다.
- 규칙은 각 명령의 **속성 이름**(예: String.split의 `sourceString`, `delimiter`)을 읽는다. 사내 패키지 버전에서 속성 이름이 다르면 변환은 되지만 값이 빠질 수 있다.
- 변환기는 공개 샘플(2021~2023년 패키지 버전)로만 만들었다. 그래서 **사내 패키지 이름·버전·jar 안의 명령/속성 목록**과 맞춰 봐야 한다.
- 도구 `converter/src/a360convert/packages.py`가 이 비교를 기계적으로 한다:
  - `catalog`: jar 안의 패키지 설명 JSON(보통 `package.json`)에서 명령·조건·속성 이름을 뽑아 `catalog.json`으로 저장
  - `check`: 카탈로그와 변환기 규칙을 비교해 `coverage.json`(자세히)과 `summary.md`(숫자 요약)를 만든다
- jar 구조: A360 패키지 jar는 맨 위에 `package.json`이 있고 그 안에 `name`, `packageVersion`, `commands`(명령마다 `attributes`, `minimumBotAgentVersion`)가 있다. 공개된 A360 SDK 패키지 jar로 바깥에서 확인했다.
- 알려진 사실: Runner의 Bot Agent 버전은 **21.250**. Python Script 패키지 설치 조건(Bot Agent 21.118 이상)은 충족한다.

---

## 만들어지는 파일 (작업이 끝났을 때 이렇게 되어 있어야 한다)

```
inhouse/packages/
  jars/               1단계  다른 PC의 GlobalCache 복사본 (있을 때만, 읽기만 한다)
  packages.csv        2단계  Control Room 패키지 목록 (있을 때만)
  catalog.json        4단계  jar에서 뽑은 명령·속성 목록
  check/coverage.json 5단계  비교 결과 (자세히)
  check/summary.md    5단계  비교 결과 (숫자 요약)
  REPORT.md           7단계  사람이 읽는 결과 보고서
  export_candidates.md 8단계 바깥에 보낼 수도 있는 명령·속성 목록 (사용자가 허락할 때만 반출)
```

---

## 0단계. 준비 확인

**입력**: 없음

**할 일**: 아래를 순서대로 확인한다.
1. 저장소 맨 위 폴더에 `README.md`, `VERSION`, `converter/`, `handoff/PACKAGES_TASK.md`가 있는지 본다.
2. `VERSION` 파일의 값을 읽는다.
3. `converter/src/a360convert/packages.py` 파일이 있는지 본다.
4. 명령 실행: `python --version`
5. 명령 실행: `python -m pytest --version`
6. `inhouse/` 폴더가 있는지 본다.

**기대 결과**
- 1, 3: 모두 있음
- 2: `0.1.1` 이상 (예: 0.1.1, 0.1.2, 0.2.0)
- 4: `Python 3.10` 이상
- 5: `pytest 숫자` 가 나오거나, "No module named pytest" 오류
- 6: 있음

**확인 후 할 일**
- 5에서 pytest가 있으면 다음 명령을 실행한다: `python -m pytest -q converter/tests/test_packages.py`
  - 기대 결과: 마지막 줄이 `3 passed`
  - pytest가 없으면 이 테스트는 건너뛰고, 작업일지에 "pytest 없음, 도구 테스트 건너뜀"이라고 적는다. 멈추지 않는다.
- 6에서 `inhouse/`가 없으면 `CLAUDE.md`의 "3. 작업을 시작할 때" 1번을 먼저 그대로 한다(금지어 질문 포함). 그다음 이 단계를 처음부터 다시 한다.
- 모두 맞으면 `inhouse/packages/` 폴더를 만든다(이미 있으면 그대로 둔다).

**실패하면**
| 증상 | 할 일 |
| --- | --- |
| 1 또는 3의 파일이 없음, 또는 `VERSION`이 0.1.1보다 낮음 | 멈춤. 사용자에게 요청: "공통 코드 0.1.1 이상을 새로 받아 덮어써 주세요." |
| `python`, `py` 둘 다 실행 안 됨 / 3.10보다 낮음 | 멈춤. 사용자에게 요청: "Python 3.10 이상을 설치하거나 실행 방법을 알려 주세요." |
| 테스트가 `3 passed`가 아님 | 멈춤. 실패한 테스트 이름과 오류 첫 5줄을 보고한다. 도구 파일을 고치지 않는다. |

---

## 1단계. jar 위치 찾기 (내려받지 않는다)

A360은 bot을 실행한 PC의 **GlobalCache 폴더**에 그 bot이 쓴 패키지 jar를 저장해 둔다. 그래서 jar를 하나씩 내려받지 않고 이 폴더를 그대로 읽는다. 이 폴더에 있는 패키지가 곧 **사내 bot이 실제로 쓰는 패키지**다.

**입력**: 없음

**할 일**
1. 이 PC에 `C:/ProgramData/AutomationAnywhere/GlobalCache` 폴더가 있는지 본다.
2. 있으면, 그 폴더 안(하위 폴더 포함)의 `.jar` 파일 개수를 센다. 파일을 열거나 옮기거나 지우지 않는다.
3. `inhouse/packages/jars/` 폴더가 없으면 만든다. 그 안(하위 폴더 포함)의 `.jar` 파일 개수도 센다. (사용자가 다른 PC, 예를 들어 Runner의 GlobalCache 폴더를 통째로 복사해 넣어 둘 수 있는 곳이다.)
4. 사용자에게 아래 문장을 그대로 보내고 답을 기다린다:
   > "이 PC의 GlobalCache에서 jar N개, inhouse/packages/jars에서 jar M개를 찾았습니다. Runner 같은 다른 PC의 C:\ProgramData\AutomationAnywhere\GlobalCache 폴더를 inhouse\packages\jars 아래에 PC별 폴더로 복사해 넣으시면 함께 점검합니다. 더 넣을 것이 없으면 '진행', 넣은 뒤에는 '넣었어'라고 말씀해 주세요."
5. 답이 "넣었어"면 이 단계를 처음부터 다시 한다. "진행"이면 2단계로 간다.

**기대 결과**: N + M이 1 이상

**결정해 둔 것**: 4·5단계에서 읽을 폴더(이하 **jar 폴더**)는 아래 표로 정한다.
| N | M | jar 폴더 |
| --- | --- | --- |
| 1 이상 | 0 | `C:/ProgramData/AutomationAnywhere/GlobalCache` |
| 0 | 1 이상 | `inhouse/packages/jars` |
| 1 이상 | 1 이상 | 둘 다. 4단계를 두 번 실행한다 (4단계 참고) |

**실패하면**
| 증상 | 할 일 |
| --- | --- |
| N과 M이 모두 0 | 멈춤. 사용자에게 요청: "bot을 실행한 적이 있는 PC의 C:\ProgramData\AutomationAnywhere\GlobalCache 폴더를 inhouse\packages\jars 아래에 복사해 주세요." |
| GlobalCache 폴더를 읽을 권한이 없다는 오류 | 그 폴더는 N=0으로 본다. 사용자에게 "GlobalCache 폴더를 읽을 권한이 없습니다. 폴더를 inhouse\packages\jars 아래에 복사해 주시면 그걸 읽겠습니다."라고 알리고 4번으로 간다 |

---

## 2단계. 패키지 목록 파일 만들기 (`packages.csv`, 있을 때만)

Control Room의 패키지 목록(이름과 버전)이 있으면 jar와 대조할 수 있다. **없어도 된다.** 목록이 549개처럼 길어도 그대로 붙여 넣으면 된다.

**할 일**
1. 사용자에게 다음 문장을 그대로 보낸다:
   > "Control Room 패키지 목록(이름과 버전)을 붙여 넣어 주시면 jar와 대조합니다. 목록 없이 진행하려면 '목록 없음'이라고 말씀해 주세요."
2. 답이 "목록 없음"이면 파일을 만들지 않고 3단계로 간다. 5단계에서 `--list` 없는 명령을 쓴다.
3. 목록을 받으면 `inhouse/packages/packages.csv`로 저장한다. 형식은 정확히 아래와 같다.
   ```
   name,version,in_use
   Python Script,2.18.0-20250101-000000,
   String,3.5.0-20240101-000000,
   ```
   - 첫 줄은 반드시 `name,version,in_use`
   - `name`: 화면에 보이는 패키지 이름을 **글자 그대로** (대소문자, 띄어쓰기 바꾸지 않음)
   - `version`: 화면에 보이는 버전을 **글자 그대로**. 같은 패키지에 버전이 여러 개 보이면 줄을 여러 개 만든다
   - `in_use`: 비워 둔다 (실제로 쓰는 패키지는 GlobalCache로 알 수 있으므로)
   - 이름에 쉼표(`,`)가 있으면 그 이름을 큰따옴표로 감싼다 (`"이름, 부분"`)
   - 파일은 UTF-8로 저장한다
4. 사용자에게 `2단계 완료: 패키지 N줄`이라고 알린다. 이름이나 버전을 구분할 수 없는 줄이 있었으면 그 줄을 **넣지 않고** 그대로 보여 준다 (멈추지 않는다).

---

## 3단계. (비워 둠)

이 단계는 없다. 4단계로 간다. (이전 판의 단계 번호를 유지하기 위해 남겨 둔 칸이다.)

---

## 4단계. jar에서 명령·속성 목록 뽑기 (`catalog.json`)

**입력**: 1단계에서 정한 jar 폴더

**할 일**: 1단계 표에 따라 아래 셋 중 **하나**만 실행한다.
- jar 폴더가 GlobalCache 하나:
```
python converter/src/a360convert/packages.py catalog C:/ProgramData/AutomationAnywhere/GlobalCache -o inhouse/packages/catalog.json
```
- jar 폴더가 `inhouse/packages/jars` 하나:
```
python converter/src/a360convert/packages.py catalog inhouse/packages/jars -o inhouse/packages/catalog.json
```
- 둘 다:
```
python converter/src/a360convert/packages.py catalog C:/ProgramData/AutomationAnywhere/GlobalCache inhouse/packages/jars -o inhouse/packages/catalog.json
```

**기대 결과**: 화면에 아래 모양의 JSON이 나오고 `inhouse/packages/catalog.json`이 생긴다.
```
{
  "jar_files": 120,
  "read_ok": 85,
  "read_failed_count": 35,
  "read_failed": ["...", "..."]   (앞 20개만 보인다)
}
```
- GlobalCache에는 패키지가 아닌 보조 jar(라이브러리)도 섞여 있다. 그래서 `read_failed_count`가 크고 명령이 종료 코드 1로 끝나는 것은 **정상**이다.

**확인**: `read_ok`가 1 이상이면 5단계로 간다.

**실패하면**
| 증상 | 할 일 |
| --- | --- |
| `read_ok`가 0 | 멈춤. `catalog.json`을 열어 처음 3개 항목의 `jar`, `error`, `json_files` 값을 그대로 보고한다. 사용자에게 요청: "jar 안의 구조가 예상과 다릅니다. 이 보고를 바깥 Claude에게 전달해 주세요." (도구를 고치지 않는다) |
| `폴더가 없습니다` 출력 | 1단계로 돌아간다 |
| 그 밖의 오류(Traceback 등) | 멈춤. 오류 마지막 5줄을 보고한다 |

---

## 5단계. 변환기와 비교 (`check/`)

**입력**: `catalog.json`, `packages.csv`(2단계에서 만들었을 때만)

**할 일**: `packages.csv`가 있으면 첫 번째, 없으면 두 번째 명령을 실행한다.
```
python converter/src/a360convert/packages.py check --catalog inhouse/packages/catalog.json --list inhouse/packages/packages.csv -o inhouse/packages/check
```
```
python converter/src/a360convert/packages.py check --catalog inhouse/packages/catalog.json -o inhouse/packages/check
```

**기대 결과**
- 화면에 `# 패키지 점검 요약`으로 시작하는 표가 나온다.
- `inhouse/packages/check/coverage.json`, `inhouse/packages/check/summary.md` 두 파일이 생긴다.

**확인**: 두 파일이 모두 있으면 6단계로 간다.

**실패하면**
| 증상 | 할 일 |
| --- | --- |
| `packages.csv 첫 줄은 name,version,in_use 여야 합니다` | 2단계 3번의 형식으로 `packages.csv` 첫 줄만 고치고 이 단계를 다시 한다. 두 번째도 같으면 멈춤 |
| `UnicodeDecodeError` | `packages.csv`를 UTF-8로 다시 저장하고 이 단계를 다시 한다. 두 번째도 같으면 멈춤 |
| 그 밖의 오류 | 멈춤. 오류 마지막 5줄을 보고한다 |

---

## 6단계. Python Script와 Bot Agent 조건 기록

**입력**: `check/coverage.json`의 `python_script` 항목

**할 일**: `python_script` 값을 읽고 아래 표대로 결론 문장을 고른다. 다른 문장을 만들지 않는다.

| `python_script` 값 | 결론 문장 |
| --- | --- |
| `null` | "Python Script jar 없음 - 확인 불가" |
| `meets_min`이 `true` | "Python Script <version> - 기준(2.17.1 이상) 충족" |
| `meets_min`이 `false` | "Python Script <version> - 기준(2.17.1 이상) 미달" |

그리고 Bot Agent는 항상 이 문장을 쓴다: "Bot Agent 21.250 - Python Script 설치 조건(21.118 이상) 충족".

마지막으로 `summary.md`의 "Bot Agent 21.250보다 높은 버전이 필요한 명령: N개" 줄을 그대로 옮긴다. N이 1 이상이면 coverage.json의 각 패키지 `needs_newer_bot_agent` 값을 보고서 3절에 적는다 (판단하지 않는다).

추가로, `python_script.commands`의 **명령 이름 목록**을 그대로 옮겨 적는다 (7단계 보고서 3절).

**확인**: 결론 문장 2개가 정해졌으면 7단계로 간다.

**실패하면**: `meets_min`이 `false`여도 멈추지 않는다. 7단계 보고서와 9단계 메모에 그대로 적는다 (조치는 바깥 Claude와 사용자가 정한다).

---

## 7단계. 결과 보고서 쓰기 (`REPORT.md`)

**입력**: `check/coverage.json`, `check/summary.md`, 4단계·6단계 결과

**할 일**: `inhouse/packages/REPORT.md`를 아래 틀 그대로 만든다. `<...>` 자리만 coverage.json 값으로 채운다. 값이 없으면 "없음"이라고 쓴다. 해석, 추천, 원인 추측은 쓰지 않는다.

```markdown
# 사내 A360 패키지 점검 결과

- 날짜: <오늘 날짜 YYYY-MM-DD>
- 공통 코드 버전: <VERSION 값>
- 패키지 목록: <packages.csv 줄 수, 없으면 "없음"> / jar 폴더: <1단계에서 정한 폴더> / jar: <jar_files>개 / 읽은 패키지 jar: <read_ok>개

## 1. 요약
<check/summary.md 내용을 그대로 붙여 넣는다>

## 2. 읽지 못한 jar
<coverage.json의 jar_errors 개수> (GlobalCache의 보조 jar는 원래 읽히지 않는다. 이름은 적지 않는다)

## 3. Python Script / Bot Agent
- <6단계 결론 문장 1>
- <6단계 결론 문장 2>
- <summary.md의 "Bot Agent 21.250보다 높은 버전이 필요한 명령" 줄>
- (N이 1 이상일 때) <패키지>: <needs_newer_bot_agent, 쉼표로>
- Python Script 명령: <python_script.commands의 이름들, 쉼표로>

## 4. 목록과 jar 대조
- 목록에 있으나 jar 없음: <listed_without_jar>
- jar는 있으나 목록에 없음: <jar_not_in_list>
- 버전 불일치: <version_mismatch: 줄마다 "- 이름: 목록 X / jar Y">
- 같은 패키지 jar가 여러 버전: <multiple_versions: 줄마다 "- 이름: 버전들"> (비교는 가장 높은 버전 기준)

## 5. 변환기가 아는데 사내 jar에서 못 찾은 패키지 이름
<converter_packages_missing_in_catalog: 줄마다 "- 이름">
(jar를 안 넣었거나, 사내에서는 패키지 이름이 다를 수 있다. 어느 쪽인지 판단하지 않는다)

## 6. 패키지별 미지원 명령 (패키지 이름 순)
### <패키지 이름> <버전>
- 미지원 명령(<개수>): <commands_unsupported, 쉼표로>
- 미지원 조건(<개수>): <conditionals_unsupported, 쉼표로>
- 변환기 규칙은 있으나 이 버전에 없는 명령: <commands_rule_not_in_catalog>

## 7. 속성 이름 불일치 (변환기가 읽는 속성이 사내 버전에 없음)
<attribute_drift가 있는 패키지마다, 항목마다 한 줄>
- <패키지> <kind> <name>: 변환기가 찾는 속성 "<missing>" 없음 / 이 버전의 속성: <available, 쉼표로> / 규칙 위치: <rule>
(일부는 선택 속성이라 문제가 아닐 수 있다. 판단하지 않고 그대로 적는다)
```

**확인**: 파일을 다 쓴 뒤, 6절의 패키지 수가 coverage.json `packages` 중 `commands_unsupported` 또는 `conditionals_unsupported`가 비어 있지 않은 패키지 수와 같은지 센다. 같으면 8단계로 간다. 다르면 빠진 패키지를 채운다.

---

## 8단계. 반출 후보 목록 만들기 (만들기만 하고, 내보내는 결정은 사용자)

바깥 Claude가 미지원 명령의 변환 규칙을 만들려면 **명령 이름과 속성 이름**이 필요하다. 이것은 A360 제품의 일반 정보지만, 회사 밖으로 보낼지는 **사용자가 정한다.**

**할 일**
1. `inhouse/packages/export_candidates.md`를 만든다. 대상은 coverage.json `packages` 중 미지원 명령이 있는 모든 패키지다 (GlobalCache에서 읽었으므로 모두 사내 bot이 쓰는 패키지다).
2. 형식 (한 명령에 한 줄, catalog.json의 값을 그대로):
   ```
   # 반출 후보: 미지원 명령의 이름과 속성 (A360 제품 정보)
   <패키지 이름> <버전> | <명령 이름> | <속성 이름1>:<타입>, <속성 이름2>:<타입>, ...
   ```
   - 명령의 label(화면 표시 이름)은 넣지 않는다. 회사에서 만든 사용자 정의 패키지로 보이는 것(이름에 회사·부서·시스템 이름이 들어 있거나 `inhouse/금지어.txt`의 단어가 들어 있는 것)은 **넣지 않고** 파일 맨 아래에 "사내 패키지로 보여 뺌: N개"라고만 적는다.
3. 사용자에게 다음 문장을 그대로 보내고 **멈춘다**:
   > "inhouse/packages/export_candidates.md에 미지원 명령 N개의 이름과 속성 목록을 만들었습니다. 이 목록을 회사 밖(바깥 Claude)에 보내도 되는지 확인해 주세요. 보내면 바깥 Claude가 변환 규칙을 정확히 만들 수 있습니다. '보내도 돼' / '안 돼' 중 하나로 답해 주세요."
4. 답에 따라:
   - "보내도 돼": 9단계 메모의 F칸에 "반출 후보 목록 별도 전달 예정"이라고 쓴다. 파일 전달은 사용자가 한다.
   - "안 돼" 또는 다른 답: 9단계 메모에 개수만 쓴다. 파일은 그대로 `inhouse/`에 둔다.

---

## 9단계. 작업일지와 전달 메모

**할 일**
1. `inhouse/memos/작업일지.md` 맨 아래에 `CLAUDE.md` "4. 작업일지" 형식으로 한 항목을 쓴다. 제목은 `사내 A360 패키지 점검 (PACKAGES_TASK)`.
2. 사용자에게 "전달 메모를 만들까요?"라고 묻는다. "응"이면 `.claude/commands/handoff.md` 절차(= `/handoff`)를 그대로 따른다. 이번 메모의 칸에는 아래 문장을 **이 형식대로** 넣는다 (40줄, 1,500자 제한 안에서. 넘치면 D칸의 '하' 항목부터 다음 메모로 미룬다).

| 칸 | 넣을 내용 (형식) |
| --- | --- |
| A | `패키지 점검 지시서(PACKAGES_TASK) 1~8단계 수행` |
| B | `점검목록 Bot Agent 버전 - 21.250 - 조건 충족` / `Python Script - <버전> - 기준 충족 또는 미달` / `패키지 jar - <read_ok>개 읽음, 목록 <packages.csv 줄 수 또는 없음>` / `Bot Agent보다 높은 버전 필요 명령 - <N>개` / 미지원 명령 수가 많은 순서로 최대 8개 패키지만 `<패키지> <버전> - 명령 지원 <a>/<b>, 조건 <c>/<d>, 속성 불일치 <e>` |
| C | 읽지 못한 jar가 있으면 `converter 패키지 도구 - jar <개수>개 읽기 실패 - <error 문구>`. 없으면 "없음" |
| D | 미지원 명령이 많은 순서로 최대 5개 패키지마다 `converter - <패키지> 미지원 명령 <개수>개 변환 지원 - 사내 bot 사용 패키지 - 상`. 속성 불일치가 있으면 `converter - <패키지>.<명령> 속성 이름 불일치(<missing>) 확인 - 사내 버전에서 이름이 다름 - 중`. 5절 이름 못 찾은 패키지가 있으면 `converter - 사내 jar에 없는 패키지 이름 <목록> 확인 - 이름이 다를 수 있음 - 중` |
| E | `inhouse/hotfixes.md` 기준 (이 작업에서는 임시 수정을 하지 않는다) |
| F | 8단계 답이 "보내도 돼"면 `반출 후보 목록(미지원 명령 이름·속성) 별도 전달 예정, 받을 형식 괜찮은지?`. 아니면 "없음" |
| G | `사용자: 사내 bot으로 변환 테스트` |

3. 메모에는 jar 파일 이름, 폴더 경로, 회사에서 만든 패키지 이름을 쓰지 않는다. 패키지 이름은 A360 기본 패키지 이름(예: String, Excel_MS, Universal Web Automation)만 쓴다.
4. `python handoff/check_memo.py <메모 파일>`이 "통과"가 나올 때까지 `.claude/commands/handoff.md` 5번대로 고친다.

**완료**: 사용자에게 다음을 보낸다.
```
패키지 점검을 마쳤습니다.
- 결과 보고서: inhouse/packages/REPORT.md
- 반출 후보: inhouse/packages/export_candidates.md (반출 여부: <8단계 답>)
- 전달 메모: <만들었으면 파일 이름, 아니면 "만들지 않음">
```

---

## 부록 A. 자주 나올 질문과 정해 둔 답

| 상황 | 정해 둔 답 |
| --- | --- |
| 같은 패키지가 목록에 여러 버전 | 줄을 여러 개 쓴다. 비교는 도구가 jar 중 가장 높은 버전으로 한다 |
| 목록 버전과 jar 버전이 다름 | 고치지 않는다. 보고서 4절에 그대로 적는다 |
| 사용자 정의(회사 제작) 패키지 jar가 섞여 있음 | 4·5단계는 그대로 진행. 8단계 반출 후보와 9단계 메모에서만 뺀다 |
| GlobalCache에 같은 패키지 여러 버전 | 정상이다. 도구가 가장 높은 버전으로 비교하고 보고서 4절에 버전 목록을 적는다 |
| 사용자가 jar를 인터넷에서 내려받자고 함 | 이 작업에서는 내려받지 않는다. GlobalCache로 충분하다고 답한다 |
| 미지원 명령이 아주 많음 (예: 수백 개) | 정상이다. 보고서에는 그대로 적고, 메모에는 9단계 표의 개수 제한만 지킨다 |
| 사용자가 이 문서에 없는 일을 시킴 | 이 작업을 끝낸 뒤 따로 한다고 답하고, 먼저 이 작업을 마친다. 사용자가 "지금 해"라고 하면 그 말을 따른다 |
| 도구 결과가 이상해 보임 | 도구를 고치지 않는다. 보고서에 그대로 적고, 메모 C칸에 "패키지 도구 결과 확인 필요 - 어떤 점이"로 적는다 |
