# Surround Tuner

A modern Linux audio app that brings Sound Blaster–style features to any 7.1 speaker setup, built first for the **Creative Sound Blaster X4**, whose own control software doesn't run on Linux. It runs on top of **PipeWire**, so it works with every app without any per-app setup.

> Status: early but working. All the main Sound Blaster-style features are in.

![Overview](docs/screenshots/overview.png)

| Speakers | Equalizer |
|---|---|
| ![Speakers](docs/screenshots/speakers.png) | ![Equalizer](docs/screenshots/eq.png) |

| 3D Sound | Sound modes |
|---|---|
| ![3D Sound](docs/screenshots/virtual3d.png) | ![Sound modes](docs/screenshots/modes.png) |

| Levels | Profiles |
|---|---|
| ![Levels](docs/screenshots/levels.png) | ![Profiles](docs/screenshots/profiles.png) |

| Microphone |
|---|
| ![Microphone](docs/screenshots/microphone.png) |

## Features

| Feature | Status |
|---|---|
| **Stereo → 7.1 upmix**: stereo music, games and videos play on all 8 speakers (voices to the centre, ambience to the sides and rears). Real 5.1/7.1 content is left untouched. | ✅ |
| **Bass redirection** to the subwoofer, with a Linkwitz-Riley crossover (40–250 Hz) that sums flat | ✅ |
| **Per-speaker setup**: level, distance (automatic delay alignment), polarity, on/off, small/large | ✅ |
| **Parametric EQ** for all speakers and per speaker, with a draggable curve | ✅ |
| **TV/monitor as the centre speaker** over HDMI/DisplayPort, with delay compensation | ✅ |
| **TV input**: play your TV, PS5, Switch or TV apps through the speakers via the X4's optical in, with upmix, bass redirection and EQ ([setup](docs/tv-input.md)) | ✅ |
| **Headphone virtual 7.1** (built-in HRIR, or any HeSuVi `hrir.wav`) | ✅ |
| **Live level meters**: see which of the 8 speakers are playing and how loud, before and after processing, with warnings when the sound is too loud or the upmix isn't reaching an app | ✅ |
| Test noise per speaker | ✅ |
| **Room correction** with a microphone: measures each speaker's level, distance and in-room response, then corrects them. Supports mic calibration files and averaging several seats | ✅ |
| **Auto EQ**: load a speaker's measured response (FRD/CSV/REW) and fit an EQ to a flat, house or Harman target, or pick any of 8,800+ headphones from the AutoEq database. Works together with room correction: room correction re-fits on top of it, so nothing is corrected twice | ✅ |
| **Virtual 3D** (Atmos-style): four virtual height speakers above your front and rear pairs, a wider sound stage, and voices lifted toward the screen. Real Dolby Atmos decoding is proprietary, so this is open height virtualisation | ✅ |
| **Night mode**: quieter explosions, clearer quiet moments, calmer bass | ✅ |
| **Dialogue boost**: voices come forward, the rest steps back while someone speaks | ✅ |
| **Volume leveling**: TV, games and music at a similar loudness | ✅ |
| **Footstep boost** for games, like Creative's Scout Mode | ✅ |
| **Profiles**: save a sound for Movies, PS5 or Music, and switch by hand or automatically when an app or the TV input starts playing ([how it works](docs/profiles-and-remote.md)) | ✅ |
| **Phone remote**: volume, mute, profile and quick settings from your phone's browser. Off by default, and only for phones you pair ([setup](docs/profiles-and-remote.md#phone-remote)) | ✅ |
| **Microphone cleanup** for voice chat: removes background noise and the sound of your own speakers, evens out your loudness, and can mute while you're not talking | ✅ |
| Android TV | 🔭 later |

## Install on Bazzite (or any Linux with Flatpak)

One line, in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/jomeloche/surround-tuner/main/install.sh | bash
```

It installs the newest release for your user, plus the GNOME 51 runtime from Flathub the first time. If a release has no ready-made build for your PC, it builds the app from source instead. Then open **Surround Tuner** from your app menu, or run `flatpak run io.github.jomeloche.SurroundTuner`.

### Updates

The app looks for a new version when it opens. When there is one, a card appears at the bottom of the sidebar: click it, read what's new and press **Update**. Your sound keeps playing while it installs, and **Restart now** opens the new version. You can also check yourself from the menu → *Check for updates*, where automatic checks can be turned off.

Versions before 0.3.1 can't do this yet: run the install line above once more to get it.

To try the latest code before it is released, build it from source:

```bash
curl -fsSL https://raw.githubusercontent.com/jomeloche/surround-tuner/main/install.sh | bash -s -- --source
```

<details>
<summary>Manual steps</summary>

```bash
git clone https://github.com/jomeloche/surround-tuner.git && cd surround-tuner
flatpak install --user -y flathub org.flatpak.Builder org.gnome.Platform//51 org.gnome.Sdk//51
flatpak run org.flatpak.Builder --user --install --force-clean \
    build-dir flatpak/io.github.jomeloche.SurroundTuner.yml
