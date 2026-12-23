"""Room measurement: play sweeps, record the microphone, turn it into settings.

The sweeps go straight to the sound card (or to the TV split sink when the
centre plays on the TV), bypassing Surround Tuner's processing, so we measure
the speakers and the room as they are.
"""

from __future__ import annotations

import json
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .. import paths
from ..dsp import eqfit, sweep
from ..dsp.hrir import write_wav_float
from ..dsp.wavio import read_wav
from ..model import CHANNELS, SPEED_OF_SOUND, Profile
from . import devices, host
from .pwconfig import OUR_NODE_PREFIX, SPLIT_NAME, uses_split

GRID = sweep.log_grid(48)
MIN_SNR_DB = 20.0


# ---- microphones -------------------------------------------------------------

def parse_sources(dump: list[dict[str, Any]]) -> list[devices.Sink]:
    out = []
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("media.class") != "Audio/Source":
            continue
        name = props.get("node.name", "")
        # Our own microphone has noise and echo removed, which would remove the
        # sweeps too. Measuring always needs the real one.
        if not name or name.startswith(OUR_NODE_PREFIX):
            continue
        out.append(devices.Sink(
            id=int(obj.get("id", 0)), name=name,
            description=props.get("node.description") or name,
            channels=int(props.get("audio.channels") or 0), positions=(),
        ))
    return sorted(out, key=lambda s: s.description.lower())


def list_sources() -> list[devices.Sink]:
    return parse_sources(devices.pw_dump())


def load_calibration(path: str | None) -> np.ndarray:
    """Microphone calibration (e.g. miniDSP UMIK-1 files: "freq dB" per line),
    sampled on GRID. Zero when there is none."""
    if not path:
        return np.zeros(len(GRID))
    freqs, gains = [], []
    for line in Path(path).read_text(errors="replace").splitlines():
        parts = line.replace(",", " ").replace(";", " ").split()
        if len(parts) < 2:
            continue
        try:
            f, g = float(parts[0]), float(parts[1])
        except ValueError:
            continue  # header lines
        freqs.append(f)
        gains.append(g)
    if len(freqs) < 2:
        raise ValueError("no frequency/gain pairs found in the calibration file")
    order = np.argsort(freqs)
    return np.interp(np.log(GRID), np.log(np.array(freqs)[order]), np.array(gains)[order])


# ---- stored measurements -------------------------------------------------------------

@dataclass
class ChannelData:
    arrival_s: float
    level_db: float
    snr_db: float
    responses: list[list[float]] = field(default_factory=list)  # one per position, on GRID

    def average(self) -> np.ndarray:
        stack = np.array(self.responses)
        return 10 * np.log10(np.mean(10 ** (stack / 10), axis=0))


@dataclass
class RoomData:
    channels: dict[str, ChannelData] = field(default_factory=dict)
    positions: int = 0
    measured_at: str = ""
    # Whether every position was measured with a microphone calibration.
    calibrated: bool = False

    def save(self, path: Path | None = None) -> None:
        path = path or paths.measurement_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "grid": [round(float(f), 3) for f in GRID],
            "positions": self.positions,
            "measured_at": self.measured_at,
            "calibrated": self.calibrated,
            "channels": {
                ch: {"arrival_s": c.arrival_s, "level_db": c.level_db, "snr_db": c.snr_db,
                     "responses": [[round(float(v), 2) for v in r] for r in c.responses]}
                for ch, c in self.channels.items()
            },
        }
        path.write_text(json.dumps(data))

    @classmethod
    def load(cls, path: Path | None = None) -> "RoomData | None":
        path = path or paths.measurement_path()
        try:
            data = json.loads(path.read_text())
            if len(data["grid"]) != len(GRID):
                return None
            chans = {ch: ChannelData(c["arrival_s"], c["level_db"], c["snr_db"], c["responses"])
                     for ch, c in data["channels"].items()}
            return cls(chans, data.get("positions", 1), data.get("measured_at", ""),
                       bool(data.get("calibrated", False)))
        except (OSError, ValueError, KeyError, TypeError):
            return None


