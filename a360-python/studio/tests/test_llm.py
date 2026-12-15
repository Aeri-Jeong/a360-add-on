"""LLM 연결부 TEST. 가짜 LLM 서버를 띄워 실제 API 호출, 실제 Claude Code / opencode 명령 실행까지 본다.

Claude Code, opencode가 PATH에 없으면 그 TEST는 건너뛴다.
"""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from fake_llm import FakeLLM  # noqa: E402

from a360studio import brains  # noqa: E402

ANSWER = '{"say": "ok", "actions": []}'


class Con:
    def __init__(self, answers=()):
        self.out, self.answers = [], list(answers)

    def say(self, t):
        self.out.append(t)

    def ask(self, p, secret=False):
        return self.answers.pop(0) if self.answers else "끝"


@pytest.fixture
def fake():
    f = FakeLLM(ANSWER)
    yield f
    f.close()


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """이 PC의 실제 LLM 설정이 섞이지 않게 한다."""
    for k in list(os.environ):
        if k.startswith(("ANTHROPIC", "CLAUDE", "A360KIT_LLM", "A360STUDIO", "OPENCODE")):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_api_brain(fake, clean_env):
    b = brains.ApiBrain({"base_url": fake.url + "/v1", "model": "m"})
    assert b.ask("시스템 규칙", "질문") == ANSWER
    body = fake.requests[-1]["body"]
    assert body["messages"][0] == {"role": "system", "content": "시스템 규칙"} and body["response_format"]


@pytest.mark.skipif(not shutil.which("claude"), reason="Claude Code 없음")
def test_claude_code_brain(fake, clean_env):
    b = brains.ClaudeCodeBrain({"env": {"ANTHROPIC_BASE_URL": fake.url, "ANTHROPIC_API_KEY": "sk-test"}})
    assert b.ask("시스템 규칙 XYZ", "질문 ABC") == ANSWER
    sent = json.dumps(fake.requests[-1]["body"], ensure_ascii=False)
    assert "시스템 규칙 XYZ" in sent and "질문 ABC" in sent
    assert not fake.requests[-1]["body"].get("tools")  # 도구 없이 답만


@pytest.mark.skipif(not shutil.which("opencode"), reason="opencode 없음")
def test_opencode_brain(fake, clean_env):
    cfg = {"provider": {"fake": {"npm": "@ai-sdk/openai-compatible", "name": "Fake",
                                 "options": {"baseURL": fake.url + "/v1", "apiKey": "x"}, "models": {"m": {"name": "m"}}}}}
    path = clean_env / "oc.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    b = brains.OpenCodeBrain({"model": "fake/m", "env": {"OPENCODE_CONFIG": str(path)}, "timeout": 240})
    assert b.ask("시스템 규칙 XYZ", "질문 ABC") == ANSWER
    assert any("질문 ABC" in json.dumps(r["body"], ensure_ascii=False) for r in fake.requests)


def test_auto_falls_through_and_remembers(fake, clean_env, monkeypatch):
    monkeypatch.setattr(brains.ClaudeCodeBrain, "find", classmethod(lambda cls, cfg: None))
    monkeypatch.setattr(brains.OpenCodeBrain, "find", classmethod(lambda cls, cfg: None))
    con = Con()
    cfg = {"api": {"base_url": "http://127.0.0.1:9/v1", "model": "m", "timeout": 2}}  # 닫힌 주소
    b = brains.AutoBrain(cfg, con, clean_env)
    con.answers = [ANSWER, "끝"]
    assert b.ask("s", "p") == ANSWER  # API 실패 -> 붙여 넣기
    assert any("실패" in t for t in con.out) and any("붙여 넣기" in t for t in con.out)
    good = brains.AutoBrain({"api": {"base_url": fake.url + "/v1", "model": "m"}}, Con(), clean_env)
    assert good.ask("s", "p") == ANSWER and good.ask("s", "p2") == ANSWER
    assert isinstance(good.current, brains.ApiBrain)


def test_config_file_and_check(fake, clean_env, monkeypatch):
    monkeypatch.setattr(brains.ClaudeCodeBrain, "find", classmethod(lambda cls, cfg: None))
    monkeypatch.setattr(brains.OpenCodeBrain, "find", classmethod(lambda cls, cfg: None))
    out: list[str] = []
    assert brains.check(say=out.append) == 1 and "자동으로 연결되는 LLM이 없습니다" in "\n".join(out)
    (clean_env / "studio.config.json").write_text(json.dumps({"api": {"base_url": fake.url + "/v1", "model": "m"}}),
                                                 encoding="utf-8")
    out.clear()
    assert brains.check(say=out.append) == 0
    assert any("[api] 연결됨" in t for t in out)
    assert isinstance(brains.load(None, Con(), clean_env), brains.AutoBrain)
    assert isinstance(brains.load("api", Con(), clean_env), brains.ApiBrain)


def test_example_config_copied_as_is_changes_nothing(clean_env, monkeypatch):
    ex = Path(__file__).parents[1] / "studio.config.example.json"
    (clean_env / "studio.config.json").write_text(ex.read_text(encoding="utf-8"), encoding="utf-8")
    cfg, _ = brains.load_config()
    names = [n for n, _ in brains.candidates(cfg)]
    assert "api" not in names  # 빈 칸이면 API로 잡지 않는다
    assert ("claude" in names) == bool(shutil.which("claude"))


def test_inhouse_gateway_format(fake, clean_env, monkeypatch):
    """사내 게이트웨이 형식: 헤더 x-dep-ticket 등, 본문 model+messages, 응답 모양 두 가지."""
    fake.need_ticket = "tk-123"
    monkeypatch.setenv("MY_TICKET", "tk-123")
    cfg = {"url": fake.url + "/api/inhouse", "model": "gw-model", "key_env": "MY_TICKET", "system_name": "A360STUDIO",
           "user_id": "u1", "user_type": "AD"}
    b = brains.InhouseBrain(cfg)
    assert b.ask("규칙", "질문") == ANSWER
    req = fake.requests[-1]
    h = {k.lower(): v for k, v in req["headers"].items()}
    assert h["x-dep-ticket"] == "tk-123" and h["send-system-name"] == "A360STUDIO" and h["user-id"] == "u1" and h["user-type"] == "AD"
    assert req["body"] == {"model": "gw-model", "messages": [{"role": "system", "content": "규칙"}, {"role": "user", "content": "질문"}]}
    fake.inhouse_style = "nested"
    assert b.ask("규칙", "질문") == ANSWER  # {"data": {"answer": ...}} 모양도 읽는다
    monkeypatch.delenv("MY_TICKET")
    with pytest.raises(brains.LLMFailed, match="MY_TICKET"):
        brains.InhouseBrain(cfg).ask("규칙", "질문")  # 키가 없으면 어느 환경 변수를 채워야 하는지 알려 준다
    # 자동 연결 순서의 맨 앞
    assert [n for n, _ in brains.candidates({"inhouse": cfg})][0] == "inhouse"
