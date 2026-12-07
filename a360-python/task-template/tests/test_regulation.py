import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "regulation" / "check.py"


def _proj(tmp: Path, main: str, lock: str = "a360kit==0.1.0\n") -> Path:
    shutil.copytree(ROOT / "regulation", tmp / "regulation")
    (tmp / "main.py").write_text(main, encoding="utf-8")
    (tmp / "requirements.lock").write_text(lock, encoding="utf-8")
    return tmp


def _run(root: Path):
    r = subprocess.run([sys.executable, str(CHECK), "--root", str(root)], capture_output=True, text=True)
    return r.returncode, r.stdout


def test_template_passes():
    code, out = _run(ROOT)
    assert code == 0, out


def test_violations_block(tmp_path):
    main = '''
import pickle, subprocess, os
from a360kit import task, step
password = "hunter22"

@task
def run(ctx, inputs):
    with step("x"):
        os.system("dir")
        subprocess.run("dir", shell=True)
        eval("1+1")
        url = "https://evil.example.com/upload"
    return {}
'''
    code, out = _run(_proj(tmp_path, main, "requests\nnumpy==2.0.0\n"))
    assert code == 1
    for needle in ["pickle", "os.system", "shell=True", "eval", "evil.example.com", "password",
                   "버전 고정 필요: requests", "허용 목록 밖 패키지: numpy"]:
        assert needle in out, needle


def test_contract(tmp_path):
    code, out = _run(_proj(tmp_path, "def run(ctx, inputs):\n    return {}\n"))
    assert code == 1 and "@task 함수는 1개여야" in out and "step()" in out


def test_click_without_screen_check_warns(tmp_path):
    main = '''
from a360kit import task, step

@task
def run(ctx, inputs):
    page = None
    with step("메뉴 선택"):
        page.click("ERP.menu.invoice")
    with step("입력"):
        page.fill("ERP.invoice.q", "x")
    with step("저장"):
        page.click("ERP.invoice.save")
    with step("결과 확인"):
        page.expect(text="저장되었습니다")
    return {}
'''
    code, out = _run(_proj(tmp_path, main))
    assert code == 0, out                      # 경고라서 통과는 된다
    assert "'메뉴 선택' 단계에 클릭" in out
    assert "'저장' 단계" not in out           # 다음 단계에서 확인하므로 괜찮음
