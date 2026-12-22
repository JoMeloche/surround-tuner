# Profiles and phone remote

## Profiles

A profile is a saved sound. Click a card on the **Profiles** page to use it, or switch from the button at the top of any page. What you change on the other pages is saved in the profile you're using.

| Each profile has its own | Shared by all profiles |
|---|---|
| 3D sound, equalizer, upmix, subwoofer and bass (LFE) levels, headphone sound, dialogue boost, volume leveling, footstep boost | Speaker setup, crossover, room correction, Auto EQ, devices, TV input, night mode |

So you measure your room once, and night mode stays on when the app switches from a film to a game.

### Switching automatically

1. Press the pencil on a profile.
2. Turn on **The TV input plays**, or open **Add an app** and pick one. An app shows up there after it has played some sound.

The rules:

- The profile starts after about 2 seconds of sound, so a notification doesn't switch anything.
- When several things play, the one that started last wins.
- When it stops, the app waits 20 seconds (you can change that) and goes back to the profile you were using.
- A profile you pick by hand stays until something new starts.

**Two consoles on one TV:** the app hears that the TV is playing, but not which console it is. Turn on **The TV input plays** for both, for example *PS5* and *Switch 2*. The one you used last is picked, and you can change it from your phone.

**Jellyfin in a browser** counts as the browser (Firefox, for example), so any video in that browser starts the profile. The Jellyfin desktop app is recognised by itself.

Some switches change the shape of the sound processing (for example 3D sound going on or off). Those restart the audio engine, which you hear as a short gap.

## Phone remote

<img src="screenshots/phone-remote.png" alt="The remote on a phone" width="270">

1. Open **Phone remote** and turn it on.
2. If it says the firewall is blocking phones, press **Allow**.
3. Press **Pair a phone** and scan the QR code with your phone, on the same Wi-Fi.
4. In Chrome, use the menu and **Add to Home screen**.

Slide the bar to change the volume. Tapping it does nothing on purpose, so you can't make it loud by accident.

### Is it safe?

- It is off until you turn it on, and nothing listens on the network while it is off.
- Pairing works for 3 minutes after you press the button, for one phone, and stops after 5 wrong codes. **Remove** locks a phone out at once.
- It only answers addresses on a home network. Don't forward its port in your router.
- A paired phone can change the volume, mute, profile, quick settings and automatic switching. It can't do anything else on the PC.
- The connection is not encrypted, because phones reject certificates made at home. Someone who can already listen in on your Wi-Fi could copy a phone's key and change your sound. Use it on a network you trust.

### If the phone can't connect

- Check that the phone is on the same network, not on mobile data or a guest Wi-Fi.
- Open the port by hand: `sudo firewall-cmd --permanent --add-port=47815/tcp && sudo firewall-cmd --reload`
- The PC may have a new address. Look on the Phone remote page, and reserve the address in your router so it stays the same.
- See what the background process says: `journalctl --user -u surround-tuner-agent`
