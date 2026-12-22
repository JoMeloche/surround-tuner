import subprocess
import sys

from surround_tuner import agent
from surround_tuner.ownership import FileLock


def test_lock_is_exclusive_and_freed_when_a_process_dies(tmp_path):
    lock = FileLock(tmp_path / "x.lock")
    assert lock.is_free()
    code = ("import sys, time; from pathlib import Path; from surround_tuner.ownership import FileLock; "
            "l = FileLock(Path(sys.argv[1])); "
            "print(l.acquire(), flush=True); time.sleep(30)")
    proc = subprocess.Popen([sys.executable, "-c", code, str(lock.path)], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "True"
        assert not lock.is_free()
        assert not lock.acquire(timeout=0.05)
    finally:
        proc.kill()
        proc.wait()
    assert lock.acquire(timeout=2)
    lock.release()


def test_unit(monkeypatch):
    assert "-m surround_tuner --agent" in agent.unit_text()
    monkeypatch.setattr(agent.paths, "in_flatpak", lambda: True)
    text = agent.unit_text()
    assert "ExecStart=flatpak run --die-with-parent io.github.jomeloche.SurroundTuner --agent" in text
    assert "PYTHONPATH" not in text
