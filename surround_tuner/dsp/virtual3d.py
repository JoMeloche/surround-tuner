"""Filter kernels for Virtual 3D, the Atmos-style speaker virtualiser.

Real Dolby Atmos decoding is proprietary, and a 7.1 system has no height
speakers anyway. What Atmos "virtualisers" on soundbars do instead is play
sound from the existing speakers through filters that carry the ear's cues
for *elevation*, so part of the sound seems to come from above. This module
builds those filters from open, published models:

* **Height**: the spectral change the outer ear (pinna) makes when a source
  rises from ear level to the chosen elevation, from the pinna-echo model of
  Brown & Duda (1998), plus Blauert's "above" directional band around 8 kHz.
  The kernel is a short decaying noise burst equalised to that response, so
  the virtual height channels are decorrelated from the direct sound and from
  each other, and arrive a few milliseconds late, like a ceiling reflection.
* **Width**: first-order crosstalk cancellation applied to the side
  (L − R) signal only, so a pair of speakers sounds wider than it is while
  centred sound such as voices is left untouched.
* **Lift**: a gentle elevation filter for the front stage, which raises
  voices and on-screen effects toward the middle of the screen.

The kernels are written to one multi-channel WAV file; PipeWire's convolver
reads one channel per node and resamples it when the sound card runs at
another rate.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from ..model import CHANNEL_AZIMUTH
from . import hrir

RATE = 48000
LENGTH = 1024  # 21 ms: room for the pre-delay plus a short diffuse burst
VERSION = 1  # bump when the kernels change, so cached files are rebuilt

# Channel order in the kernel file.
WIDEN_FRONT, WIDEN_REAR, HEIGHT_FL, HEIGHT_FR, HEIGHT_RL, HEIGHT_RR, LIFT_FC, LIFT_FRONT = range(8)
N_KERNELS = 8

# The virtual height speakers sit slightly wider than the speakers that play
# them, like the top-front and top-rear positions of a 7.1.4 layout.
HEIGHT_POSITIONS = {
    HEIGHT_FL: ("FL", 45.0),
    HEIGHT_FR: ("FR", -45.0),
    HEIGHT_RL: ("RL", 135.0),
    HEIGHT_RR: ("RR", -135.0),
}
LIFT_ELEVATION = 20.0
HEIGHT_PREDELAY_S = 0.004

# Brown & Duda pinna echoes: reflection coefficient, A, B (samples at
# 44.1 kHz) and D for each of the five echoes.
_PINNA = (
    (0.5, 1.0, 2.0, 1.0),
    (-1.0, 5.0, 4.0, 0.5),
    (0.5, 5.0, 7.0, 0.5),
    (-0.25, 5.0, 11.0, 0.5),
    (0.25, 5.0, 13.0, 0.5),
)

_N_FFT = 4096


def _freqs(rate: int, n_fft: int = _N_FFT) -> np.ndarray:
    return np.fft.rfftfreq(n_fft, 1.0 / rate)


def pinna_response(f: np.ndarray, azimuth: float, elevation: float) -> np.ndarray:
    """Complex response of the pinna-echo model at the given direction (degrees)."""
    # The model is defined for the front hemisphere; a source behind the
    # listener uses its mirror image in front, as far as the pinna goes.
    az = abs((azimuth + 180.0) % 360.0 - 180.0)
    if az > 90.0:
        az = 180.0 - az
    h = np.ones_like(f, dtype=complex)
    for rho, a, b, d in _PINNA:
        tau = a * math.cos(math.radians(az) / 2) * math.sin(math.radians(d * (90.0 - elevation))) + b
        h += rho * np.exp(-2j * math.pi * f * tau / 44100.0)
    return h


def _smooth_db(f: np.ndarray, mag_db: np.ndarray, fraction: float = 3.0) -> np.ndarray:
    """Fractional-octave smoothing, so the ratio of two notchy responses stays tame."""
    out = np.empty_like(mag_db)
    lf = np.log2(np.maximum(f, 1.0))
    half = 0.5 / fraction
    for i, x in enumerate(lf):
        m = (lf >= x - half) & (lf <= x + half)
        out[i] = mag_db[m].mean()
    return out


def _bell_db(f: np.ndarray, fc: float, octaves: float, gain_db: float) -> np.ndarray:
    x = np.log2(np.maximum(f, 1.0) / fc) / (octaves / 2)
    return gain_db * np.exp(-0.5 * x * x * 2.0)


def _highpass_db(f: np.ndarray, fc: float, order: int = 2) -> np.ndarray:
    r = np.maximum(f, 1e-3) / fc
    return 10 * np.log10(r ** (2 * order) / (1 + r ** (2 * order)))


def elevation_db(f: np.ndarray, speaker_az: float, target_az: float, elevation: float,
                 limit_db: float = 7.0) -> np.ndarray:
    """How a source at ``(target_az, elevation)`` sounds compared with the real
    speaker at ``(speaker_az, 0)``, in dB per frequency."""
    target = 20 * np.log10(np.abs(pinna_response(f, target_az, elevation)) + 1e-6)
    here = 20 * np.log10(np.abs(pinna_response(f, speaker_az, 0.0)) + 1e-6)
    ratio = _smooth_db(f, target - here)
    # Blauert's directional bands: energy near 8 kHz reads as "above".
    ratio += _bell_db(f, 8000.0, 1.2, 4.0 * min(1.0, elevation / 45.0))
    ratio = np.clip(ratio, -limit_db, limit_db)
    # Pinna cues only exist above ~2 kHz; fade the curve in from there.
    weight = np.clip(np.log2(np.maximum(f, 1.0) / 1000.0), 0.0, 1.0)
    return ratio * weight


def _min_phase(mag: np.ndarray, n_fft: int = _N_FFT) -> np.ndarray:
    """Minimum-phase impulse response with the given rfft magnitude (cepstrum method)."""
    log_mag = np.log(np.maximum(mag, 1e-6))
    cep = np.fft.irfft(log_mag, n_fft)
    fold = np.zeros(n_fft)
    fold[0] = cep[0]
    fold[1:n_fft // 2] = 2 * cep[1:n_fft // 2]
    fold[n_fft // 2] = cep[n_fft // 2]
    return np.fft.irfft(np.exp(np.fft.rfft(fold)), n_fft)


def _fade_out(h: np.ndarray, length: int, fade: int = 128) -> np.ndarray:
    h = h[:length].copy()
    h[-fade:] *= 0.5 * (1 + np.cos(np.linspace(0, math.pi, fade)))
    return h


def height_kernel(speaker_az: float, target_az: float, elevation: float, seed: int,
                  rate: int = RATE, length: int = LENGTH) -> np.ndarray:
    """A decorrelated, delayed elevation filter for one virtual height speaker."""
    f = _freqs(rate)
    target_db = elevation_db(f, speaker_az, target_az, elevation)
    # Height content has no business in the bass: it would only muddy the
    # direct sound, and the subwoofer handles it anyway.
    target_db += _highpass_db(f, 250.0)
    target = 10 ** (target_db / 20)

    # Decorrelator: a decaying noise burst (a few ms, like a diffuse ceiling
    # bounce) whose spectrum is then flattened to exactly the target curve.
    rng = np.random.default_rng(seed)
    pre = int(round(HEIGHT_PREDELAY_S * rate))
    t = np.arange(_N_FFT) / rate
    burst = rng.standard_normal(_N_FFT) * np.exp(-t / 0.0025)
    burst[length - pre:] = 0.0
    spec = np.fft.rfft(burst)
    spec = target * spec / np.maximum(np.abs(spec), 1e-9)
    h = np.fft.irfft(spec, _N_FFT)[: length - pre]
    h = np.concatenate([np.zeros(pre), h])
    h = _fade_out(h, length)
    # Unity gain at the top of the passband, so "Height 100%" means the
    # virtual speaker plays as loud as the side signal it is fed.
    return h / _passband_gain(h, rate)


def _passband_gain(h: np.ndarray, rate: int) -> float:
    f = _freqs(rate)
    mag = np.abs(np.fft.rfft(h, _N_FFT))
    band = (f > 500) & (f < 2000)
    return float(np.sqrt(np.mean(mag[band] ** 2)))


def lift_kernel(speaker_az: float, elevation: float = LIFT_ELEVATION,
                rate: int = RATE, length: int = LENGTH) -> np.ndarray:
    """Minimum-phase elevation filter, mixed with the direct sound, so it has
    to be phase-coherent with it: no noise, no delay."""
    f = _freqs(rate)
    db = elevation_db(f, speaker_az, speaker_az, elevation, limit_db=4.5)
    return _fade_out(_min_phase(10 ** (db / 20)), length)


def widen_kernel(speaker_az: float, rate: int = RATE, length: int = LENGTH) -> np.ndarray:
    """First-order crosstalk cancellation for a symmetric speaker pair.

    Sound from the left speaker also reaches the right ear, slightly later
    and with the head's shadow taking the treble off. Feeding each speaker a
    copy of the *other* side's signal shaped like that path, with the
    polarity flipped, cancels some of it, and the stereo image spreads past
    the speakers. The kernel is applied to the side signal ``(L - R) / 2``,
    so it takes the form ``+C`` on the left and ``-C`` on the right.
    """
    az = abs(speaker_az)
    if az > 90.0:
        az = 180.0 - az  # a rear pair behaves like a front pair facing back
    theta = math.radians(az)
    itd = hrir.HEAD_RADIUS / hrir.SPEED * (theta + math.sin(theta))
    pre = 8
    # Contralateral path relative to the ipsilateral one.
    contra = hrir._incidence(az, "R")
    ipsi = hrir._incidence(az, "L")
    imp = hrir._frac_impulse(pre + itd * rate, length)
    bc, ac = hrir._shadow_filter(contra, rate)
    bi, ai = hrir._shadow_filter(ipsi, rate)
    # contra / ipsi: filter by the contra shadow and the inverse of the ipsi one.
    h = hrir._lfilter1(bc, ac, imp)
    h = hrir._lfilter1(ai / bi[0], bi / bi[0], h)
    # Keep the bass out: cancellation needs precise timing that low
    # frequencies don't have at a listening distance, and it eats bass.
    f = _freqs(rate)
    hp = _min_phase(10 ** (_highpass_db(f, 300.0) / 20))
    h = np.convolve(h, hp[:length])[:length]
    # Undo the shared pre-delay so the cancellation lines up with the direct
    # sound (the convolver has no latency, and neither does the direct path).
    h = np.concatenate([h[pre:], np.zeros(pre)])
    return _fade_out(h, length)


def generate(elevation: float = 45.0, rate: int = RATE, length: int = LENGTH) -> np.ndarray:
    """All Virtual 3D kernels, shape ``(N_KERNELS, length)``."""
    elevation = float(min(75.0, max(10.0, elevation)))
    out = np.zeros((N_KERNELS, length))
    out[WIDEN_FRONT] = widen_kernel(CHANNEL_AZIMUTH["FL"], rate, length)
    out[WIDEN_REAR] = widen_kernel(CHANNEL_AZIMUTH["RL"], rate, length)
    for idx, (spk, target_az) in HEIGHT_POSITIONS.items():
        out[idx] = height_kernel(CHANNEL_AZIMUTH[spk], target_az, elevation, seed=7000 + idx,
                                 rate=rate, length=length)
    out[LIFT_FC] = lift_kernel(CHANNEL_AZIMUTH["FC"], rate=rate, length=length)
    out[LIFT_FRONT] = lift_kernel(CHANNEL_AZIMUTH["FL"], rate=rate, length=length)
    return out


def kernel_path(directory: Path, elevation: float) -> Path:
    return directory / f"virtual3d-v{VERSION}-e{int(round(elevation)):02d}.wav"


def ensure_kernels(directory: Path, elevation: float) -> Path:
    """Write the kernel file for this elevation if it isn't there yet."""
    target = kernel_path(directory, elevation)
    if not target.exists():
        tmp = target.with_suffix(".tmp")
        hrir.write_wav_float(tmp, generate(elevation), RATE)
        tmp.replace(target)
    return target