```

</details>

## First-time setup

1. **Overview**: pick your **Sound card** (the Sound Blaster X4 is picked automatically when it's found) and press **Make default**, so every app plays through Surround Tuner.
2. Make sure the X4 itself is set to a **7.1 profile** in your system's sound settings (or `pavucontrol`, *Configuration* tab, "Analog Surround 7.1 Output").
3. **Speakers**: click each speaker, set its distance from your seat, then use **Test noise** to match the levels. Turn off speakers you don't have.
4. **Bass**: keep redirection on and set the crossover (80 Hz suits most small speakers).
5. **TV centre** (optional): choose the TV's HDMI output and raise the delay until voices line up.
6. **Room correction** (optional, needs a microphone): put the mic at your seat at ear height, pick it on the Room correction page and press **Start measuring**. Every speaker plays a short sweep (about 5 seconds each). Levels, distances and EQ are then set automatically. Measure 2 or 3 more spots around your seat with **Another position** to average them. Use the **Room correction** switch to compare before and after.
   If you also have your speakers' own response file, load it on the **Auto EQ** page: Auto EQ then corrects the speakers above 500 Hz and room correction re-fits for the room below that, automatically.
7. **3D Sound** (optional): turn on Virtual 3D and pick a preset (Movies, Music or Games), then adjust Height and Width by ear.
8. **Sound modes** (optional): switch on night mode, dialogue boost, volume leveling or footstep boost from the Overview page, and adjust them on the Sound modes page.
9. **TV input** (optional): play the TV's sound through your speakers. See [TV input setup](docs/tv-input.md).
10. **Profiles** (optional): press **New profile** for each thing you do, and choose the app or TV input that starts it. See [Profiles and phone remote](docs/profiles-and-remote.md).
11. **Microphone** (optional): turn on **Microphone cleanup** and pick your microphone. Every app then records from **Surround Tuner Microphone**. Use **Record a test** to hear it with and without cleanup.

Changes apply instantly and are saved in the profile you're using. The processing keeps running when you close the window, and starts again when you log in. Turn it off with the switch on the Overview page or from the tray icon.

Closing the window leaves an icon in the system tray (on GNOME this needs the AppIndicator extension). Its menu turns processing, Virtual 3D and night mode on or off, and **Show in tray at login** starts the app there when you log in. **Quit** removes the icon; the sound processing keeps running.

## How it works

- The app writes a PipeWire config to `~/.config/surround-tuner/engine.conf` and runs it as its own small PipeWire process, the systemd user service `surround-tuner-engine.service`. It creates a virtual 7.1 device called **Surround Tuner**; apps play into it, and the processed sound goes to your sound card. Your main PipeWire server is never restarted.
- The DSP is PipeWire's built-in **filter-chain**: per channel a copy → crossover → EQ → delay → gain → polarity chain, plus a bass mixer for the subwoofer. Moving a slider updates the running graph live (`pw-cli set-param`), with no dropouts.
- **Upmixing** uses PipeWire's own channel mixer, enabled for every stereo stream with a drop-in in `~/.config/pipewire/{client,client-rt,pipewire-pulse}.conf.d/90-surround-tuner-upmix.conf`. Streams that are already playing are changed live.
- **Virtual 3D** is a stage at the start of the graph. Each pair's side signal (L − R) is played again through an *elevation filter* (from the Brown & Duda pinna model plus Blauert's 8 kHz "above" band), decorrelated and delayed 4 ms like a ceiling reflection, which creates four virtual height speakers. Width is first-order crosstalk cancellation on the side signal only, so voices in the middle stay put. Lift is a gentle elevation filter on the front three. The filters are generated once into `~/.config/surround-tuner/virtual3d/`, and every amount is a live mixer gain.
- **Sound modes** (night mode, dialogue boost, volume leveling, footstep boost) run in a small LADSPA plugin of our own, `plugin/surround_tuner_dsp.c`, at the start of the graph. It sees all eight channels at once, so the sound image never shifts, and it ends in a limiter so boosts can't clip. With every mode off, sound passes through unchanged. It adds under 3 ms. The app copies the plugin to `~/.config/surround-tuner/plugins/`; if your PipeWire can't load it, the engine runs without it.
- **TV input** adds a PipeWire loopback that records the chosen input (such as the X4's optical in) and plays it into the Surround Tuner device, upmixed to 7.1, so it goes through the same processing as the PC's own sound.
- **Microphone cleanup** runs as a second, separate service (`surround-tuner-mic.service`), so changing speaker settings never interrupts a call. The microphone first goes through WebRTC's echo canceller (part of PipeWire), which listens to what your sound card plays and removes it. Then a small plugin built around [RNNoise](https://github.com/xiph/rnnoise), a neural network trained on speech, removes noise and evens out loudness. It adds about 30 ms, plus PipeWire's buffers. The real microphone is only on while an app records, and room correction always uses it directly, without cleanup.
- **TV as centre** adds a PipeWire combine-stream sink that sends 7 channels to the sound card and the centre to the TV.
- **Level meters** listen to the Surround Tuner device and to its output with `pw-record`, only while a page with meters is on screen. They don't touch the audio path or keep the sound card awake.
- **Auto-switch and the phone remote** run inside the app while its window is open. When it is closed, a small background process does it, the systemd user service `surround-tuner-agent.service`. It is only installed and running while one of the two is turned on.
- The settings in use are saved in `~/.config/surround-tuner/profile.json`, your profiles in `profiles.json` and paired phones in `remote.json` next to it.

### Uninstall

```bash
systemctl --user disable --now surround-tuner-{engine,agent,mic}.service
rm -f ~/.config/systemd/user/surround-tuner-{engine,agent,mic}.service \
      ~/.config/pipewire/*.conf.d/90-surround-tuner-upmix.conf
rm -rf ~/.config/surround-tuner
flatpak uninstall --user io.github.jomeloche.SurroundTuner
systemctl --user restart pipewire-pulse
```

## Troubleshooting

- **No sound after turning it on**: check that the system output is "Surround Tuner" and that the X4 is on a 7.1 profile. `systemctl --user status surround-tuner-engine` and `journalctl --user -u surround-tuner-engine` show engine errors.
- **Stereo only plays on the front speakers**: open the **Levels** page to see which speakers get sound, then switch **Upmix stereo to 7.1** off and on again while it plays. If that doesn't help, restart the app that's playing.
- **See the generated config**: menu → *Open config folder*.

## Development

The app is Python 3 with GTK 4 and libadwaita. On a regular distro you can run it from the source folder:

```bash
# Fedora: sudo dnf install gcc python3-gobject gtk4 libadwaita python3-numpy
# Debian/Ubuntu: sudo apt install gcc python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 python3-numpy
python3 -m surround_tuner
```

Microphone cleanup needs the plugin in `plugin/`, which the Flatpak builds for you. To build it from source, install [RNNoise 0.2](https://github.com/xiph/rnnoise/releases) as a static library, run `meson setup _build && meson compile -C _build`, and start the app with `SURROUND_TUNER_PLUGIN_DIR=$PWD/_build`. Without it the app uses WebRTC's simpler noise removal.

On Bazzite, build the Flatpak as above instead (the base system is read-only).

Tests cover the DSP maths and the generated PipeWire graphs:

```bash
pip install pytest numpy
python3 -m pytest
```

### Releasing

Change the version in `surround_tuner/__init__.py`, `meson.build`, `pyproject.toml` and the metainfo file, and rename the changelog's "Unreleased" section to `## X.Y.Z (date)`. When that lands on `main` and CI passes, CI publishes the GitHub release with the Flatpak bundle attached, and the app offers it as an update.

Layout:

```
surround_tuner/
  model.py          the profile (speakers, EQ, bass, upmix, TV centre)
  dsp/              biquad design, HRIR synthesis, test noise
  profiles.py       saved profiles: what they hold, triggers, templates
  autoswitch.py     which profile to use, from what is playing
  session.py        runs auto-switch and the phone remote
  agent.py          the background process, for when the window is closed
  remote/           phone remote: web server, pairing, QR code and the page
  engine/           profile → PipeWire filter-chain config, service control, devices
  updates.py        finding, downloading and installing new versions
  ui/               GTK4/libadwaita window, pages and custom widgets
plugin/             the sound modes and microphone noise removal plugins, in C
flatpak/            Flatpak manifest
data/               desktop file, AppStream metadata, icons
```

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
