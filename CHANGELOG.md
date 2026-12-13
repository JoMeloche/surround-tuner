# Changelog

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
