"""Live levels of the sound going into and out of the Surround Tuner graph.

A :class:`LevelTap` runs ``pw-record`` on one of the engine's nodes and keeps
the peak of every channel. It only listens: it is a passive stream, so it never
keeps the sound card awake, and it changes nothing in the audio path.
"""

from __future__ import annotations

import json
import math
import subprocess
import threading
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from ..model import CHANNELS, MODE_HEADPHONES, Profile
from . import host
from .pcm import PcmDecoder
from .pwconfig import OUR_NODE_PREFIX, OUTPUT_NAME, SINK_NAME

RATE = 48000
BLOCK = 1024  # frames per reading, about 21 ms
FLOOR_DB = -120.0
# Digital silence is far below this and anything audible is above it, also
# with the system volume turned well down.
PLAYING_DB = -70.0
# Samples at exactly full scale are normal in loud music. Only more than that
# is cut off by the sound card.
CLIP_DB = 0.05

IN = "in"    # what apps and the TV input play, after the upmix
OUT = "out"  # what goes to the speakers, after all processing


def tap_channels(which: str, profile: Profile) -> tuple[str, ...]:
    if which == OUT and profile.mode == MODE_HEADPHONES:
        return ("FL", "FR")
    return CHANNELS


def record_argv(which: str, channels: tuple[str, ...]) -> list[str]:
    props = {
        "node.name": f"{OUR_NODE_PREFIX}.meter.{which}",
        "node.description": "Surround Tuner level meter",
        "node.passive": True,
        # Wait for our own node when the engine restarts, instead of moving
        # to another source such as a microphone.
        "node.dont-fallback": True,
        "node.dont-move": True,
        "node.linger": True,
        "node.virtual": True,
        "stream.monitor": True,
        "stream.dont-remix": True,
        # A volume remembered for another recording must not scale the meters.
        "state.restore-props": False,
        "state.restore-target": False,
    }
    if which == IN:
        props["stream.capture.sink"] = True
    return [
        "pw-record", f"--target={SINK_NAME if which == IN else OUTPUT_NAME}",
        f"--rate={RATE}", f"--channels={len(channels)}", f"--channel-map={','.join(channels)}",
        "--format=f32", f"--latency={BLOCK}", f"--properties={json.dumps(props)}", "-",
    ]


def to_db(peak: float) -> float:
    if not peak > 0:  # also catches NaN
        return FLOOR_DB
    return max(FLOOR_DB, 20 * math.log10(peak))


class LevelTap:
    """Reads one node on a background thread until :meth:`stop`."""

    def __init__(self, which: str, channels: tuple[str, ...]) -> None:
        self.which = which
        self.channels = channels
        self.failed = False  # the recorder keeps exiting, or isn't installed
        self._lock = threading.Lock()
        self._blocks: deque[tuple[int, np.ndarray]] = deque(maxlen=50)
        self._seq = 0
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"meter-{which}")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def since(self, seq: int) -> tuple[int, dict[str, float] | None]:
        """Highest peak per channel, in dBFS, of everything after ``seq``, and
        the ``seq`` to pass next time. ``None`` when nothing new came in."""
        with self._lock:
            new = [peaks for n, peaks in self._blocks if n > seq]
            latest = self._seq
        if not new:
            return latest, None
        top = np.max(new, axis=0)
        return latest, {ch: to_db(float(v)) for ch, v in zip(self.channels, top)}

    def push(self, frames: np.ndarray) -> None:
        for i in range(0, len(frames), BLOCK):
            peaks = np.abs(frames[i:i + BLOCK]).max(axis=0)
            with self._lock:
                self._seq += 1
                self._blocks.append((self._seq, peaks))

    # ---- worker ----------------------------------------------------------

    def _run(self) -> None:
        failures = 0
        while not self._stop.is_set():
            got_data = self._record()
            if self._stop.is_set():
                return
            failures = 0 if got_data else failures + 1
            self.failed = failures >= 3
            self._stop.wait(min(5.0, 0.5 * 2 ** min(failures, 4)))

    def _record(self) -> bool:
        with self._lock:
            if self._stop.is_set():
                return False
            proc = self._proc = host.open_stream(record_argv(self.which, self.channels))
        if proc is None:
            return False
        decoder = PcmDecoder(len(self.channels))
        got_data = False
        with proc:
            while chunk := proc.stdout.read1(65536):
                frames = decoder.feed(chunk)
                if len(frames):
                    got_data = True
                    self.failed = False
                    self.push(frames)
        return got_data


