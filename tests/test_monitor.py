import json

from surround_tuner.engine import devices
from surround_tuner.engine.monitor import snapshot, split_chunks
from surround_tuner.engine.service import format_upmix_params
from surround_tuner.model import Profile


def _node(id_, props, state="running", volumes=None, mute=False):
    params = {"Props": [{"channelVolumes": volumes, "mute": mute}]} if volumes else {}
    return {"id": id_, "type": "PipeWire:Interface:Node",
            "info": {"state": state, "props": props, "params": params}}


def _stream(id_, name, state="running", **props):
    return _node(id_, {"media.class": "Stream/Output/Audio", "node.name": name, "application.name": name,
                       **{k.replace("__", "."): v for k, v in props.items()}}, state)


def test_playing_apps():
    dump = [
        _stream(1, "Jellyfin Media Player", application__process__binary="jellyfinmediaplayer"),
        _stream(2, "Firefox", state="idle", application__process__binary="firefox"),
        _stream(3, "Elden Ring", application__process__binary="wine64-preloader"),
        _stream(4, "Ding", media__role="Notification"),
        _stream(5, "surround_tuner.output"),
        _stream(6, "other-filter.output", node__link_group="x"),
    ]
    dump[5]["info"]["props"]["node.link-group"] = "x"
    apps = devices.playing_apps(dump)
    assert [(a.app, a.label) for a in apps] == [
        ("elden ring", "Elden Ring"), ("jellyfinmediaplayer", "Jellyfin Media Player")]
    assert "jellyfin media player" in apps[1].names


def test_volume_prefers_our_output():
    x4 = _node(7, {"media.class": "Audio/Sink", "node.name": "x4"}, volumes=[1.0, 1.0])
    ours = _node(8, {"media.class": "Audio/Sink", "node.name": "surround_tuner"}, volumes=[0.125] * 8, mute=True)
    meta = {"id": 9, "type": "PipeWire:Interface:Metadata",
            "metadata": [{"key": "default.audio.sink", "value": {"name": "x4"}}]}
    assert snapshot([x4, ours, meta]).volume == devices.Volume(8, 0.5, True)
    assert snapshot([x4, meta]).volume == devices.Volume(7, 1.0, False)
    assert snapshot([x4]).volume is None


def test_monitor_updates():
    first = json.dumps([_stream(1, "a"), _stream(2, "b")], indent=2)
    gone = json.dumps([{"id": 1, "info": None}], indent=2)
    text = first + "\n" + gone + "\n[ ]\n"
    state = devices.DumpState()
    sizes = []
    for chunk in split_chunks(text.splitlines(keepends=True)):
        state.update(chunk)
        sizes.append(len(state.dump()))
    assert sizes == [2, 1, 1]


def test_upmix_params():
    p = Profile()
    assert '"channelmix.upmix" true "channelmix.upmix-method" "psd"' in format_upmix_params(p)
    p.upmix.enabled = False
    assert '"channelmix.upmix" false "channelmix.upmix-method" "none"' in format_upmix_params(p)
