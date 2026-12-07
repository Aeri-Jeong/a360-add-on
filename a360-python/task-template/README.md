# A360 Python 과제 템플릿

새 과제 저장소는 이 폴더를 복사해서 시작한다.

| 파일 | 역할 |
| --- | --- |
| `main.py` | 진입점. `@task` 함수 1개, `step()`으로 단계 구분 |
| `requirements.lock` | 버전을 고정한 의존성 (`이름==버전`) |
| `VERSION` | 다음 릴리스 번호. 올려서 main에 머지하면 `release/<VERSION>` 태그가 생긴다 |
| `regulation/policy.yaml` | 사내 규정 검수 정책. 회사 규정에 맞게 수정 |
| `regulation/check.py` | 규정 검수 스크립트 (CI와 로컬 공통) |
| `.github/workflows/` | PR 검수, 릴리스 태그 생성 |

## 배포 흐름

1. 브랜치에서 작업 후 PR 생성
2. `regulation-check`가 자동 실행 (사내 규정, ruff, bandit, pip-audit, 테스트). 클릭·선택 뒤 화면 확인(`page.expect`)이 없으면 경고
3. 검수 통과 + 리뷰어 승인 후 main 머지
4. `release` 워크플로가 검수를 한 번 더 돌리고 `release/x.y.z` 태그와 Release 생성
5. A360 bot은 launcher 인자의 `tag`를 새 버전으로 바꿔야 실행 버전이 바뀐다

## 저장소 설정 (관리자 1회)

- main 브랜치 보호: PR 필수, 리뷰 1명 이상, `regulation-check / check` 필수 통과
- 태그 보호: `release/*`는 Actions 봇만 생성 가능
- Actions self-hosted 러너가 사내 PyPI 미러에 접근 가능해야 함

## 로컬 검수

```
pip install pyyaml
python regulation/check.py
```
