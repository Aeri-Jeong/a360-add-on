"""a360studio: 새 과제 개발 도구.

    python -m a360studio      앱 창이 열린다 (시연 녹화, 말로 지시하기, 코드 보기, TEST 실행, LLM 설정)

명령 창에서 쓰는 방식 (자동화, TEST용):

    python -m a360studio record --url https://erp.example.internal --system ERP -o 과제폴더
        브라우저에서 업무를 한 번 해 보이면 클릭, 입력, 선택을 기록해 과제 폴더를 만든다.
    python -m a360studio guide --url https://erp.example.internal --system ERP -o 과제폴더 --llm paste
        "로그인 버튼 눌러줘"처럼 말하면 LLM이 화면을 보고 한 단계씩 실행하고, 사람이 맞다고 한 단계만 쌓는다.

두 방식 모두 같은 녹화기(recorder.js)로 화면 이벤트를 받고, 같은 생성기(codegen)로 main.py를 만든다.
"""
__version__ = "0.10.0"
