"""과제 템플릿. 시연 생성 툴, 변환기, 사람이 쓰는 코드 모두 이 형태를 따른다.

화면을 바꾸는 조작(클릭, 선택) 뒤에는 page.expect(...)로 기대한 화면인지 확인한다.
잘못 고른 메뉴로 몇 줄 더 진행하다가 엉뚱한 곳에서 실패하는 것을 그 자리에서 멈추게 한다.
"""
from a360kit import BusinessError, step, task


@task
def run(ctx, inputs):
    with step("입력 확인"):
        month = inputs.get("month")
        if not month:
            raise BusinessError("month 입력이 없습니다", code="NO_INPUT")

    with step("업무 처리"):
        # 예:
        # page = web.open(ctx, "https://erp.example.internal", selectors=provider)
        # page.click("ERP.menu.invoice")
        # page.expect(url="/invoice", text="청구서 조회")              # 기대한 화면인지 확인
        # page.locate("ERP.invoice.company").select_option(value=inputs["company"])
        # page.expect(value=("ERP.invoice.company", inputs["company"]))  # 고른 값이 맞는지 확인
        result = {"month": month, "processed": 0}

    return result
