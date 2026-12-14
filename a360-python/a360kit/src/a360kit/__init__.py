"""a360kit: A360 Runner에서 실행되는 Python 과제의 공통 규약.

모든 과제 스크립트는 아래 형태를 따른다.

    from a360kit import task, step

    @task
    def run(ctx, inputs):
        with step("로그인"):
            ...
        return {"count": 12}
"""
from .context import TaskContext
from .errors import BusinessError, ContractError, DryRunStop, ScreenMismatchError
from .step import SkipItem, step
from .task import task

__all__ = ["task", "step", "TaskContext", "BusinessError", "ContractError", "DryRunStop", "ScreenMismatchError", "SkipItem"]
__version__ = "0.1.0"