def _level_band(channel: str) -> tuple[float, float]:
    return (40.0, 80.0) if channel == "LFE" else (500.0, 2000.0)


def add_results(room: RoomData | None, results: list[sweep.ChannelResult], calibration: np.ndarray,
                main_position: bool, calibrated: bool = False) -> RoomData:
    """Merge one recording's results. The first (main) position sets levels
    and distances; later positions only add to the averaged responses."""
    if room is None or main_position:
        room = RoomData(calibrated=calibrated)
    else:
        room.calibrated = room.calibrated and calibrated
    for r in results:
        smoothed = sweep.smooth(r.freqs, r.response_db, GRID, fraction=6.0) - calibration
        level = sweep.band_level(GRID, smoothed, *_level_band(r.channel))
        if main_position or r.channel not in room.channels:
            room.channels[r.channel] = ChannelData(r.arrival_s, level, r.snr_db, [])
        room.channels[r.channel].responses.append(list(smoothed))
    room.positions += 1
    room.measured_at = time.strftime("%Y-%m-%d %H:%M")
    return room


# ---- turning measurements into settings ------------------------------------------------

def fit_options(profile: Profile, channel: str, has_speaker_eq: bool | None = None,
                calibrated: bool = False) -> eqfit.FitOptions:
    rc = profile.room
    xover = profile.bass.crossover_hz
    spk = profile.speakers[channel]
    if channel == "LFE":
        return eqfit.FitOptions(f_lo=20.0, f_hi=min(250.0, xover * 1.6), max_bands=min(6, rc.max_bands),
                                max_boost_db=rc.max_boost_db)
    small = profile.bass.enabled and not spk.large
    # Below the crossover a small speaker gets no signal, and its natural
    # roll-off there is not something to correct.
    f_lo = xover if small else 30.0
    f_hi = rc.max_freq_hz
    if spk.speaker_eq if has_speaker_eq is None else has_speaker_eq:
        # Auto EQ already corrects the speaker itself; above the handover the
        # room correction leaves it alone.
        f_hi = min(f_hi, rc.handover_hz)
    elif not calibrated:
        # An uncalibrated microphone (a USB voice mic, say) colours the
        # mids and treble by several dB, the same for every speaker, and
        # the fit would "correct" the mic. Below the handover the room
        # dominates and the mic is close enough to flat.
        f_hi = min(f_hi, rc.handover_hz)
    f_hi = max(f_hi, f_lo * 2)
    return eqfit.FitOptions(f_lo=f_lo, f_hi=f_hi, max_bands=rc.max_bands, max_boost_db=rc.max_boost_db,
                            max_q_high=ROOM_MAX_Q_HIGH, high_from_hz=TRANSITION_HZ)


# Below about 300 Hz a room has a few strong, narrow modes that sound the same
# all over the sofa and are worth cutting precisely. Above it, the response
# at the seat is a dense comb of reflections that changes every few
# centimetres, so room correction follows the broad trend only.
TRANSITION_HZ = 300.0
ROOM_MAX_Q_HIGH = 3.0


def fit_view(response_db: np.ndarray) -> np.ndarray:
    """The response the room EQ is fitted to: as measured (1/6 octave) in the
    bass, easing to 1/3-octave smoothing by twice the transition frequency."""
    wider = sweep.smooth(GRID, response_db, GRID, fraction=6.0)
    w = np.clip(np.log2(GRID / TRANSITION_HZ), 0.0, 1.0)
    return (1 - w) * response_db + w * wider


# Crossovers an AV receiver typically offers; suggestions snap to these.
CROSSOVER_STEPS = (60.0, 80.0, 100.0, 120.0, 150.0, 180.0, 200.0, 250.0)


def roll_off_hz(response_db: np.ndarray, drop_db: float = 10.0) -> float:
    """Where a speaker's bass has fallen ``drop_db`` below its midrange
    (250 Hz to 1 kHz), searching down from 500 Hz. Smoothed to 1/3 octave
    so a single room dip doesn't count as the roll-off."""
    r = sweep.smooth(GRID, response_db, GRID, fraction=3.0)
    ref = float(np.median(r[(GRID >= 250) & (GRID <= 1000)]))
    i = int(np.argmin(np.abs(GRID - 500)))
    while i > 0 and r[i - 1] >= ref - drop_db:
        i -= 1
    return float(GRID[i])


