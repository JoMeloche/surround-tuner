"""Follow what PipeWire is doing, without polling.

``GraphMonitor`` keeps one ``pw-dump --monitor`` running and calls back with a
small ``Snapshot`` whenever the playing apps or the volume change.
``InputListener`` follows the level of a capture device, to notice when the TV
starts and stops playing. Both call back on their own thread.
"""

from __future__ import annotations

import json
import math
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator

from . import devices, host
from .pwconfig import SINK_NAME

RESTART_DELAY_S = 2.0
RESTART_DELAY_MAX_S = 30.0


@dataclass(frozen=True)
class Snapshot:
    apps: tuple[devices.PlayingApp, ...] = ()
    # Our own output while processing is on, else the default output.
    volume: devices.Volume | None = None
    # Ids of all app streams, to notice new ones.
    streams: tuple[int, ...] = ()
    pulse_streams: bool = False


def snapshot(dump: list[dict[str, Any]]) -> Snapshot:
    volume = devices.node_volume(SINK_NAME, dump)
    if volume is None:
        volume = devices.node_volume(devices.default_sink_name(dump), dump)
    return Snapshot(
        apps=tuple(devices.playing_apps(dump)),
        volume=volume,
        streams=tuple(sorted(devices.app_stream_ids(dump))),
        pulse_streams=devices.pulse_streams_exist(dump),
    )


def split_chunks(lines: Iterable[str]) -> Iterator[Any]:
    """Yield each JSON array from pw-dump's monitor output."""
    buffer: list[str] = []
    for line in lines:
        buffer.append(line)
        # Arrays are pretty-printed, so only a closing bracket at the very
        # start of a line can end one.
        if line.startswith("]") or (len(buffer) == 1 and line.rstrip().endswith("]")):
            try:
                yield json.loads("".join(buffer))
            except ValueError:
                pass
            buffer = []


class _Follower:
    """Runs a command in a thread and restarts it when it ends."""

    def __init__(self, argv: list[str], name: str) -> None:
        self._argv = argv
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            if self._proc is not None:
                self._proc.terminate()

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def _run(self) -> None:
        delay = RESTART_DELAY_S
        while not self.stopped:
            started = time.monotonic()
            with self._lock:
                if self.stopped:
                    return
                self._proc = host.popen_stream(self._argv)
            if self._proc is not None:
                try:
                    self._read(self._proc)
                finally:
                    self._proc.terminate()
                    self._proc.stdout.close()
                    self._proc.wait()
            self._ended()
            # Back off while the device is unplugged or PipeWire is down.
            delay = RESTART_DELAY_S if time.monotonic() - started > 10 else min(RESTART_DELAY_MAX_S, delay * 2)
            self._stop.wait(delay)

    def _read(self, proc: subprocess.Popen) -> None:
        raise NotImplementedError

    def _ended(self) -> None:
        """The command stopped; it is started again after a moment."""


class GraphMonitor(_Follower):
    def __init__(self, on_change: Callable[[Snapshot], None]) -> None:
        super().__init__(["pw-dump", "--monitor"], "graph-monitor")
        self._on_change = on_change
        self._last: Snapshot | None = None

    def _emit(self, snap: Snapshot) -> None:
        if snap != self._last and not self.stopped:
            self._last = snap
            self._on_change(snap)

    def _read(self, proc: subprocess.Popen) -> None:
        state = devices.DumpState()
        for chunk in split_chunks(line.decode("utf-8", "replace") for line in proc.stdout):
            if self.stopped:
                return
            state.update(chunk)
            self._emit(snapshot(state.dump()))

    def _ended(self) -> None:
        self._emit(Snapshot())


# Below this the input counts as silent. Optical PCM silence is digital zero,
# so anything audible is far above it.
SIGNAL_DB = -70.0
LISTEN_RATE = 8000
WINDOW_S = 0.5


class InputListener(_Follower):
    """Reports whether sound is coming in on a capture device."""

    def __init__(self, device: str, on_change: Callable[[bool], None]) -> None:
        super().__init__([
            "pw-record", f"--target={device}", f"--rate={LISTEN_RATE}", "--channels=1", "--format=s16",
            "--latency=200ms", "--media-role=Production",
            # Never listen to another input, such as a webcam's microphone,
            # when this one is unplugged.
            "-P", "{ node.name = surround_tuner.listen node.dont-fallback = true node.dont-reconnect = true "
                  "node.dont-move = true }",
            "-",
        ], "input-listener")
        self.device = device
        self._on_change = on_change
        self._playing = False

    def _set(self, playing: bool) -> None:
        if playing != self._playing and not self.stopped:
            self._playing = playing
            self._on_change(playing)

    def _read(self, proc: subprocess.Popen) -> None:
        from .service import peak_dbfs

        size = int(LISTEN_RATE * WINDOW_S) * 2
        quiet_since = time.monotonic()
        while not self.stopped:
            data = proc.stdout.read(size)
            if len(data) < size:
                return
            level = peak_dbfs(data)
            now = time.monotonic()
            if math.isfinite(level) and level > SIGNAL_DB:
                quiet_since = now
                self._set(True)
            elif now - quiet_since > 1.0:
                self._set(False)

    def _ended(self) -> None:
        self._set(False)
