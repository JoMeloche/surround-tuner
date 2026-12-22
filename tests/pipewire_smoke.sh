#!/usr/bin/env bash
# Start a throwaway PipeWire, then check that every kind of generated engine
# config loads and creates the Surround Tuner sink.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD"
export XDG_RUNTIME_DIR="$(mktemp -d)"
work="$(mktemp -d)"
pipewire >/dev/null 2>&1 &
pw=$!
trap 'kill $pw 2>/dev/null || true; pkill -f "pipewire -c $work" || true' EXIT
sleep 1
for kind in speakers speakers-tv speakers-input headphones speakers-3d headphones-3d modes headphones-modes; do
  python3 - "$kind" "$work" <<'PY'
import sys
from pathlib import Path
from surround_tuner.dsp import hrir, virtual3d
from surround_tuner.engine import dynamics
from surround_tuner.engine.graph import build_graph
from surround_tuner.engine.pwconfig import engine_config
from surround_tuner.model import EqBand, Profile
kind, work = sys.argv[1], Path(sys.argv[2])
p = Profile(output_device="fake_x4")
p.master_eq = [EqBand(freq=100, gain_db=3), EqBand(kind="highshelf", freq=8000, gain_db=-2)]
p.speakers["RL"].invert = True
if kind == "speakers-tv":
    p.centre.device = "fake_tv"
if kind == "speakers-input":
    p.external_input.enabled = True
    p.external_input.device = "fake_optical_in"
if kind.startswith("headphones"):
    p.mode = "headphones"
    hrir.write_wav_float(work / "hrir.wav", hrir.generate(), 48000)
v3 = ""
if kind.endswith("-3d"):
    p.virtual3d.enabled = True
    v3 = str(virtual3d.ensure_kernels(work, 45))
dsp = ""
if kind.endswith("modes"):
    p.night.enabled = p.dialogue.enabled = p.leveling.enabled = p.footsteps.enabled = True
    dsp = str(work / dynamics.LIBRARY)
    assert dynamics.compile_plugin(Path(dsp)), "could not compile the plugin"
(work / f"{kind}.conf").write_text(engine_config(p, build_graph(p, str(work / "hrir.wav"), v3, dsp)))
PY
  pipewire -c "$work/$kind.conf" >"$work/$kind.log" 2>&1 &
  eng=$!
  sleep 1.5
  if ! pw-cli ls Node | grep -q 'node.name = "surround_tuner"'; then
    echo "FAIL: $kind config did not create the sink"; cat "$work/$kind.log"; exit 1
  fi
  if [ "$kind" = speakers-input ] && ! pw-cli ls Node | grep -q 'node.name = "surround_tuner.input"'; then
    echo "FAIL: $kind config did not create the input loopback"; cat "$work/$kind.log"; exit 1
  fi
  if [ "$kind" = modes ]; then
    # Night mode must be switchable while the engine runs.
    id=$(pw-cli ls Node | awk '/^[[:space:]]*id /{gsub(",","",$2); id=$2} /node.name = "surround_tuner"$/{print id}')
    pw-cli set-param "$id" Props '{ params = [ "modes:Night strength" 0.25 ] }' >/dev/null
    sleep 0.3
    if ! pw-cli enum-params "$id" Props | grep -A1 '"modes:Night strength"' | grep -q 'Float 0.25'; then
      echo "FAIL: live change of a sound mode was ignored"; pw-cli enum-params "$id" Props; exit 1
    fi
  fi
  echo "ok: $kind"
  if grep -qiE "error|failed" "$work/$kind.log"; then echo "FAIL: $kind logged errors"; cat "$work/$kind.log"; exit 1; fi
  kill $eng; wait $eng 2>/dev/null || true
done

# The microphone is a separate engine with its own config. Without a plugin
# (SURROUND_TUNER_PLUGIN_DIR) only the variant that doesn't need it is checked.
mics="webrtc-only"
if [ -n "${SURROUND_TUNER_PLUGIN_DIR:-}" ]; then mics="$mics full no-echo"; fi
for kind in $mics; do
  python3 - "$kind" "$work" <<'PY'
import os
import sys
from pathlib import Path
from surround_tuner.engine.micconfig import mic_config
from surround_tuner.model import Profile
kind, work = sys.argv[1], Path(sys.argv[2])
p = Profile(output_device="fake_x4")
p.mic.enabled = True
p.mic.device = "fake_mic"
p.mic.echo = kind != "no-echo"
plugin = None if kind == "webrtc-only" else os.environ["SURROUND_TUNER_PLUGIN_DIR"] + "/mic_cleanup.so"
(work / f"mic-{kind}.conf").write_text(mic_config(p, plugin))
PY
  pipewire -c "$work/mic-$kind.conf" >"$work/mic-$kind.log" 2>&1 &
  eng=$!
  sleep 1.5
  if ! pw-cli ls Node | grep -q 'node.name = "surround_tuner.mic"'; then
    echo "FAIL: mic $kind config did not create the microphone"; cat "$work/mic-$kind.log"; exit 1
  fi
  # Realtime priority is optional, and CI has no session bus to ask for it.
  if grep -v "mod\.rt" "$work/mic-$kind.log" | grep -qiE "error|failed"; then
    echo "FAIL: mic $kind logged errors"; cat "$work/mic-$kind.log"; exit 1
  fi
  echo "ok: mic $kind"
  kill $eng; wait $eng 2>/dev/null || true
done