def suggested_crossover(profile: Profile, room: RoomData | None) -> float | None:
    """A crossover that hands the subwoofer the bass your small speakers
    can't play, from where they measured 10 dB down. None when bass
    management is off or the measurement can't tell."""
    good = usable(room)
    if not profile.bass.enabled or "LFE" not in good:
        return None
    small = [ch for ch in good if ch != "LFE" and not profile.speakers[ch].large]
    if not small:
        return None
    f = float(np.median([roll_off_hz(good[ch].average()) for ch in small]))
    return min(CROSSOVER_STEPS, key=lambda s: abs(np.log(s / f)))


@dataclass
class Correction:
    """How one speaker's corrections stack up, all on GRID in dB."""

    measured: np.ndarray       # what the mic heard, levelled to 0 dB
    with_speaker: np.ndarray   # ... with the Auto EQ speaker correction added
    target: np.ndarray
    bands: list                # room EQ fitted on top of the speaker correction
    corrected: np.ndarray      # ... with both corrections
    f_hi: float                # highest frequency room correction works on


def speaker_eq_db(bands) -> np.ndarray:
    return eqfit.predicted(GRID, np.zeros(len(GRID)), [b for b in bands if b.enabled])


def correction_for(profile: Profile, room: RoomData, channel: str,
                   speaker_eq: list | None = None) -> Correction:
    """Fit room EQ for one channel. The speaker's Auto EQ correction (or
    ``speaker_eq``, to preview one before applying it) is added to the
    measurement first, so room EQ only fixes what is left."""
    data = room.channels[channel]
    spk_eq = profile.speakers[channel].speaker_eq if speaker_eq is None else speaker_eq
    measured = data.average() - data.level_db
    with_speaker = measured + speaker_eq_db(spk_eq)
    target = eqfit.target_curve(GRID, "flat" if channel == "LFE" else profile.room.target)
    opt = fit_options(profile, channel, bool(spk_eq), room.calibrated)
    bands = eqfit.fit(GRID, fit_view(with_speaker) if channel != "LFE" else with_speaker, target, opt)
    corrected = eqfit.predicted(GRID, with_speaker, bands)
    return Correction(measured, with_speaker, target, bands, corrected, opt.f_hi)


def usable(room: RoomData | None) -> dict[str, ChannelData]:
    if room is None:
        return {}
    return {ch: d for ch, d in room.channels.items() if d.snr_db >= MIN_SNR_DB}


def refit_room_eq(profile: Profile, room: RoomData | None) -> None:
    """Re-fit room EQ from the saved measurement, for instance after the
    target or a speaker's Auto EQ correction changed."""
    for ch in usable(room):
        profile.speakers[ch].room_eq = correction_for(profile, room, ch).bands


def level_shift_db(channel: str, old_bands, new_bands) -> float:
    """How much a change of speaker correction changes the loudness that
    room correction levelled the speaker by."""
    lo, hi = _level_band(channel)
    old = sweep.band_level(GRID, speaker_eq_db(old_bands), lo, hi)
    new = sweep.band_level(GRID, speaker_eq_db(new_bands), lo, hi)
    return new - old


