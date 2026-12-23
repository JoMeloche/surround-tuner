"""File locations, valid both from a normal install and inside the Flatpak.

The engine runs on the host (as a systemd user service), so every file it
reads must live at a path the host can see. Inside the Flatpak we therefore
use the real ``~/.config`` (exposed through ``--filesystem=xdg-config/...``)
instead of the sandbox's private ``XDG_CONFIG_HOME``.
"""

from __future__ import annotations

import os
from pathlib import Path

APP_ID = "io.github.jomeloche.SurroundTuner"


def in_flatpak() -> bool:
    return os.path.exists("/.flatpak-info")


def host_config_dir() -> Path:
    if in_flatpak():
        return Path.home() / ".config"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return Path(xdg) if xdg else Path.home() / ".config"


def app_dir() -> Path:
    return host_config_dir() / "surround-tuner"


def profile_path() -> Path:
    return app_dir() / "profile.json"


def profiles_path() -> Path:
    return app_dir() / "profiles.json"


def remote_path() -> Path:
    return app_dir() / "remote.json"


def app_settings_path() -> Path:
    """Settings of the app itself, not of the sound."""
    return app_dir() / "app.json"


def engine_conf_path() -> Path:
    return app_dir() / "engine.conf"


def hrir_dir() -> Path:
    return app_dir() / "hrir"


def virtual3d_dir() -> Path:
    return app_dir() / "virtual3d"


def plugins_dir() -> Path:
    return app_dir() / "plugins"


def systemd_unit_path() -> Path:
    return host_config_dir() / "systemd" / "user" / "surround-tuner-engine.service"


def agent_unit_path() -> Path:
    return host_config_dir() / "systemd" / "user" / "surround-tuner-agent.service"


def upmix_dropin_paths() -> list[Path]:
    base = host_config_dir() / "pipewire"
    name = "90-surround-tuner-upmix.conf"
    # client-rt.conf is what native clients read on PipeWire < 1.2; newer
    # versions read client.conf. pipewire-pulse covers PulseAudio apps.
    return [base / d / name for d in ("client.conf.d", "client-rt.conf.d", "pipewire-pulse.conf.d")]


def measurement_dir() -> Path:
    return app_dir() / "measurements"


def measurement_path() -> Path:
    return measurement_dir() / "latest.json"


def mic_conf_path() -> Path:
    return app_dir() / "mic.conf"


def mic_unit_path() -> Path:
    return host_config_dir() / "systemd" / "user" / "surround-tuner-mic.service"


def mic_test_dir() -> Path:
    return app_dir() / "mic-test"


def host_plugin_dir() -> Path:
    """Where audio plugins are copied so the engine on the host can load
    them; it can't see inside the Flatpak."""
    return app_dir() / "plugins"


def bundled_plugin_dir() -> Path | None:
    """Where this install keeps its own plugins (set by the launcher)."""
    value = os.environ.get("SURROUND_TUNER_PLUGIN_DIR")
    return Path(value) if value else None
