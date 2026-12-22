# Changelog

## Unreleased

### New
- **Profiles.** Save a sound for each thing you do, such as Movies, PS5 or Music, and switch from any page. A profile can start by itself when an app or the TV input plays, and the app goes back to the one you were using afterwards. Speaker setup and room correction are shared, so you only measure once. Your current settings become the first profile, *Everyday*.
- **Phone remote.** Change the volume, profile and quick settings from your phone's browser. It is off by default, and only phones you pair with a QR code or a 6-digit code can use it.

### Changed
- Turning upmixing on or off now reaches apps that are already playing, without cutting off their sound.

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
