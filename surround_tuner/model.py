"""The user's sound profile: everything the engine needs to build the DSP graph.

Profiles are plain dataclasses stored as JSON, so they are easy to inspect,
back up, and share.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

# PipeWire channel positions for a 7.1 layout, in the order the X4 exposes them.
CHANNELS: tuple[str, ...] = ("FL", "FR", "FC", "LFE", "RL", "RR", "SL", "SR")
MAIN_CHANNELS: tuple[str, ...] = tuple(c for c in CHANNELS if c != "LFE")

CHANNEL_LABELS = {
    "FL": "Front left",
    "FR": "Front right",
    "FC": "Centre",
    "LFE": "Subwoofer",
    "RL": "Rear left",
    "RR": "Rear right",
    "SL": "Side left",
    "SR": "Side right",
}

# Nominal ITU-R BS.775 azimuths in degrees (0 = front, positive = left).
CHANNEL_AZIMUTH = {
    "FL": 30.0,
    "FR": -30.0,
    "FC": 0.0,
    "LFE": 0.0,
    "RL": 150.0,
    "RR": -150.0,
    "SL": 90.0,
    "SR": -90.0,
}

EQ_KINDS = ("peaking", "lowshelf", "highshelf", "lowpass", "highpass", "notch")
SPEED_OF_SOUND = 343.0  # m/s at 20 °C

MODE_SPEAKERS = "speakers"
MODE_HEADPHONES = "headphones"


def _from_dict(cls, data: dict[str, Any] | None):
    """Build a dataclass from a dict, ignoring unknown keys and keeping defaults
    for missing ones, so older and newer profile files keep loading."""
    if data is None:
        return cls()
    known = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class EqBand:
    kind: str = "peaking"
    freq: float = 1000.0
    q: float = 1.0
    gain_db: float = 0.0
    enabled: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EqBand":
        band = _from_dict(cls, data)
        if band.kind not in EQ_KINDS:
            band.kind = "peaking"
        return band


@dataclass
class Speaker:
    channel: str = "FL"
    enabled: bool = True
    # A "large" speaker plays full range; a small one has its bass redirected.
    large: bool = False
    level_db: float = 0.0
    distance_m: float = 2.5
    invert: bool = False
    eq: list[EqBand] = field(default_factory=list)
    # Filled in by room correction; kept apart from the user's own EQ.
    room_eq: list[EqBand] = field(default_factory=list)
    # Filled in by Auto EQ from the speaker's own frequency response (a
    # published or quasi-anechoic measurement). Room correction is fitted on
    # top of it, so the two never correct the same thing twice.
    speaker_eq: list[EqBand] = field(default_factory=list)
    speaker_eq_source: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Speaker":
        data = dict(data)
        eq = [EqBand.from_dict(b) for b in data.pop("eq", None) or []]
        room_eq = [EqBand.from_dict(b) for b in data.pop("room_eq", None) or []]
        speaker_eq = [EqBand.from_dict(b) for b in data.pop("speaker_eq", None) or []]
        spk = _from_dict(cls, data)
        spk.eq = eq
        spk.room_eq = room_eq
        spk.speaker_eq = speaker_eq
        return spk


@dataclass
class BassManagement:
    enabled: bool = True
    crossover_hz: float = 80.0
    # Extra gain on the LFE channel itself. Film mixes put LFE at -10 dB, and
    # PipeWire passes it through as-is, so +10 dB is the reference setting.
    lfe_gain_db: float = 0.0
    sub_level_db: float = 0.0


@dataclass
class Upmix:
    """Stereo to 7.1 upmixing, done by PipeWire's own channel mixer on every
    stereo stream that plays into a surround sink."""

    enabled: bool = True
    method: str = "psd"  # "psd" (smart, steers ambience to the rears) or "simple"
    rear_delay_ms: float = 12.0
    stereo_widen: float = 0.0
    # PipeWire only fills the centre from stereo when this is above 0. The
    # centre is low-passed here, so a high value keeps voices full range.
    fc_cutoff_hz: float = 12000.0
    # Bass for the subwoofer already comes from bass redirection.
    lfe_cutoff_hz: float = 0.0


@dataclass
class Headphones:
    # "builtin" uses Surround Tuner's generated HRIR. Any other value is a path
    # to a 14-channel HeSuVi-layout WAV file.
    hrir: str = "builtin"
    room: float = 0.35  # amount of simulated room reflections (builtin HRIR)
    lfe_gain_db: float = -3.0
    # Headphone correction from the AutoEq database. Only used on headphones,
    # so it never changes how the speakers sound.
    eq: list[EqBand] = field(default_factory=list)
    eq_name: str = ""


@dataclass
class CentreOutput:
    """Send the centre channel to another device, such as a TV over HDMI."""

    device: str | None = None
    # TVs process audio and usually play it later than the speakers. The other
    # channels are delayed by this amount so everything lines up.
    latency_ms: float = 0.0


@dataclass
class RoomCorrection:
    """Settings for microphone room correction. The measured responses live
    in their own file (see ``paths.measurement_path``)."""

    enabled: bool = False
    target: str = "flat"  # "flat" or "house"
    max_boost_db: float = 3.0
    max_freq_hz: float = 16000.0
    max_bands: int = 8
    mic_calibration: str | None = None
    sweep_level_db: float = -12.0
    # For speakers that have an Auto EQ speaker correction, room correction
    # only works below this frequency. Above it the speaker's own response is
    # the better guide, and a microphone at the seat mostly hears reflections.
    handover_hz: float = 500.0


@dataclass
class Virtual3D:
    """Atmos-style 3D sound on the speakers you have: four virtual height
    speakers above the front and rear pairs, a wider sound stage, and the
    front stage lifted toward the screen. Amounts go from 0 to 1."""

    enabled: bool = False
    height: float = 0.5
    # How high the virtual height speakers sit, in degrees above ear level.
    elevation_deg: float = 45.0
    # Side speakers also feed the virtual height speakers, as in film mixes
    # where overhead sound pans through the sides.
    side_to_height: float = 0.5
    width: float = 0.35
    lift: float = 0.25


@dataclass
class NightMode:
    """Evens out loud and quiet moments and calms the bass, so films stay
    clear at low volume without waking anyone."""

    enabled: bool = False
    strength: float = 0.5  # 0 (gentle) to 1 (strongest)
    bass_cut_db: float = 6.0


@dataclass
class DialogueBoost:
    """Raises and brightens voices, and lowers the rest while someone speaks."""

    enabled: bool = False
    amount: float = 0.5


@dataclass
class VolumeLeveling:
    """Keeps every source at about the same loudness."""

    enabled: bool = False
    target_lufs: float = -22.0
    max_boost_db: float = 9.0


@dataclass
class FootstepBoost:
    """Lifts quiet detail such as footsteps in games."""

    enabled: bool = False
    amount: float = 0.5


@dataclass
class ExternalInput:
    """Play an input of the sound card (such as the X4's optical in, fed by a
    TV) through Surround Tuner, so consoles and TV apps get the same upmix,
    bass redirection and EQ as the PC."""

    enabled: bool = False
    # PipeWire node name of the capture device (an Audio/Source).
    device: str | None = None
    # Buffer size the input asks PipeWire for. Lower means less lip-sync
    # delay but more risk of crackles on a busy PC.
    latency_ms: float = 10.0
    # Upmix the stereo input to all 7.1 speakers.
    upmix: bool = True


@dataclass
class MicCleanup:
    """Clean up the microphone for voice chat. Apps record from a virtual
    microphone; the real one is left alone, so room correction can still
    measure with it."""

    enabled: bool = False
    # PipeWire node name of the real microphone (an Audio/Source).
    device: str | None = None
    # Make the cleaned microphone the system default while it is on.
    use_for_all_apps: bool = True
    noise: bool = True
    noise_strength: float = 0.75  # 0 to 1
    # Remove what the speakers play (game, film, other people's voices).
    echo: bool = True
    # Mute between sentences: below this speech probability the mic closes.
    gate: bool = False
    gate_threshold: float = 0.5
    auto_level: bool = True
    gain_db: float = 0.0
    low_cut: bool = True


LATENCY_MIN_MS = 1.0
LATENCY_MAX_MS = 100.0


def default_speakers() -> dict[str, Speaker]:
    distances = {"FL": 2.5, "FR": 2.5, "FC": 2.4, "LFE": 2.5, "RL": 2.0, "RR": 2.0, "SL": 1.5, "SR": 1.5}
    return {
        ch: Speaker(channel=ch, distance_m=distances[ch], large=False)
        for ch in CHANNELS
    }


@dataclass
class Profile:
    name: str = "Default"
    enabled: bool = True
    mode: str = MODE_SPEAKERS
    output_device: str | None = None
    preamp_db: float = -3.0
    speakers: dict[str, Speaker] = field(default_factory=default_speakers)
    master_eq: list[EqBand] = field(default_factory=list)
    bass: BassManagement = field(default_factory=BassManagement)
    upmix: Upmix = field(default_factory=Upmix)
    headphones: Headphones = field(default_factory=Headphones)
    centre: CentreOutput = field(default_factory=CentreOutput)
    room: RoomCorrection = field(default_factory=RoomCorrection)
    virtual3d: Virtual3D = field(default_factory=Virtual3D)
    external_input: ExternalInput = field(default_factory=ExternalInput)
    night: NightMode = field(default_factory=NightMode)
    dialogue: DialogueBoost = field(default_factory=DialogueBoost)
    leveling: VolumeLeveling = field(default_factory=VolumeLeveling)
    footsteps: FootstepBoost = field(default_factory=FootstepBoost)
    mic: MicCleanup = field(default_factory=MicCleanup)

    # ---- derived values -------------------------------------------------

    def speaker(self, channel: str) -> Speaker:
        return self.speakers[channel]

    def channel_delays_s(self) -> dict[str, float]:
        """Delay per channel so sound from every speaker arrives together.

        The farthest speaker gets no delay; nearer ones wait for it. When the
        centre plays on a TV, every other channel is also delayed by the TV's
        extra latency.
        """
        active = [s for s in self.speakers.values() if s.enabled]
        far = max((s.distance_m for s in active), default=0.0)
        tv = self.centre.device is not None and self.mode == MODE_SPEAKERS
        delays = {}
        for ch, spk in self.speakers.items():
            d = max(0.0, far - spk.distance_m) / SPEED_OF_SOUND
            if tv and ch != "FC":
                d += max(0.0, self.centre.latency_ms) / 1000.0
            delays[ch] = d
        return delays

    # ---- (de)serialisation ---------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Profile":
        data = dict(data)
        speakers = default_speakers()
        for ch, sd in (data.pop("speakers", None) or {}).items():
            if ch in speakers:
                spk = Speaker.from_dict(sd)
                spk.channel = ch
                speakers[ch] = spk
        master_eq = [EqBand.from_dict(b) for b in data.pop("master_eq", None) or []]
        nested = {
            "bass": BassManagement,
            "upmix": Upmix,
            "headphones": Headphones,
            "centre": CentreOutput,
            "room": RoomCorrection,
            "virtual3d": Virtual3D,
            "external_input": ExternalInput,
            "night": NightMode,
            "dialogue": DialogueBoost,
            "leveling": VolumeLeveling,
            "footsteps": FootstepBoost,
            "mic": MicCleanup,
        }
        parts = {k: _from_dict(c, data.pop(k, None)) for k, c in nested.items()}
        parts["headphones"].eq = [EqBand.from_dict(b) if isinstance(b, dict) else b
                                  for b in parts["headphones"].eq or []]
        profile = _from_dict(cls, data)
        profile.speakers = speakers
        profile.master_eq = master_eq
        for k, v in parts.items():
            setattr(profile, k, v)
        if profile.mode not in (MODE_SPEAKERS, MODE_HEADPHONES):
            profile.mode = MODE_SPEAKERS
        ext = profile.external_input
        try:
            ext.latency_ms = min(LATENCY_MAX_MS, max(LATENCY_MIN_MS, float(ext.latency_ms)))
        except (TypeError, ValueError):
            ext.latency_ms = ExternalInput.latency_ms
        return profile

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=2))
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> "Profile":
        try:
            return cls.from_dict(json.loads(path.read_text()))
        except (OSError, ValueError, TypeError):
            return cls()
