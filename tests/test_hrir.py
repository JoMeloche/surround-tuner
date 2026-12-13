import numpy as np

from surround_tuner.dsp import hrir


def test_shape_and_ild():
    d = hrir.generate(room=0.0, length=1024)
    assert d.shape == (14, 1024)
    # Front-left is louder at the left ear than the right ear.
    assert np.sum(d[0] ** 2) > 2 * np.sum(d[1] ** 2)
    # ...and reaches the left ear first.
    assert np.argmax(np.abs(d[0])) < np.argmax(np.abs(d[1]))


def test_wav_header(tmp_path):
    path = tmp_path / "h.wav"
    hrir.write_wav_float(path, np.zeros((14, 10)), 48000)
    raw = path.read_bytes()
    assert raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"
    assert int.from_bytes(raw[22:24], "little") == 14
