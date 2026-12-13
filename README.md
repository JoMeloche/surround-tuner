# Surround Tuner

A modern Linux audio app that brings Sound Blaster–style features to any 7.1 speaker setup, built first for the **Creative Sound Blaster X4**, whose own control software doesn't run on Linux.

> Status: planning. No code yet.

## Goals

- **Virtual 3D surround** for a real 7.1 speaker setup (and for headphones), with upmixing of stereo and 5.1 sources.
- **Bass redirection**: route low frequencies from small speakers to the subwoofer with an adjustable crossover.
- **Room correction with a microphone**: measure the room with a sweep and generate correction filters per speaker (levels, delays, EQ).
- **Auto EQ** based on the measured or known response of the speakers.
- **Dolby Atmos–style height effects**, if feasible with open tools (true Dolby Atmos decoding is proprietary, so this will likely be an open object/height virtualisation approach).
- **Use the TV or monitor as the centre speaker**: send the centre channel over HDMI/DisplayPort audio, time-aligned with the other speakers.
- **A very nice, modern UI**.

## Platforms

- **Bazzite** first (immutable Fedora, so shipping as a Flatpak is the likely route).
- Any modern Linux desktop running **PipeWire**.
- **Android TV**: stretch goal, to be explored later.

## Likely building blocks (to be decided)

- PipeWire filter-chain / virtual sinks for routing and DSP
- Convolution and parametric EQ (e.g. via PipeWire's built-in filters or LV2 plugins)
- Measurement based on exponential sine sweeps
- UI toolkit: to be chosen (e.g. GTK4/libadwaita, Qt/QML, or Flutter)

## License

To be decided.
