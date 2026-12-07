# A360 RPA Add-on

사내 A360 RPA를 더 적극적으로 활용하기 위한 add-on 작업물입니다.

| 폴더 | 내용 |
| --- | --- |
| `a360-python/` | A360 bot을 Python으로 옮겨 실행하는 공통 코드 (a360kit, 변환기, launcher, 셀렉터 저장소, 과제 템플릿). 자세한 내용은 `a360-python/README.md` |
| `architecture-page/` | 전체 구조 설명 페이지 (HTML) |
| `status-board/` | 진행 현황 보드 (HTML) |

사내 전용 정보(`inhouse/`, 실제 서버 주소, 토큰 등)는 이 저장소에 두지 않습니다. 코드의 주소는 모두 `example.internal` 같은 예시 값이고, 토큰은 환경 변수로만 받습니다.
