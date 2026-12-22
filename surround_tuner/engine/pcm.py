"""Read the PCM that ``pw-record ... -`` writes to stdout.

Older PipeWire versions write bare little-endian samples. Newer ones (1.4 and
later) wrap them in a Sun AU container instead: a short header, then
*big-endian* samples. Their ``--raw`` flag turns that off, but older versions
reject the flag, so we recognise the header.
"""

from __future__ import annotations

import numpy as np

AU_MAGIC = b".snd"
AU_MIN_HEADER = 24


class PcmDecoder:
    """Turns a byte stream, cut anywhere, into ``(frames, channels)`` arrays."""

    def __init__(self, channels: int, fmt: str = "f4") -> None:
        self.channels = channels
        self._dtype = np.dtype("<" + fmt)
        self._buf = b""
        self._started = False

    def _start(self) -> bool:
        """Skip the header, if there is one. False while it is incomplete."""
        head = self._buf[:4]
        if len(head) < 4:
            return False
        if head == AU_MAGIC:
            if len(self._buf) < 8:
                return False
            offset = max(AU_MIN_HEADER, int.from_bytes(self._buf[4:8], "big"))
            if len(self._buf) < offset:
                return False
            self._buf = self._buf[offset:]
            self._dtype = self._dtype.newbyteorder(">")
        self._started = True
        return True

    def feed(self, data: bytes) -> np.ndarray:
        self._buf += data
        if not self._started and not self._start():
            return np.empty((0, self.channels), self._dtype)
        frame = self._dtype.itemsize * self.channels
        n = len(self._buf) // frame
        out = np.frombuffer(self._buf, self._dtype, n * self.channels).reshape(n, self.channels)
        self._buf = self._buf[n * frame:]
        return out