class LevelMonitor:
    """Shares taps between the views that show levels, and runs them only
    while at least one view needs them."""

    def __init__(self) -> None:
        self._taps: dict[str, LevelTap] = {}
        self._users: dict[str, int] = {}

    def acquire(self, which: str, profile: Profile) -> None:
        self._users[which] = self._users.get(which, 0) + 1
        self.tap(which, profile)

    def release(self, which: str) -> None:
        self._users[which] = max(0, self._users.get(which, 0) - 1)
        if not self._users[which] and which in self._taps:
            self._taps.pop(which).stop()

    def tap(self, which: str, profile: Profile) -> LevelTap | None:
        """The running tap, replaced when the number of channels changed."""
        if not self._users.get(which):
            return None
        channels = tap_channels(which, profile)
        tap = self._taps.get(which)
        if tap is None or tap.channels != channels:
            if tap is not None:
                tap.stop()
            tap = self._taps[which] = LevelTap(which, channels)
            tap.start()
        return tap

    def close(self) -> None:
        for tap in self._taps.values():
            tap.stop()
        self._taps.clear()
        self._users.clear()


@dataclass
class Channel:
    """How one meter moves: up at once, down at a steady rate, with a peak
    marker that waits before it falls."""

    level: float = FLOOR_DB
    hold: float = FLOOR_DB
    held_for: float = 0.0
    quiet_for: float = math.inf

    @property
    def playing(self) -> bool:
        return self.quiet_for < Ballistics.PLAYING_S


@dataclass
class Ballistics:
    FALL_DB_S = 40.0
    HOLD_S = 1.5
    HOLD_FALL_DB_S = 25.0
    # Speech and music have gaps; don't flicker between playing and silent.
    PLAYING_S = 1.5

    channels: dict[str, Channel] = field(default_factory=dict)

    def __getitem__(self, name: str) -> Channel:
        return self.channels.setdefault(name, Channel())

    def update(self, peaks: dict[str, float] | None, dt: float) -> bool:
        """Advance by ``dt`` seconds. ``None`` means no new reading, so the
        meters only fall. Returns whether anything visible moved."""
        moved = False
        for name in peaks or ():
            self[name]  # create it
        for name, c in self.channels.items():
            peak = (peaks or {}).get(name, FLOOR_DB)
            before = (c.level, c.hold, c.playing)
            c.level = max(peak, FLOOR_DB, c.level - self.FALL_DB_S * dt)
            c.held_for += dt
            if peak >= c.hold:
                c.hold, c.held_for = peak, 0.0
            elif c.held_for > self.HOLD_S:
                c.hold = max(c.level, c.hold - self.HOLD_FALL_DB_S * dt)
            c.quiet_for = 0.0 if peak > PLAYING_DB else c.quiet_for + dt
            moved |= (c.level, c.hold, c.playing) != before
        return moved

    def playing(self) -> list[str]:
        return [n for n in CHANNELS if n in self.channels and self.channels[n].playing]


def names_list(names: list[str]) -> str:
    """"a", "a and b", "a, b and c"."""
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def preamp_after_clip(preamp_db: float, over_db: float) -> float:
    """The preamp that brings a peak of ``over_db`` above full scale back to
    about 1 dB below it, in the half-dB steps the Overview page uses."""
    return max(-30.0, math.floor((preamp_db - over_db - 1.0) * 2) / 2)
