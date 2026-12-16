"""브라우저 화면을 영상 파일(.avi)로 남긴다. 스튜디오의 TEST 실행에서 쓴다.

Playwright의 영상 기능은 따로 내려받는 프로그램(ffmpeg)이 있어야 해서 사내 PC에서는 못 쓸 수 있다.
그래서 브라우저가 보내 주는 화면 그림(JPEG)을 그대로 이어 붙인 Motion-JPEG AVI를 직접 쓴다. 추가 설치가 필요 없고
Windows 기본 영상 프로그램으로 열린다. 사이트(브라우저) 화면만 담긴다. 비밀번호 칸은 브라우저가 점으로 가려 보여 준다.
"""
from __future__ import annotations

import base64
import struct
from pathlib import Path
from typing import Any

FPS = 5


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    return None


class AviWriter:
    """JPEG 그림을 시간 순서대로 받아 고정 속도(FPS)의 AVI로 쓴다. 그림이 안 바뀐 동안은 빈 조각(앞 그림 유지)을 넣는다."""

    def __init__(self, path: Path, fps: int = FPS):
        self.path, self.fps = Path(path), fps
        self.f: Any = None
        self.size: tuple[int, int] | None = None
        self.index: list[tuple[int, int]] = []  # (movi 기준 위치, 크기)
        self.t0: float | None = None
        self.movi = 0
        self.pending: tuple[int, bytes] | None = None

    def add(self, jpeg: bytes, t: float) -> None:
        size = _jpeg_size(jpeg)
        if size is None:
            return
        if self.f is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.f = open(self.path, "wb")
            self.size, self.t0 = size, t
            self.f.write(b"\0" * 212)  # 머리 자리. 끝낼 때 채운다
            self.f.write(b"LIST\0\0\0\0movi")
            self.movi = self.f.tell() - 4
        if size != self.size:
            return  # 크기가 다른 화면(다른 크기의 새 창)은 건너뛴다
        want = int((t - (self.t0 or t)) * self.fps)
        if self.pending is not None and want > self.pending[0]:
            self._flush()
        self.pending = (max(want, len(self.index)), jpeg)  # 같은 칸에 여러 장이 오면 마지막 것을 쓴다

    def _flush(self) -> None:
        if self.pending is not None:
            slot, jpeg = self.pending
            self.pending = None
            self._pad(slot)
            self._chunk(jpeg)

    def _pad(self, upto: int) -> None:
        while len(self.index) < upto:
            self._chunk(b"")

    def _chunk(self, data: bytes) -> None:
        self.index.append((self.f.tell() - self.movi, len(data)))
        self.f.write(b"00dc" + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b""))

    def close(self, end_t: float | None = None) -> bool:
        """파일을 완성한다. 그림이 하나도 없었으면 False."""
        if self.f is None:
            return False
        self._flush()
        if end_t is not None and self.t0 is not None:
            self._pad(int((end_t - self.t0) * self.fps) + 1)
        f, n, (w, h) = self.f, len(self.index), self.size or (0, 0)
        movi_end = f.tell()
        f.write(b"idx1" + struct.pack("<I", 16 * n))
        for off, size in self.index:
            f.write(b"00dc" + struct.pack("<III", 0x10, off, size))
        total = f.tell()
        big = max((s for _, s in self.index), default=0)
        avih = struct.pack("<14I", 1000000 // self.fps, big * self.fps, 0, 0x10, n, 0, 1, big, w, h, 0, 0, 0, 0)
        strh = b"vidsMJPG" + struct.pack("<IHHIIIIIIII4H", 0, 0, 0, 0, 1, self.fps, 0, n, big, 0xFFFFFFFF, 0, 0, 0, w, h)
        strf = struct.pack("<IiiHH4sIiiII", 40, w, h, 1, 24, b"MJPG", w * h * 3, 0, 0, 0, 0)
        strl = b"strl" + b"strh" + struct.pack("<I", len(strh)) + strh + b"strf" + struct.pack("<I", len(strf)) + strf
        hdrl = b"hdrl" + b"avih" + struct.pack("<I", len(avih)) + avih + b"LIST" + struct.pack("<I", len(strl)) + strl
        head = b"RIFF" + struct.pack("<I", total - 8) + b"AVI " + b"LIST" + struct.pack("<I", len(hdrl)) + hdrl
        assert len(head) == 212, len(head)
        f.seek(0)
        f.write(head)
        f.seek(self.movi - 4)
        f.write(struct.pack("<I", movi_end - self.movi))
        f.close()
        self.f = None
        return True


class ScreenRecorder:
    """브라우저(탭, 새 창 포함)의 화면을 AVI 하나로 남긴다. Chromium 계열(Edge, Chrome)에서만 된다.

    탭이 여러 개면 지금 조작하는 탭(focus로 알려 준 탭, 새로 열린 탭)의 화면만 담는다.
    """

    def __init__(self, bctx: Any, path: Path):
        self.w = AviWriter(path)
        self.bctx = bctx
        self.last_t: float | None = None
        self.active: Any = None
        self._sessions: list[Any] = []
        bctx.on("page", self._watch)

    def focus(self, page: Any) -> None:
        self.active = page

    def _watch(self, page: Any) -> None:
        self.active = page  # 새 탭이나 새 창은 앞에 뜬다
        try:
            cdp = self.bctx.new_cdp_session(page)

            def on_frame(ev: dict[str, Any]) -> None:
                try:
                    if self.active is not None and self.active is not page and not self.active.is_closed():
                        return  # 뒤에 있는 탭의 화면
                    t = float((ev.get("metadata") or {}).get("timestamp") or 0)
                    self.last_t = max(self.last_t or t, t)
                    self.w.add(base64.b64decode(ev["data"]), t)
                finally:
                    try:
                        cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
                    except Exception:
                        pass

            cdp.on("Page.screencastFrame", on_frame)
            cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 50, "maxWidth": 1280, "maxHeight": 800, "everyNthFrame": 1})
            self._sessions.append(cdp)
        except Exception:
            pass  # 영상은 덤이다. 안 되는 브라우저에서도 과제는 그대로 돌아야 한다

    def close(self) -> bool:
        for cdp in self._sessions:
            try:
                cdp.send("Page.stopScreencast")
            except Exception:
                pass
        try:
            return self.w.close(self.last_t)
        except Exception:
            return False
