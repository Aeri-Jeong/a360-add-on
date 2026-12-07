class A360KitError(Exception):
    """a360kit 기본 예외."""


class ContractError(A360KitError):
    """입력 파일, 진입점 등 실행 규약 위반. 과제 코드 문제가 아니라 실행 설정 문제."""


class ScreenMismatchError(A360KitError):
    """기대한 화면이 아님. 앞 단계에서 잘못 선택해 엉뚱한 화면으로 들어온 경우를 그 자리에서 멈추게 한다."""

    def __init__(self, message: str, expected: dict | None = None, actual: dict | None = None):
        super().__init__(message)
        self.expected = expected or {}
        self.actual = actual or {}


class BusinessError(A360KitError):
    """업무 규칙상 예상된 실패 (예: 조회 결과 없음). 재시도 대상이 아님을 표시."""

    def __init__(self, message: str, code: str = "BUSINESS"):
        super().__init__(message)
        self.code = code