def apply_to_profile(profile: Profile, room: RoomData) -> list[str]:
    """Set levels, distances and room EQ from the measurement. Returns the
    channels that were skipped because the microphone barely heard them."""
    good = usable(room)
    skipped = [ch for ch in room.channels if ch not in good]
    # Levels are matched as they will sound, with any Auto EQ speaker
    # correction in place.
    heard = {ch: d.level_db + level_shift_db(ch, [], profile.speakers[ch].speaker_eq)
             for ch, d in good.items()}
    mains = [lvl for ch, lvl in heard.items() if ch != "LFE"]
    reference = float(np.mean(mains)) if mains else 0.0

    # Distances: keep the user's distance for the speaker that arrived first
    # and place the others by how much later their sound arrived.
    if good:
        first = min(good, key=lambda ch: good[ch].arrival_s)
        base = profile.speakers[first].distance_m
        for ch, d in good.items():
            profile.speakers[ch].distance_m = round(base + (d.arrival_s - good[first].arrival_s) * SPEED_OF_SOUND, 2)

    for ch in good:
        spk = profile.speakers[ch]
        spk.level_db = round(float(np.clip(reference - heard[ch], -12, 12)) * 2) / 2
        spk.room_eq = correction_for(profile, room, ch).bands
    profile.room.enabled = True
    return skipped


def set_speaker_eq(profile: Profile, room: RoomData | None, channels, bands, source: str) -> None:
    """Give speakers an Auto EQ correction, keep the levels room correction
    set, and re-fit room EQ on top of it."""
    good = usable(room)
    for ch in channels:
        spk = profile.speakers[ch]
        new = [type(b)(**vars(b)) for b in bands]
        if ch in good and profile.room.enabled:
            shift = level_shift_db(ch, spk.speaker_eq, new)
            spk.level_db = round(float(np.clip(spk.level_db - shift, -12, 12)) * 2) / 2
        spk.speaker_eq = new
        spk.speaker_eq_source = source if new else ""
    refit_room_eq(profile, room)


# ---- running a measurement ------------------------------------------------------------------

class Measurement:
    def __init__(self) -> None:
        self.cancelled = False
        self._rec = None

    def cancel(self) -> None:
        self.cancelled = True
        if self._rec is not None and self._rec.poll() is None:
            self._rec.send_signal(signal.SIGINT)

    def run(self, profile: Profile, source: str, channels: list[str],
            on_step: Callable[[str], None] | None = None) -> list[sweep.ChannelResult]:
        if not profile.output_device:
            raise RuntimeError("Choose an output device first")
        target = SPLIT_NAME if uses_split(profile) else profile.output_device
        plan = sweep.Plan(channels=channels, level_db=profile.room.sweep_level_db)
        signal_data = sweep.build_signal(plan, list(CHANNELS))
        work = paths.measurement_dir()
        work.mkdir(parents=True, exist_ok=True)
        sweep_path, rec_path = work / "sweeps.wav", work / "recording.wav"
        write_wav_float(sweep_path, signal_data, plan.rate)
        rec_path.unlink(missing_ok=True)

        if on_step:
            on_step("Starting the microphone")
        self._rec = host.spawn([
            "pw-record", f"--target={source}", "--rate=48000", "--channels=1", "--format=f32",
            # If the microphone goes away, fail instead of quietly recording
            # the system default, which may be our cleaned-up microphone.
            "--properties={ node.dont-fallback = true node.linger = true }",
            str(rec_path),
        ])
        if self._rec is None:
            raise RuntimeError("pw-record was not found")
        time.sleep(0.8)
        try:
            if on_step:
                on_step("Playing the test sweeps")
            res = host.run([
                "pw-play", f"--target={target}", "--channels=8",
                "--channel-map=" + ",".join(CHANNELS), str(sweep_path),
            ], timeout=plan.duration_s + 30)
            if self.cancelled:
                raise RuntimeError("Measurement cancelled")
            if not res.ok:
                raise RuntimeError(res.stderr.strip() or "Could not play the test sweeps")
            time.sleep(0.8)
        finally:
            if self._rec.poll() is None:
                self._rec.send_signal(signal.SIGINT)
                try:
                    self._rec.wait(timeout=5)
                except Exception:
                    self._rec.kill()
        if on_step:
            on_step("Analysing")
        if not rec_path.exists() or rec_path.stat().st_size < 1000:
            raise RuntimeError("Nothing was recorded. Is the microphone still connected?")
        data, rate = read_wav(rec_path)
        if rate != plan.rate:
            raise RuntimeError(f"The recording came back at {rate} Hz instead of {plan.rate} Hz")
        return sweep.analyse(data[0], plan)
