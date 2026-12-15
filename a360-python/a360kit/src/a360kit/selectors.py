"""셀렉터 조회. 과제 코드는 "ERP.login.user_id" 같은 키만 쓰고, 실제 값은 저장소에서 온다.

Provider는 두 가지다.
    FileSelectorProvider("selectors.json")   과제 저장소 안의 파일. 개발, TEST, 변환 직후
    ApiSelectorProvider()                    전사 셀렉터 저장소(조회 API). 운영
항목 형식:
    {"ERP.login.user_id": {"candidates": [{"type": "css", "value": "#userId"},
                                          {"type": "xpath", "value": "//input[@name='userId']"},
                                          {"type": "text", "value": "아이디"}],
                           "fingerprint": {"label": "아이디", "tag": "input", "role": "textbox"}}}
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass
class SelectorEntry:
    key: str
    candidates: list[dict[str, str]]
    fingerprint: dict[str, Any] = field(default_factory=dict)
    frame: str = ""  # 요소가 iframe 안에 있으면 그 iframe 주소의 일부 (예: /popup/search). 비어 있으면 화면 본문


class SelectorProvider(Protocol):
    def get(self, key: str) -> SelectorEntry: ...


class FileSelectorProvider:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._data: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))

    def get(self, key: str) -> SelectorEntry:
        if key not in self._data:
            raise KeyError(f"셀렉터 저장소에 '{key}'가 없습니다 ({self.path})")
        item = self._data[key]
        return SelectorEntry(key=key, candidates=item.get("candidates", []), fingerprint=item.get("fingerprint", {}),
                             frame=item.get("frame", ""))


class ApiSelectorProvider:
    """전사 셀렉터 저장소 조회 API를 쓴다. Runner는 DB에 직접 붙지 않는다.

    환경 변수: A360KIT_SELECTOR_API_URL, A360KIT_SELECTOR_API_TOKEN
    API가 잠깐 죽어도 과제가 멈추지 않도록 마지막으로 받은 값을 파일에 남겨 두고, 통신 실패 때만 그 값을 쓴다.
    """

    def __init__(self, base_url: str | None = None, token: str | None = None,
                 cache_path: str | Path | None = None, timeout: float = 5.0):
        self.base_url = (base_url or os.environ.get("A360KIT_SELECTOR_API_URL", "")).rstrip("/")
        self.token = token or os.environ.get("A360KIT_SELECTOR_API_TOKEN")
        if not self.base_url:
            raise ValueError("셀렉터 조회 API 주소가 없습니다 (A360KIT_SELECTOR_API_URL).")
        self.timeout = timeout
        self.cache_path = Path(cache_path) if cache_path else Path.home() / ".a360kit" / "selector_cache.json"
        self._mem: dict[str, SelectorEntry] = {}
        self.used_stale: list[str] = []  # API 실패로 캐시 값을 쓴 키

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _read_cache(self) -> dict[str, Any]:
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_cache(self, key: str, item: dict[str, Any]) -> None:
        try:
            cache = self._read_cache()
            cache[key] = item
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.cache_path)
        except OSError:
            pass  # 캐시는 있으면 좋은 것. 못 써도 과제는 계속한다

    def get(self, key: str) -> SelectorEntry:
        if key in self._mem:
            return self._mem[key]
        try:
            item = self._request("GET", "/v1/selectors/" + urllib.parse.quote(key, safe=""))
            self._write_cache(key, item)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise KeyError(f"셀렉터 저장소에 '{key}'가 없습니다 ({self.base_url})") from None
            raise RuntimeError(f"셀렉터 조회 API 오류 {e.code} ({key})") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            item = self._read_cache().get(key)
            if item is None:
                raise RuntimeError(f"셀렉터 조회 API에 연결할 수 없고 캐시에도 '{key}'가 없습니다: {e}") from None
            self.used_stale.append(key)
        entry = SelectorEntry(key=key, candidates=item.get("candidates", []), fingerprint=item.get("fingerprint", {}),
                              frame=item.get("frame", ""))
        self._mem[key] = entry
        return entry

    def report(self, event: dict[str, Any]) -> None:
        """실행 이벤트(fallback, healed, not_found)를 저장소로 보낸다. 실패해도 과제에 영향을 주지 않는다."""
        try:
            self._request("POST", "/v1/events", event)
        except Exception:
            pass


def to_playwright(candidate: dict[str, str]) -> str:
    t, v = candidate.get("type", "css"), candidate["value"]
    return {"css": f"css={v}", "xpath": f"xpath={v}", "text": f"text={v}"}.get(t, v)
