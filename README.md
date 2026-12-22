# Surround Tuner

A modern Linux audio app that brings Sound Blaster–style features to any 7.1 speaker setup, built first for the **Creative Sound Blaster X4**, whose own control software doesn't run on Linux. It runs on top of **PipeWire**, so it works with every app without any per-app setup.

> Status: early but working. Upmix, bass redirection, Virtual 3D, room correction and Auto EQ are all in.

![Overview](docs/screenshots/overview.png)

| Speakers | Equalizer |
|---|---|
| ![Speakers](docs/screenshots/speakers.png) | ![Equalizer](docs/screenshots/eq.png) |

| 3D Sound | Microphone |
|---|---|
| ![3D Sound](docs/screenshots/virtual3d.png) | ![Microphone](docs/screenshots/microphone.png) |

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
| Test noise per speaker | ✅ |
| **Room correction** with a microphone: measures each speaker's level, distance and in-room response, then corrects them. Supports mic calibration files and averaging several seats | ✅ |
| **Auto EQ**: load a speaker's measured response (FRD/CSV/REW) and fit an EQ to a flat, house or Harman target, or pick any of 8,800+ headphones from the AutoEq database. Works together with room correction: room correction re-fits on top of it, so nothing is corrected twice | ✅ |
| **Virtual 3D** (Atmos-style): four virtual height speakers above your front and rear pairs, a wider sound stage, and voices lifted toward the screen. Real Dolby Atmos decoding is proprietary, so this is open height virtualisation | ✅ |
| **Microphone cleanup** for voice chat: removes background noise and the sound of your own speakers, evens out your loudness, and can mute while you're not talking | ✅ |
| Android TV | 🔭 later |

## Install on Bazzite (or any Linux with Flatpak)

One line, in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/jomeloche/surround-tuner/main/install.sh | bash
```

It downloads the code to `~/.local/share/surround-tuner/src`, installs the build tools and the GNOME 51 runtime from Flathub (first time only), builds the app and installs it for your user. Then open **Surround Tuner** from your app menu, or run `flatpak run io.github.jomeloche.SurroundTuner`.

To update later, run the same line again. It pulls the latest code and rebuilds.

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
8. **TV input** (optional): play the TV's sound through your speakers. See [TV input setup](docs/tv-input.md).
9. **Microphone** (optional): turn on **Microphone cleanup** and pick your microphone. Every app then records from **Surround Tuner Microphone**. Use **Record a test** to hear it with and without cleanup.

Changes apply instantly. The processing keeps running when you close the window, and starts again when you log in. Turn it off with the switch on the Overview page.

## How it works

- The app writes a PipeWire config to `~/.config/surround-tuner/engine.conf` and runs it as its own small PipeWire process, the systemd user service `surround-tuner-engine.service`. It creates a virtual 7.1 device called **Surround Tuner**; apps play into it, and the processed sound goes to your sound card. Your main PipeWire server is never restarted.
- The DSP is PipeWire's built-in **filter-chain**: per channel a copy → crossover → EQ → delay → gain → polarity chain, plus a bass mixer for the subwoofer. Moving a slider updates the running graph live (`pw-cli set-param`), with no dropouts.
- **Upmixing** uses PipeWire's own channel mixer, enabled for every stereo stream with a drop-in in `~/.config/pipewire/{client,client-rt,pipewire-pulse}.conf.d/90-surround-tuner-upmix.conf`. Apps that were already playing pick it up after a restart.
- **Virtual 3D** is a stage at the start of the graph. Each pair's side signal (L − R) is played again through an *elevation filter* (from the Brown & Duda pinna model plus Blauert's 8 kHz "above" band), decorrelated and delayed 4 ms like a ceiling reflection, which creates four virtual height speakers. Width is first-order crosstalk cancellation on the side signal only, so voices in the middle stay put. Lift is a gentle elevation filter on the front three. The filters are generated once into `~/.config/surround-tuner/virtual3d/`, and every amount is a live mixer gain.
- **TV input** adds a PipeWire loopback that records the chosen input (such as the X4's optical in) and plays it into the Surround Tuner device, upmixed to 7.1, so it goes through the same processing as the PC's own sound.
- **Microphone cleanup** runs as a second, separate service (`surround-tuner-mic.service`), so changing speaker settings never interrupts a call. The microphone first goes through WebRTC's echo canceller (part of PipeWire), which listens to what your sound card plays and removes it. Then a small plugin built around [RNNoise](https://github.com/xiph/rnnoise), a neural network trained on speech, removes noise and evens out loudness. It adds about 30 ms, plus PipeWire's buffers. The real microphone is only on while an app records, and room correction always uses it directly, without cleanup.
- **TV as centre** adds a PipeWire combine-stream sink that sends 7 channels to the sound card and the centre to the TV.
- Settings are saved in `~/.config/surround-tuner/profile.json`.

### Uninstall

```bash
systemctl --user disable --now surround-tuner-engine.service surround-tuner-mic.service
rm -f ~/.config/systemd/user/surround-tuner-{engine,mic}.service \
      ~/.config/pipewire/*.conf.d/90-surround-tuner-upmix.conf
rm -rf ~/.config/surround-tuner
flatpak uninstall --user io.github.jomeloche.SurroundTuner
systemctl --user restart pipewire-pulse
```

## Troubleshooting

- **No sound after turning it on**: check that the system output is "Surround Tuner" and that the X4 is on a 7.1 profile. `systemctl --user status surround-tuner-engine` and `journalctl --user -u surround-tuner-engine` show engine errors.
- **Stereo only plays on the front speakers**: restart the app that's playing (upmixing applies to streams started after it was turned on).
- **See the generated config**: menu → *Open config folder*.

## Development

The app is Python 3 with GTK 4 and libadwaita. On a regular distro you can run it from the source folder:

```bash
# Fedora: sudo dnf install python3-gobject gtk4 libadwaita python3-numpy
# Debian/Ubuntu: sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 python3-numpy
python3 -m surround_tuner
```

Microphone cleanup needs the plugin in `plugin/`, which the Flatpak builds for you. To build it from source, install [RNNoise 0.2](https://github.com/xiph/rnnoise/releases) as a static library, run `meson setup _build && meson compile -C _build`, and start the app with `SURROUND_TUNER_PLUGIN_DIR=$PWD/_build`. Without it the app uses WebRTC's simpler noise removal.

On Bazzite, build the Flatpak as above instead (the base system is read-only).

Tests cover the DSP maths and the generated PipeWire graphs:

```bash
pip install pytest numpy
python3 -m pytest
```

Layout:

```
surround_tuner/
  model.py          the profile (speakers, EQ, bass, upmix, TV centre)
  dsp/              biquad design, HRIR synthesis, test noise
  engine/           profile → PipeWire filter-chain config, service control, devices
  ui/               GTK4/libadwaita window, pages and custom widgets
plugin/             microphone noise removal (C, LADSPA)
flatpak/            Flatpak manifest
data/               desktop file, AppStream metadata, icons
```

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
