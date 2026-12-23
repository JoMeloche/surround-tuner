# Changelog

## 0.3.2 (2026-12-23)

### New
- **No more pause** when you change the crossover frequency or switch Virtual 3D on or off.
- **Tray icon.** Closing the window now keeps Surround Tuner in the system tray. Click the icon to open the window, or use its menu to turn processing, Virtual 3D or night mode on and off. "Show in tray at login" starts it hidden in the tray when you log in. On GNOME, the tray needs the AppIndicator extension; without a tray, closing the window quits the app as before.

### Fixed
- **Room correction no longer cuts everything.** The fit lined the measurement up with the target by its average, and a small speaker's roll-off (or a deep dip) dragged that average down, so the rest of the response looked too loud and got broad cuts of up to 12 dB. It now lines up on the part of the response the EQ can actually correct.
- Room correction for small speakers starts at the crossover instead of below it, where they get no signal anyway.
- Room correction no longer stacks bands to get round its limits: "Maximum boost" now limits the total boost, not each band, and bands no longer fight each other (a deep cut with boosts on its flanks). Corrections use fewer, gentler bands for the same accuracy.
- Re-fitting is about 4× faster, so changing a correction setting no longer stalls the window.

### Changed
- **Without a mic calibration, room correction stays below the handover frequency** (500 Hz by default). An uncalibrated mic colours the mids and treble by several dB, the same on every speaker, and room correction used to "correct" the mic. Each measurement now records whether it was calibrated; older measurements count as uncalibrated.
- **Room correction follows only the broad trend above 300 Hz.** There the response at your seat is a comb of reflections that changes every few centimetres, so the fit uses 1/3-octave smoothing and broad bands (Q up to 3). Below 300 Hz it still cuts room modes precisely.
- **Crossover suggestion.** After measuring, the Room correction page suggests a crossover from where your speakers' bass falls away, with a button to use it.
- The Room correction page shows each speaker's correction range, and suggests measuring more positions when there is only one.

## 0.3.1 (2026-12-22)

### Fixed
- The update button in 0.3.0 couldn't install new versions and only offered the download page. If you have 0.3.0, run the install line once more to get this version; updates work from the app after that.

## 0.3.0 (2026-12-22)

### New
- **Night mode.** Loud moments get quieter, quiet ones clearer, and the bass calmer. Voices in the centre have their own control, so an explosion doesn't pull them down.
- **Dialogue boost.** Raises and brightens voices and lowers everything else while someone speaks. Also works on plain stereo.
- **Volume leveling.** Brings the TV, games and music to a similar loudness, without flattening quiet scenes.
- **Footstep boost.** Lifts footsteps and other quiet detail in games, and holds back loud shots and rumble.
- All four are on the new Sound modes page and as buttons on the Overview page, and switch without interrupting the sound.
- **Profiles.** Save a sound for each thing you do, such as Movies, PS5 or Music, and switch from any page. A profile can start by itself when an app or the TV input plays, and the app goes back to the one you were using afterwards. Speaker setup and room correction are shared, so you only measure once. Your current settings become the first profile, *Everyday*.
- **Phone remote.** Change the volume, profile and quick settings from your phone's browser. It is off by default, and only phones you pair with a QR code or a 6-digit code can use it.
- **Live level meters.** The new Levels page shows which of the 8 speakers are playing and how loud, on a map of the room and on meters with peak markers. Switch between what apps play and what your speakers get. It warns you when the sound is too loud, with a button that lowers the preamp to fit, and when only stereo is arriving because the upmix isn't reaching an app. The Overview page has a small version, and speakers light up on the Speakers page.
- **Microphone cleanup for voice chat.** Removes background noise (with RNNoise) and the sound of your own speakers (with WebRTC echo cancellation), evens out your loudness, cuts rumble and can mute while you're not talking. Apps record from a new "Surround Tuner Microphone". Record a test on the Microphone page to hear it with and without cleanup. Room correction keeps using the real, unprocessed microphone.
- **Updates from inside the app.** A card in the sidebar tells you when a new version is out, shows what changed and installs it with one click, while your sound keeps playing. Automatic checks can be turned off under *Check for updates* in the menu.
- **What's new** in the menu lists the changes in every version.

### Changed
- The install line now downloads a ready-made build instead of compiling the app, so it's much faster. Add `-s -- --source` to build the latest code.
- Turning upmixing on or off now reaches apps that are already playing, without cutting off their sound.

### Fixed
- The TV input's signal light said “Playing” even when the input was silent, on PipeWire versions whose recorder adds a file header.
- Icons in the sidebar were filled in, or missing for Equalizer, on GNOME 51.
- The TV input stopped for good if its device was missing for a moment, such as at login. It now waits for it.
- Room correction says so when the microphone is gone, instead of recording from another one.

## 0.2.1 (2026-12-13)

### Changed
- **Auto EQ and room correction now work together.** Auto EQ becomes each speaker's own correction, and room correction re-fits on top of it automatically, so nothing is corrected twice. When you have a room measurement, room correction handles the room below the handover frequency (500 Hz by default) and Auto EQ handles the speaker above it. Speaker levels stay matched when you add or remove an Auto EQ correction.
- The Auto EQ page shows your room measurement straight away, with a chart of the speaker, the room and the combined result before you apply anything. The Room correction page shows the Auto EQ curve too.
- Auto EQ for speakers can be removed again, per speaker or for all of them.

### Fixed
- Headphone corrections from the AutoEq database no longer change the speaker EQ. They only apply on headphones.
- The Room correction page could fail to open when a saved measurement existed.

## 0.2.0 (2026-12-13)

### New
- **Room correction with a microphone.** Every speaker plays a short sweep while the mic listens at your seat. Surround Tuner then sets each speaker's level, distance and correction EQ. Supports mic calibration files (UMIK-1 style), averaging several seats, a flat or warm target, and an on/off switch to compare.
- **Auto EQ.** Load a speaker's measured frequency response (FRD, REW export or CSV) and fit an EQ to a flat, house or Harman target, or pick any of 8,800+ headphones from the AutoEq database.
- **Virtual 3D (Atmos-style).** Four virtual height speakers above the front and rear pairs, a wider sound stage and voices lifted toward the screen, with Movies, Music and Games presets.
- **TV input.** Play your TV, console or TV apps through the 7.1 speakers via the Sound Blaster X4's optical input, with upmix, bass redirection and EQ. See [docs/tv-input.md](docs/tv-input.md).

### Fixed
- The device list could come back empty on a busy system, because `pw-dump` adds updates after its first answer.

## 0.1.0 (2026-12-13)

First release: stereo to 7.1 upmix, bass redirection, per-speaker level, distance, polarity and EQ, TV as centre speaker, headphone virtual 7.1, Flatpak and one-line installer.
