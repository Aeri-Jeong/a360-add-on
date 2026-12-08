"""PyRunner 런처. A360 bot에서 Python 과제를 실행한다.

권장: 자체 A360 패키지 PyRunner의 "Python 과제 실행 (launcher)" 액션 1줄 (a360-package/ 참고).
  패키지가 `python launcher.py --stdin`으로 부르고, 입력은 표준 입력 JSON, 결과는 A360PY_OUT 파일.

예전 방식, 공식 Python Script 패키지로 부를 때 bot 구성 (4줄):
    1. Python Script: Open      -> 이 파일(launcher.py), 세션 "py"
    2. Python Script: Execute function -> 함수 run, 인자 = 아래 JSON 문자열, 결과 -> 문자열 변수 sOut
    3. JSON 패키지 등으로 sOut 파싱 -> status가 "success"가 아니면 Throw
    4. Python Script: Close

인자 JSON 예시:
    {"repo": "rpa-tasks/invoice-download", "tag": "release/1.2.0", "entry": "main.py",   (tag "latest" = 최신 정식 Release)
     "inputs": {"month": "2026-11"},
     "secrets": {"ERP": {"user": "$cred_user$", "password": "$cred_pw$"}},
     "timeout_sec": 1800}

표준 라이브러리만 사용한다 (Runner의 시스템 Python에서 바로 돈다).
설정은 같은 폴더의 launcher.config.json 또는 환경 변수로 준다.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
import zipfile
from pathlib import Path

DEFAULTS = {
    "github_api": "https://github.example.internal/api/v3",  # 사내 GitHub Enterprise API 주소
    "github_token_env": "A360PY_GITHUB_TOKEN",                # 토큰은 환경 변수 또는 인자로
    "home": "C:/a360py",                                       # 캐시, venv, 실행 기록 위치
    "pip_index_url": "",                                       # 사내 PyPI 미러 (비우면 pip 기본값)
    "release_tag_pattern": r"^release/\d+\.\d+\.\d+$",         # 검수 통과 후 CI가 다는 태그 형식
    "require_github_release": True,                            # 태그에 GitHub Release가 있어야 실행
    "keep_runs": 30,                                           # 남길 실행 기록 수
    "default_timeout_sec": 1800,
    # 사내 PyPI 미러에 없는 사내 패키지(a360kit 등)를 둔 wheel 폴더. 공용 폴더(UNC 경로)도 된다
    "find_links": "",
    # 실행 기록을 Runner 밖으로 올릴 공용 폴더 (예: \\fileserver\a360py-runs). 비우면 올리지 않는다
    "artifact_share": "",
    "share_on": "failure",                                     # failure | always | never
    "share_keep_days": 30,                                     # 공용 폴더에서 이 일수가 지난 기록은 지운다 (0이면 안 지움)
    # 과제 프로세스에 넘길 환경 변수. Runner에는 Playwright 내장 브라우저가 없으므로 설치된 Edge를 기본으로 쓴다
    "task_env": {"A360KIT_BROWSER_CHANNEL": "msedge"},
}


def _config() -> dict:
    cfg = dict(DEFAULTS)
    f = Path(__file__).with_name("launcher.config.json")
    if f.is_file():
        cfg.update(json.loads(f.read_text(encoding="utf-8")))
    for k in cfg:
        env = os.environ.get("A360PY_" + k.upper())
        if env:
            cfg[k] = json.loads(env) if isinstance(DEFAULTS.get(k), dict) else env
    return cfg


class LaunchError(Exception):
    pass


def _gh(cfg: dict, path: str, token: str | None, raw: bool = False):
    req = urllib.request.Request(cfg["github_api"].rstrip("/") + path)
    req.add_header("Accept", "application/vnd.github+json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read()
    return body if raw else json.loads(body.decode("utf-8"))


def _ver(tag: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", tag.rsplit("/", 1)[-1]))


def _src_root(cfg: dict, repo: str) -> Path:
    return Path(cfg["home"]) / "src" / repo.replace("/", "__")


def resolve_tag(cfg: dict, repo: str, tag: str, token: str | None) -> str:
    """tag가 "latest"면 검수를 통과한 정식 Release 중 가장 높은 버전을 고른다.

    배포할 때마다 A360 bot 인자의 tag를 바꾸지 않아도 되게 하는 모드다. 대신 main에 합쳐져 Release가
    만들어지는 순간 운영 버전이 바뀌므로, 리뷰 승인이 곧 운영 반영 승인이 된다.
    GitHub에 닿지 않으면 이 Runner에 캐시된 버전 중 가장 높은 것을 쓴다.
    """
    if tag != "latest":
        return tag
    pat = re.compile(cfg["release_tag_pattern"])
    try:
        rels = _gh(cfg, f"/repos/{repo}/releases?per_page=100", token)
        tags = [r["tag_name"] for r in rels if not r.get("draft") and not r.get("prerelease")
                and pat.match(r.get("tag_name", ""))]
    except Exception as exc:
        root = _src_root(cfg, repo)
        tags = [p.name.replace("__", "/") for p in root.iterdir() if (p / ".complete").is_file()] if root.is_dir() else []
        tags = [t for t in tags if pat.match(t)]
        if not tags:
            raise LaunchError(f"최신 Release를 조회하지 못했고 캐시된 버전도 없습니다: {exc}") from None
    if not tags:
        raise LaunchError(f"{repo}에 검수 통과 Release가 없습니다.")
    return max(tags, key=_ver)


def fetch_source(cfg: dict, repo: str, tag: str, token: str | None) -> Path:
    """승인된 태그의 소스를 받아 캐시에 푼다. 이미 있으면 재사용 (GitHub 장애 시에도 실행 가능)."""
    if not re.match(cfg["release_tag_pattern"], tag):
        raise LaunchError(f"검수 통과 태그 형식이 아닙니다: {tag} (허용: {cfg['release_tag_pattern']})")
    dest = _src_root(cfg, repo) / tag.replace("/", "__")
    if (dest / ".complete").is_file():
        return dest
    if cfg["require_github_release"] in (True, "true", "1"):
        rel = _gh(cfg, f"/repos/{repo}/releases/tags/{tag}", token)
        if rel.get("draft") or rel.get("prerelease"):
            raise LaunchError(f"{tag}는 정식 릴리스가 아닙니다 (draft/prerelease).")
    data = _gh(cfg, f"/repos/{repo}/zipball/{tag}", token, raw=True)
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(tmp)
    inner = next(p for p in tmp.iterdir() if p.is_dir())  # GitHub zip은 최상위 폴더 하나로 감싸져 있다
    shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    inner.rename(dest)
    shutil.rmtree(tmp, ignore_errors=True)
    (dest / ".complete").write_text(time.strftime("%Y-%m-%dT%H:%M:%S"), encoding="utf-8")
    return dest


def ensure_venv(cfg: dict, src: Path) -> Path:
    """requirements.lock 내용 해시별로 venv를 하나씩 둔다. 같은 의존성 조합이면 재사용."""
    lock = src / "requirements.lock"
    if not lock.is_file():
        raise LaunchError("requirements.lock이 없습니다. 의존성 버전을 고정해 커밋하세요.")
    digest = hashlib.sha256(lock.read_bytes()).hexdigest()[:16]
    venv = Path(cfg["home"]) / "venvs" / digest
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if (venv / ".complete").is_file() and py.is_file():
        return py
    shutil.rmtree(venv, ignore_errors=True)
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, capture_output=True)
    cmd = [str(py), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(lock)]
    if cfg["pip_index_url"]:
        cmd += ["--index-url", cfg["pip_index_url"]]
    if cfg.get("find_links"):
        cmd += ["--find-links", str(cfg["find_links"])]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise LaunchError("의존성 설치 실패:\n" + r.stderr[-2000:])
    (venv / ".complete").write_text(digest, encoding="utf-8")
    return py


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.kill()


def _prune_runs(runs: Path, keep: int) -> None:
    items = sorted((p for p in runs.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for p in items[:-keep] if keep > 0 else []:
        shutil.rmtree(p, ignore_errors=True)


def launch(arg: dict) -> dict:
    cfg = _config()
    run_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    run_dir = Path(cfg["home"]) / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    meta = {"run_id": run_id, "repo": arg.get("repo"), "tag": arg.get("tag"), "run_dir": str(run_dir)}
    try:
        for k in ("repo", "tag", "entry"):
            if not arg.get(k):
                raise LaunchError(f"인자에 '{k}'가 없습니다.")
        token = arg.get("github_token") or os.environ.get(cfg["github_token_env"])
        tag = resolve_tag(cfg, arg["repo"], arg["tag"], token)
        if tag != arg["tag"]:
            meta.update(requested_tag=arg["tag"], tag=tag)
        src = fetch_source(cfg, arg["repo"], tag, token)
        py = ensure_venv(cfg, src)
        in_path, out_path = run_dir / "input.json", run_dir / "output.json"
        in_path.write_text(json.dumps({"run_id": run_id, "task": arg["repo"], "inputs": arg.get("inputs", {}),
                                       "secrets": arg.get("secrets", {}), "artifacts_dir": str(run_dir / "artifacts")},
                                      ensure_ascii=False), encoding="utf-8")
        cmd = [str(py), "-m", "a360kit.runner", "--script", str(src / arg["entry"]),
               "--input", str(in_path), "--output", str(out_path)]
        timeout = int(arg.get("timeout_sec") or cfg["default_timeout_sec"])
        with open(run_dir / "stdout.log", "w", encoding="utf-8") as so, open(run_dir / "stderr.log", "w", encoding="utf-8") as se:
            # 셀렉터 저장소 이벤트에 어느 과제, 어느 버전인지 남기기 위한 값
            env = {**{k: str(v) for k, v in (cfg.get("task_env") or {}).items()}, **os.environ}
            env.update(A360KIT_REPO=str(arg["repo"]), A360KIT_TAG=tag)
            proc = subprocess.Popen(cmd, cwd=str(src), stdout=so, stderr=se, env=env)
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill_tree(proc)
                raise LaunchError(f"시간 초과 ({timeout}초). 프로세스를 강제 종료했습니다.")
            finally:
                in_path.unlink(missing_ok=True)  # 크리덴셜이 든 입력 파일은 바로 지운다
        if not out_path.is_file():
            raise LaunchError(f"과제가 결과 파일 없이 종료됐습니다 (exit {code}). stderr.log를 확인하세요.")
        out = json.loads(out_path.read_text(encoding="utf-8"))
        out.update(meta, exit_code=code)
        return out
    except Exception as exc:
        return {**meta, "status": "error", "result": None, "exit_code": None,
                "error": {"kind": "launcher", "type": type(exc).__name__, "message": str(exc)},
                "elapsed_ms": int((time.monotonic() - started) * 1000)}
    finally:
        try:
            _prune_runs(run_dir.parent, int(cfg["keep_runs"]))
        except Exception:
            pass


def keep_baseline(cfg: dict, res: dict) -> None:
    """성공한 실행의 단계 기록(단계 이름, 걸린 시간, 끝난 순간의 주소와 제목)을 과제별로 하나 남긴다.

    실패하면 이 기록을 실행 폴더에 baseline.json으로 넣어 두고, 실패 진단이 "처음 어긋난 단계"를 찾는 데 쓴다.
    LLM을 쓰지 않는 단순 비교용 자료다.
    """
    if not res.get("repo") or not res.get("run_dir"):
        return
    path = Path(cfg["home"]) / "baselines" / (str(res["repo"]).replace("/", "__") + ".json")
    if res.get("status") == "success" and res.get("steps"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"run_id": res.get("run_id"), "tag": res.get("tag"), "saved": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                    "steps": res["steps"]}, ensure_ascii=False, indent=1), encoding="utf-8")
    elif res.get("status") != "success" and path.is_file() and Path(res["run_dir"]).is_dir():
        shutil.copyfile(path, Path(res["run_dir"]) / "baseline.json")


def share_run(cfg: dict, res: dict) -> str | None:
    """실행 기록 폴더를 공용 폴더로 복사한다. 무인 Runner 밖에서 실패 진단을 할 수 있게 하려는 것.

    공용 폴더/<저장소>/<실행 번호>/ 에 output.json, 로그, 스크린샷, HTML, trace가 그대로 들어간다.
    스크린샷과 HTML에 업무 화면(개인정보 포함 가능)이 담기므로, 폴더 권한은 과제 담당자와 운영자로 제한한다.
    """
    share, mode = str(cfg.get("artifact_share") or ""), str(cfg.get("share_on") or "failure")
    if not share or mode == "never" or not res.get("run_dir"):
        return None
    if mode == "failure" and res.get("status") == "success":
        return None
    repo_dir = Path(share) / str(res.get("repo") or "unknown").replace("/", "__")
    dest = repo_dir / str(res["run_id"])
    shutil.copytree(res["run_dir"], dest, dirs_exist_ok=True, ignore=shutil.ignore_patterns("input.json"))
    days = int(cfg.get("share_keep_days") or 0)
    if days > 0:
        cutoff = time.time() - days * 86400
        for p in repo_dir.iterdir():
            try:
                if p.is_dir() and p != dest and p.stat().st_mtime < cutoff:
                    shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass
    return str(dest)


def run(arg):
    """A360 Execute function 진입점. 인자는 JSON 문자열(또는 dict), 반환은 JSON 문자열."""
    try:
        data = json.loads(arg) if isinstance(arg, str) else dict(arg)
    except Exception as exc:
        return json.dumps({"status": "error", "error": {"kind": "launcher", "message": f"인자 JSON 오류: {exc}"}},
                          ensure_ascii=False)
    res = launch(data)
    # A360 쪽에서 읽기 쉽도록 핵심 값을 최상위에 둔다
    err = res.get("error") or {}
    res["summary"] = (f"{res.get('status')} | step={err.get('step')} | {err.get('type')}: {err.get('message')}"
                      if res.get("status") != "success" else "success")
    def _write() -> str:
        text = json.dumps(res, ensure_ascii=False, default=str)
        try:  # 진단 도구가 읽도록 최종 결과(과제, 태그 포함)를 실행 폴더에 남긴다
            if res.get("run_dir") and Path(res["run_dir"]).is_dir():
                (Path(res["run_dir"]) / "output.json").write_text(text, encoding="utf-8")
        except OSError:
            pass
        return text

    _write()
    try:
        keep_baseline(_config(), res)
    except Exception as exc:
        res["baseline_error"] = str(exc)
    try:
        shared = share_run(_config(), res)
        if shared:
            res["shared_dir"] = shared
            _write()
            (Path(shared) / "output.json").write_text(json.dumps(res, ensure_ascii=False, default=str), encoding="utf-8")
    except Exception as exc:  # 공용 폴더 문제로 과제 결과가 바뀌면 안 된다
        res["share_error"] = str(exc)
    return json.dumps(res, ensure_ascii=False, default=str)


def main(argv: list[str]) -> int:
    """명령줄 진입점.

    - 자체 A360 패키지(PyRunner)에서 부를 때: python launcher.py --stdin
      인자 JSON을 표준 입력으로 받고(길이 제한 없음, 비밀번호가 프로세스 목록에 안 보임),
      결과 JSON은 환경 변수 A360PY_OUT 파일에 쓴다. 이 변수가 없으면 화면에 출력한다.
    - 로컬 테스트: python launcher.py '{"repo": ..., "tag": ..., "entry": ...}'
    """
    if argv[:1] == ["--stdin"]:
        arg = sys.stdin.buffer.read().decode("utf-8-sig")
    else:
        arg = argv[0] if argv else "{}"
    text = run(arg)
    out = os.environ.get("A360PY_OUT")
    if out:
        Path(out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if json.loads(text).get("status") == "success" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
