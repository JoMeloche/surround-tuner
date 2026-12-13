# TV input: play your TV through your 7.1 speakers

Send the sound from your TV (and the PS5, Switch or apps like Jellyfin on it) into the Sound Blaster X4's optical input, and Surround Tuner plays it on all your speakers with the same upmix, bass redirection and EQ as your PC.

```
TV optical out ──TOSLINK──> X4 "Line in / Optical in" ──> Surround Tuner ──> X4 7.1 outputs
```

## What you need

- A **TOSLINK to mini-TOSLINK** cable, or a 3.5 mm mini-optical adapter for a normal TOSLINK cable. The X4's input on the back is a combined 3.5 mm line/optical jack, so a square TOSLINK plug doesn't fit.
- No USB adapter is needed with the X4. On another sound card without an optical input, any USB S/PDIF capture adapter works the same way.

## Setup

1. Connect the TV's **optical out** to the X4's **Line in / Optical in** jack.
2. On the TV, set **Digital audio out** to **PCM** (sometimes called *Stereo*). The X4's input only takes stereo PCM. With *Auto*, *Bitstream*, *Dolby Digital* or *DTS*, consoles and apps send compressed 5.1 that the input can't read, and you hear silence or noise.
3. On the TV, choose **optical output only** (or turn the TV speakers off), so you don't hear an echo.
4. In Surround Tuner, open **TV input**, turn on **Play the TV input** and pick the X4's input. Digital and Sound Blaster inputs are listed first and one is picked for you.
5. Play something on the TV. **Status** turns to *Playing* and the meter moves.

## If you hear nothing

- **Status says "no sound is coming in"**: the X4 is recording silence. Check the TV is set to PCM and actually outputs to optical. Then check the X4's input switch: run `alsamixer -c X4` in a terminal, press **F4** for capture controls and look for an input or *S/PDIF* / *Optical* switch. On Windows, Creative's app switches this jack between line and optical, so Linux may need the same switch. (If you find the control, tell us its name so the app can switch it for you.)
- **Status says "Input not found"**: the X4 isn't connected, or its input is turned off. In your sound settings (or `pavucontrol`, *Configuration* tab) pick a profile that includes an input, such as *Analog Surround 7.1 Output + Analog Stereo Input*.
- **Find the input's exact name**: `wpctl status` lists it under *Sources*.

## Lip sync and latency

TV sound arrives a little later than the picture would on the TV's own speakers.

- Turn on the TV's **game mode** (or PC mode). It cuts the TV's own delay.
- Lower **Latency** on the TV input page until you hear crackles, then raise it a step. 5–10 ms works on most PCs. The app shows the buffer size PipeWire really uses (a power of two, such as 256 samples ≈ 5.3 ms).
- If speech still leads the picture, set the TV's own *audio delay* or *lip sync* setting to compensate.

## Dolby Digital and DTS

Surround Tuner doesn't decode Dolby Digital or DTS from the optical input. The X4's input only captures stereo PCM, so there is no compressed stream to decode; set the TV to PCM instead. Stereo from the TV is upmixed to 7.1 (turn off **Upmix to 7.1** to keep it on the front left and right).

## Using the TV as centre at the same time

You can combine TV input with **TV centre**, but the TV then plays the centre channel of its own sound back over HDMI, with its own delay. Usually it's better to keep TV centre off while watching the TV itself.
