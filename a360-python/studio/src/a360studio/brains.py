"""LLM 연결부. 사내 PC에 있는 것을 자동으로 찾아 연결하고, 안 될 때만 설정 파일로 직접 정한다.

    --llm auto      (기본) 아래 순서로 찾아서 처음 되는 것을 쓴다
                      0. 사내 LLM API (사내 형식)   설정의 inhouse 주소가 있을 때 (헤더 x-dep-ticket 등)
                      1. 사내 LLM API (OpenAI 형식)  설정 파일의 api 항목 또는 환경 변수 A360KIT_LLM_BASE_URL + A360KIT_LLM_MODEL이 있을 때
                      2. Claude Code   PC에 claude 명령이 있을 때 (그 PC의 Claude Code 설정과 로그인을 그대로 씀)
                      3. opencode      PC에 opencode 명령이 있을 때 (그 PC의 opencode 설정을 그대로 씀)
                      4. 붙여 넣기      위가 모두 안 되면 질문을 보여 주고 사람이 채팅창 답을 붙여 넣음
    --llm inhouse | api | claude | opencode | paste | none    하나를 정해서 쓴다
    --llm 모듈:클래스   사내 LLM API 형식이 OpenAI와 다를 때 직접 만든 클래스. ask(system, prompt) -> str 하나만 있으면 된다

수동 설정 파일 (필요할 때만): studio.config.json (지금 폴더) 또는 사용자 폴더의 .a360studio.json,
또는 환경 변수 A360STUDIO_CONFIG로 위치 지정. 형식은 studio/studio.config.example.json 참고.
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Protocol


class NoLLM(RuntimeError):
    """LLM이 연결되지 않음. 직접 명령을 써야 한다."""


class LLMFailed(RuntimeError):
    """연결은 했지만 답을 받지 못함 (로그인 안 됨, 주소 틀림, 시간 초과 등)."""


class Brain(Protocol):
    def ask(self, system: str, prompt: str) -> str: ...


# ---- 설정 ---------------------------------------------------------------------
def config_paths() -> list[Path]:
    env = os.environ.get("A360STUDIO_CONFIG")
    paths = [Path(env)] if env else []
    return paths + [Path.cwd() / "studio.config.json", Path.home() / ".a360studio.json"]


def load_config() -> tuple[dict[str, Any], Path | None]:
    for p in config_paths():
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8-sig")), p
            except ValueError as exc:
                raise ValueError(f"설정 파일 형식이 잘못됐습니다: {p} ({exc})") from exc
    return {}, None


# ---- 사내 LLM API (OpenAI 호환) -----------------------------------------------
class ApiBrain:
    label = "사내 LLM API"

    def __init__(self, cfg: dict[str, Any] | None = None):
        from a360kit.llm import LLMClient

        cfg = cfg or {}
        key = os.environ.get(cfg["api_key_env"]) if cfg.get("api_key_env") else None
        self.client = LLMClient(base_url=cfg.get("base_url"), model=cfg.get("model"), api_key=key,
                                timeout=float(cfg.get("timeout", 120)))
        # 사내 LLM이 response_format(JSON 강제)을 모르면 설정의 "json_mode": false 또는 A360STUDIO_LLM_JSON_MODE=0
        env = os.environ.get("A360STUDIO_LLM_JSON_MODE")
        self.json_mode = cfg.get("json_mode", True) if env is None else env not in ("0", "false", "off")

    @staticmethod
    def available(cfg: dict[str, Any] | None) -> bool:
        cfg = cfg or {}
        return bool((cfg.get("base_url") or os.environ.get("A360KIT_LLM_BASE_URL"))
                    and (cfg.get("model") or os.environ.get("A360KIT_LLM_MODEL")))

    def ask(self, system: str, prompt: str) -> str:
        try:
            return self.client.chat(prompt, system=system, json_mode=self.json_mode)
        except Exception as exc:
            if self.json_mode and "400" in str(exc):  # JSON 강제 옵션을 모르는 서버
                self.json_mode = False
                return self.client.chat(prompt, system=system)
            raise LLMFailed(f"{type(exc).__name__}: {exc}") from exc


# ---- 사내 LLM API (사내 게이트웨이 형식) -------------------------------------------
INHOUSE_RESPONSE_KEYS = ("content", "answer", "response", "output", "text", "result", "message")


class InhouseBrain:
    """사내 LLM 게이트웨이 형식 (다른 사내 도구에서 본 형식. 실제 사내 형식인지는 사내에서 확인 필요).

    적은 주소로 POST. 헤더: x-dep-ticket(키), send-system-name, user-id, user-type.
    본문: {"model": ..., "messages": [{"role": "system"|"user", "content": ...}]}
    응답: OpenAI 형식(choices[0].message.content)을 먼저 보고, 아니면 content/answer/result 같은 글자 항목을 찾는다.
    키 값은 파일에 쓰지 않고 환경 변수 이름(key_env)만 적는다.
    """

    label = "사내 LLM API (사내 형식)"

    def __init__(self, cfg: dict[str, Any] | None = None):
        cfg = cfg or {}
        self.url = cfg.get("url") or os.environ.get("A360STUDIO_INHOUSE_URL", "")
        if not self.url:
            raise NoLLM("사내 LLM API 주소가 없습니다 (LLM 설정의 '사내 형식' 주소)")
        self.model = cfg.get("model") or os.environ.get("A360STUDIO_INHOUSE_MODEL", "")
        key_env = cfg.get("key_env") or "A360STUDIO_INHOUSE_KEY"
        self.key = os.environ.get(key_env, "")
        self.key_env = key_env
        self.headers = {"Content-Type": "application/json"}
        if self.key:
            self.headers["x-dep-ticket"] = self.key
        for field, header in (("system_name", "send-system-name"), ("user_id", "user-id"), ("user_type", "user-type")):
            val = cfg.get(field) or os.environ.get(f"A360STUDIO_INHOUSE_{field.upper()}", "")
            if val:
                self.headers[header] = str(val)
        self.extra = cfg.get("extra_body") or {}
        self.timeout = float(cfg.get("timeout", 120))

    @staticmethod
    def available(cfg: dict[str, Any] | None) -> bool:
        return bool((cfg or {}).get("url") or os.environ.get("A360STUDIO_INHOUSE_URL"))

    def ask(self, system: str, prompt: str) -> str:
        import urllib.error
        import urllib.request

        body = {"model": self.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                **self.extra}
        req = urllib.request.Request(self.url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                     headers=self.headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            hint = f" (키 환경 변수 {self.key_env}가 비어 있음)" if not self.key and exc.code in (401, 403) else ""
            raise LLMFailed(f"사내 LLM API 오류 {exc.code}{hint}: {detail}") from exc
        except Exception as exc:
            raise LLMFailed(f"사내 LLM API에 연결하지 못했습니다: {type(exc).__name__}: {exc}") from exc
        return self.parse(raw)

    @staticmethod
    def parse(raw: str) -> str:
        try:
            data = json.loads(raw)
        except ValueError:
            return raw  # 글자만 돌려주는 API
        found = _find_text(data)
        if found is None:
            keys = list(data)[:10] if isinstance(data, dict) else type(data).__name__
            raise LLMFailed(f"사내 LLM 응답에서 답 글자를 찾지 못했습니다. 응답의 항목: {keys}")
        return found


def _find_text(data: Any, depth: int = 0) -> str | None:
    if depth > 4:
        return None
    if isinstance(data, str):
        return data
    if isinstance(data, list):
        return _find_text(data[0], depth + 1) if data else None
    if not isinstance(data, dict):
        return None
    choices = data.get("choices")
    if isinstance(choices, list) and choices:
        c = choices[0]
        if isinstance(c, dict):
            msg = c.get("message") or c.get("delta") or {}
            if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                return msg["content"]
            if isinstance(c.get("text"), str):
                return c["text"]
    for k in INHOUSE_RESPONSE_KEYS:
        if k in data:
            got = _find_text(data[k], depth + 1)
            if got is not None:
                return got
    if "data" in data:
        return _find_text(data["data"], depth + 1)
    return None


# ---- PC에 설치된 코딩 도우미 (Claude Code, opencode) -----------------------------
def _join(system: str, prompt: str) -> str:
    return (system + "\n\n" + prompt + "\n\n중요: 도구를 쓰거나 파일을 읽지 말고, 위 형식의 JSON 하나로만 바로 답하세요.")


class CliBrain:
    """명령줄 도구에 질문을 표준 입력으로 보내고 답을 받는다. 질문은 명령줄 인자로 넘기지 않는다 (한글, 길이, 특수 문자 문제)."""

    label = "명령줄 도구"
    default_cmd = ""

    def __init__(self, cfg: dict[str, Any] | None = None):
        self.cfg = cfg or {}
        self.cmd = self.find(self.cfg)
        if not self.cmd:
            raise NoLLM(f"{self.label} 명령을 찾지 못했습니다. 설정 파일의 \"cmd\"에 실행 파일 위치를 적어 주세요.")
        self.timeout = float(self.cfg.get("timeout", 180))
        self._basic = False  # 옛 버전이라 추가 옵션을 모르면 기본 옵션만 쓴다

    @classmethod
    def find(cls, cfg: dict[str, Any] | None) -> str | None:
        cmd = (cfg or {}).get("cmd") or os.environ.get(f"A360STUDIO_{cls.default_cmd.upper()}_CMD") or cls.default_cmd
        if Path(cmd).is_file():
            return str(cmd)
        return shutil.which(cmd)

    def args(self, basic: bool) -> list[str]:
        raise NotImplementedError

    def parse(self, out: str) -> str:
        return out

    def ask(self, system: str, prompt: str) -> str:
        with tempfile.TemporaryDirectory(prefix="a360studio_llm_") as work:  # 빈 폴더에서 실행: 도구가 과제 파일을 건드리지 않게
            for basic in ([True] if self._basic else [False, True]):
                try:
                    r = subprocess.run([self.cmd, *self.args(basic), *self.cfg.get("args", [])], input=_join(system, prompt),
                                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                                       timeout=self.timeout, cwd=work, env=self._env())
                except subprocess.TimeoutExpired as exc:
                    raise LLMFailed(f"{self.label}가 {int(self.timeout)}초 안에 답하지 않았습니다") from exc
                except OSError as exc:
                    raise LLMFailed(f"{self.label}를 실행하지 못했습니다: {exc}") from exc
                err = (r.stderr or "").lower()
                if r.returncode != 0 and not basic and ("unknown option" in err or "unknown argument" in err
                                                        or "unexpected argument" in err or "not a valid" in err):
                    self._basic = True
                    continue
                if r.returncode != 0:
                    self.parse(r.stdout)  # 도구가 알려 준 오류 문장이 있으면 그것으로 알린다
                    raise LLMFailed(f"{self.label} 오류 (종료 코드 {r.returncode}): {(r.stderr or r.stdout).strip()[-400:]}")
                return self.parse(r.stdout)
        raise LLMFailed(f"{self.label}에서 답을 받지 못했습니다")

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update({k: str(v) for k, v in (self.cfg.get("env") or {}).items()})
        return env


class ClaudeCodeBrain(CliBrain):
    label = "Claude Code"
    default_cmd = "claude"

    def args(self, basic: bool) -> list[str]:
        a = ["-p", "--output-format", "json"]
        if self.cfg.get("model"):
            a += ["--model", self.cfg["model"]]
        if not basic:
            a += ["--tools", "", "--strict-mcp-config"]  # 도구, MCP 서버 없이 답만 (새 버전 옵션)
        return a

    def parse(self, out: str) -> str:
        try:
            data = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
        except ValueError:
            return out
        if isinstance(data, dict) and "result" in data:
            if data.get("is_error"):
                raise LLMFailed(f"Claude Code 오류: {str(data.get('result'))[:300]}")
            return str(data["result"])
        return out


class OpenCodeBrain(CliBrain):
    label = "opencode"
    default_cmd = "opencode"

    def args(self, basic: bool) -> list[str]:
        a = ["run"]
        if self.cfg.get("model"):
            a += ["--model", self.cfg["model"]]
        if not basic:
            a += ["--format", "json", "--agent", self.cfg.get("agent", "plan")]  # plan: 파일 수정이 막힌 에이전트
        return a

    def parse(self, out: str) -> str:
        texts: list[str] = []
        for line in out.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "error":
                raise LLMFailed(f"opencode 오류: {json.dumps(ev.get('error'), ensure_ascii=False)[:300]}")
            part = ev.get("part") or {}
            if ev.get("type") == "text" and part.get("text"):
                texts.append(part["text"])
        return "\n".join(texts) if texts else out


# ---- 사람이 붙여 넣기 / 없음 / TEST용 ---------------------------------------------
class PasteBrain:
    """채팅 화면만 있는 LLM용: 질문을 보여 주고, 사람이 붙여 넣은 답을 받는다."""

    label = "붙여 넣기"

    def __init__(self, console: Any, folder: Path):
        self.console, self.folder = console, Path(folder)

    def ask(self, system: str, prompt: str) -> str:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / "llm_question.txt"
        path.write_text(system + "\n\n" + prompt, encoding="utf-8")
        self.console.say(f"\n아래 질문을 사내 LLM 채팅창에 붙여 넣으세요. 같은 내용이 파일에도 있습니다: {path}")
        self.console.say("-" * 60 + "\n" + system + "\n\n" + prompt + "\n" + "-" * 60)
        self.console.say("LLM의 답(JSON)을 붙여 넣고, 마지막 줄에 '끝'만 입력하세요.")
        lines: list[str] = []
        while True:
            line = self.console.ask("")
            if line.strip() == "끝":
                break
            lines.append(line)
        return "\n".join(lines)


class NoBrain:
    label = "없음"

    def ask(self, system: str, prompt: str) -> str:
        raise NoLLM("LLM이 연결되지 않았습니다 (--llm none). '도움'으로 직접 명령을 보세요.")


class ScriptedBrain:
    """TEST용: 정해 둔 답을 차례로 돌려준다. 받은 질문은 prompts에 쌓인다."""

    label = "TEST용"

    def __init__(self, answers: list[str]):
        self.answers, self.prompts = list(answers), []

    def ask(self, system: str, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.answers:
            raise NoLLM("준비된 답이 없습니다")
        return self.answers.pop(0)


# ---- 자동 연결 ------------------------------------------------------------------
NAMES = ("inhouse", "api", "claude", "opencode")


def candidates(cfg: dict[str, Any]) -> list[tuple[str, Callable[[], Brain]]]:
    """이 PC에서 쓸 수 있어 보이는 연결 방식 (자동 연결 순서). 설정의 "order"로 순서를 바꿀 수 있다."""
    out: list[tuple[str, Callable[[], Brain]]] = []
    for name in cfg.get("order") or NAMES:
        sub = cfg.get(name) or {}
        if sub.get("enabled") is False:
            continue
        if name == "inhouse" and InhouseBrain.available(sub):
            out.append(("inhouse", lambda sub=sub: InhouseBrain(sub)))
        elif name == "api" and ApiBrain.available(sub):
            out.append(("api", lambda sub=sub: ApiBrain(sub)))
        elif name == "claude" and ClaudeCodeBrain.find(sub):
            out.append(("claude", lambda sub=sub: ClaudeCodeBrain(sub)))
        elif name == "opencode" and OpenCodeBrain.find(sub):
            out.append(("opencode", lambda sub=sub: OpenCodeBrain(sub)))
    return out


class AutoBrain:
    """찾은 순서대로 써 보고, 실패하면 다음 것으로 넘어간다. 한 번 된 것은 계속 쓴다. 모두 안 되면 붙여 넣기."""

    def __init__(self, cfg: dict[str, Any], console: Any, folder: Path, fallback: Brain | None = None):
        self.console = console
        self.queue = candidates(cfg)
        self.fallback = fallback or PasteBrain(console, folder)
        self.current: Brain | None = None
        self.label = "자동 (" + (", ".join(n for n, _ in self.queue) or "찾은 것 없음") + " -> 붙여 넣기)"

    def ask(self, system: str, prompt: str) -> str:
        while self.current is None and self.queue:
            name, make = self.queue[0]
            try:
                self.current = make()
            except Exception as exc:
                self.console.say(f"[LLM] {name} 연결 실패, 다음 방식으로 넘어갑니다: {exc}")
                self.queue.pop(0)
        if self.current is None:
            if not getattr(self, "_told", False):
                self.console.say("[LLM] 자동으로 연결할 LLM이 없어 붙여 넣기 방식을 씁니다. 연결 점검: python -m a360studio llm-check")
                self._told = True
            return self.fallback.ask(system, prompt)
        try:
            return self.current.ask(system, prompt)
        except (LLMFailed, NoLLM) as exc:
            self.console.say(f"[LLM] {getattr(self.current, 'label', '')} 실패, 다음 방식으로 넘어갑니다: {exc}")
            self.current = None
            self.queue.pop(0)
            return self.ask(system, prompt)


def load(spec: str | None, console: Any, folder: Path, paste: Brain | None = None) -> Brain:
    """paste: 붙여 넣기 방식 대신 쓸 것 (앱에서는 화면으로 묻는다)."""
    cfg, _ = load_config()
    spec = (spec or cfg.get("llm") or "auto").strip()
    if spec == "auto":
        return AutoBrain(cfg, console, folder, fallback=paste)
    if spec == "inhouse":
        return InhouseBrain(cfg.get("inhouse"))
    if spec == "api":
        return ApiBrain(cfg.get("api"))
    if spec == "claude":
        return ClaudeCodeBrain(cfg.get("claude"))
    if spec == "opencode":
        return OpenCodeBrain(cfg.get("opencode"))
    if spec == "paste":
        return paste or PasteBrain(console, folder)
    if spec == "none":
        return NoBrain()
    if ":" in spec:
        mod, _, cls = spec.partition(":")
        return getattr(importlib.import_module(mod), cls)()
    raise ValueError(f"--llm 값을 알 수 없습니다: {spec} (auto, api, claude, opencode, paste, none, 모듈:클래스)")


# ---- 연결 점검 ------------------------------------------------------------------
CHECK_SYSTEM = '연결 점검입니다. 반드시 JSON 하나로만 답하세요: {"ok": true}'


def check(only: str | None = None, say: Callable[[str], None] = print, results: list | None = None) -> int:
    """찾은 연결 방식마다 짧은 질문을 보내 본다. 되는 것이 하나라도 있으면 0."""
    cfg, path = load_config()
    say(f"설정 파일: {path if path else '없음 (자동 찾기만 사용)'}")
    found = {n for n, _ in candidates(cfg)}
    for n in NAMES:
        sub = cfg.get(n) or {}
        where = {"inhouse": lambda: (sub.get("url") or os.environ.get("A360STUDIO_INHOUSE_URL") or "주소 설정 없음"),
                 "api": lambda: (sub.get("base_url") or os.environ.get("A360KIT_LLM_BASE_URL") or "주소 설정 없음"),
                 "claude": lambda: ClaudeCodeBrain.find(sub) or "claude 명령 없음",
                 "opencode": lambda: OpenCodeBrain.find(sub) or "opencode 명령 없음"}[n]()
        say(f"  {n:9s} {'찾음' if n in found else '없음'}  ({where})")
    ok_any = False
    for name, make in candidates(cfg):
        if only and name != only:
            continue
        try:
            brain = make()
            ans = brain.ask(CHECK_SYSTEM, "연결이 되면 위 JSON으로 답하세요.")
            good = '"ok"' in ans.replace(" ", "")
            say(f"[{name}] {'연결됨' if good else '답은 왔지만 JSON 형식이 아님'}: {ans.strip()[:120]}")
            ok_any = ok_any or good
            if results is not None:
                results.append({"name": name, "ok": good, "detail": ans.strip()[:200]})
        except Exception as exc:
            say(f"[{name}] 실패: {exc}")
            if results is not None:
                results.append({"name": name, "ok": False, "detail": str(exc)[:300]})
    if not ok_any:
        say("자동으로 연결되는 LLM이 없습니다. guide는 붙여 넣기 방식으로 동작합니다.")
        say("직접 연결하려면 studio/studio.config.example.json을 복사해 studio.config.json으로 고쳐 주세요.")
    return 0 if ok_any else 1
