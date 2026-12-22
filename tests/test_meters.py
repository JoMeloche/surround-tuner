import json
import math
import struct
import sys

import numpy as np
import pytest

from surround_tuner.engine import host, meters
from surround_tuner.engine.meters import IN, OUT, Ballistics, LevelMonitor, LevelTap
from surround_tuner.engine.pcm import PcmDecoder
from surround_tuner.engine.service import peak_dbfs
from surround_tuner.model import CHANNELS, Profile


def _au(fmt_code: int, channels: int, payload: bytes) -> bytes:
    # What pw-record 1.4+ writes to stdout; 32-byte header to prove we read the offset.
    return b".snd" + struct.pack(">5I", 32, 0, fmt_code, 48000, channels) + b"\0" * 8 + payload


@pytest.mark.parametrize("step", [1, 3, 7, 1000])
def test_decoder_reads_raw_and_au_in_any_chunks(step):
    want = np.arange(24, dtype=np.float32).reshape(3, 8) / 24
    for data in (want.astype("<f4").tobytes(), _au(6, 8, want.astype(">f4").tobytes())):
        dec = PcmDecoder(8)
        got = np.concatenate([dec.feed(data[i:i + step]) for i in range(0, len(data), step)])
        assert np.allclose(got, want)


def test_tv_input_level_with_au_header():
    # A silent input must read silent although the header itself isn't zeros.
    assert peak_dbfs(_au(3, 2, b"\0" * 64)) == -120.0
    assert peak_dbfs(_au(3, 2, struct.pack(">2h", 16384, 1))) == pytest.approx(-6.02, abs=0.01)


def test_tap_reports_each_reading_once():
    tap = LevelTap(OUT, CHANNELS)
    frames = np.zeros((2048, 8), np.float32)
    frames[10, 0], frames[2000, 2] = -0.5, 1.0
    tap.push(frames)
    seq, peaks = tap.since(0)
    assert peaks["FL"] == pytest.approx(-6.02, abs=0.01)
    assert peaks["FC"] == 0.0
    assert peaks["SR"] == -120.0
    assert tap.since(seq) == (seq, None)


def test_to_db_handles_bad_samples():
    assert meters.to_db(float("nan")) == -120.0
    assert meters.to_db(0.0) == -120.0


def test_record_command_never_falls_back_to_a_microphone():
    for which, target in ((IN, "surround_tuner"), (OUT, "surround_tuner.output")):
        argv = meters.record_argv(which, CHANNELS)
        assert f"--target={target}" in argv
        props = json.loads(next(a for a in argv if a.startswith("--properties=")).split("=", 1)[1])
        assert props["node.dont-fallback"] and props["node.passive"]
        assert props.get("stream.capture.sink", False) is (which == IN)


def test_ballistics():
    b = Ballistics()
    assert b.update({"FL": -10.0, "FR": -120.0}, 0.03)
    assert b["FL"].level == b["FL"].hold == -10.0
    assert b.playing() == ["FL"]
    b.update(None, 0.5)
    assert b["FL"].level == pytest.approx(-30.0)
    assert b["FL"].hold == -10.0
    assert b.playing() == ["FL"]  # a short gap
    for _ in range(200):
        b.update(None, 0.1)
    assert b["FL"].level == b["FL"].hold == -120.0
    assert b.playing() == []
    assert not b.update(None, 0.1)  # at rest: nothing to redraw


def test_monitor_shares_taps_and_follows_the_mode(monkeypatch):
    # Stands in for pw-record: one block at half scale, then waits.
    code = ("import sys,time,array;"
            "sys.stdout.buffer.write(array.array('f',[.5]*8*1024).tobytes());"
            "sys.stdout.flush();time.sleep(30)")
    monkeypatch.setattr(meters, "record_argv", lambda *_: [sys.executable, "-c", code])
    monkeypatch.setattr(host, "in_flatpak", lambda: False)
    m, p = LevelMonitor(), Profile()
    m.acquire(OUT, p)
    m.acquire(OUT, p)
    tap = m.tap(OUT, p)
    m.release(OUT)
    assert m.tap(OUT, p) is tap
    p.mode = "headphones"
    phones = m.tap(OUT, p)
    assert phones is not tap and phones.channels == ("FL", "FR")
    m.release(OUT)
    assert m.tap(OUT, p) is None
    for t in (tap, phones):
        t.join(5)
        assert not t._thread.is_alive()


def test_preamp_after_clip():
    assert meters.preamp_after_clip(-3.0, 2.2) == -6.5
    assert meters.preamp_after_clip(-29.0, 10.0) == -30.0
    assert math.isclose(meters.preamp_after_clip(0.0, 0.1), -1.5)


def test_names_list():
    assert meters.names_list(["a"]) == "a"
    assert meters.names_list(["a", "b", "c"]) == "a, b and c"
