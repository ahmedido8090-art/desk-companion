# ESP32 Desk Companion

A little screen for your desk: synced Spotify lyrics with album art, an animated
capybara that follows the time of day and reacts to what you're doing, and
push-to-talk voice commands for a Windows PC.

| Folder | Version |
|---|---|
| `tft-companion` | 1.8" 128x160 ST7735 colour screen, with voice commands |
| `oled-companion` | Original 128x64 I2C OLED, lyrics only (no voice) |

Each has `companion/` (ESP32 firmware) and `pc/` (Windows Python script).

## Parts

ESP32 dev board and a screen. For voice: INMP441 microphone, 2-leg push button,
LED and a 220 Ω - 1 kΩ resistor.

## Wiring (TFT version)

| Screen pin | ESP32 |
|---|---|
| CS | GPIO 5 |
| A0 (DC) | GPIO 21 |
| RESET | GPIO 4 |
| SCK | GPIO 18 |
| SDA | GPIO 23 |

Connect the screen's power and backlight pins as your module requires.

| Part | ESP32 |
|---|---|
| INMP441 VDD | 3V3 (not 5V) |
| INMP441 GND and L/R | GND |
| INMP441 SCK | GPIO 26 |
| INMP441 WS | GPIO 25 |
| INMP441 SD | GPIO 33 |
| Button | GPIO 27 and GND |
| LED | GPIO 32 → resistor → long leg; short leg → GND |

OLED version: SDA = GPIO 21, SCL = GPIO 22.

## Firmware

Install the ESP32 board package (tested with 4.0.0, TFT version) in the Arduino
IDE or `arduino-cli`.

- TFT libraries: *Adafruit ST7735 and ST7789 Library*, *Adafruit GFX Library*,
  *U8g2_for_Adafruit_GFX*
- OLED library: *U8g2*

Then upload the sketch in `companion/`:

```
arduino-cli compile --upload -p COM4 -b esp32:esp32:esp32 tft-companion/companion
```

Change `COM4` to your board's port.

## PC script

From `tft-companion/pc` (tested with Python 3.14):

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python companion.py
```

The first start with voice downloads the speech model, which can take a few
minutes. To start with Windows, make a shortcut to `.venv\Scripts\pythonw.exe`
with `companion.py` as its argument and put it in the `shell:startup` folder.

## Day and night (TFT version): set for Cairo, Egypt

**The times are tailored to Cairo.** The sky follows the real sunrise and sunset
there, worked out offline for each day, and the capybara (Mayoy) keeps later
hours to match:

| PC time | Mayoy |
|---|---|
| 2:00 AM – 7:59 AM | Sleeping |
| 8:00 AM – 10:59 AM | Waking up and yawning |
| 11:00 AM – sunset | Active |
| Sunset – 11:59 PM | Relaxed and happy |
| 12:00 AM – 1:59 AM | Sleepy |

While you're using an app, Mayoy may react to it instead. The sky turns to dawn
30 minutes before sunrise, to day 75 minutes after it, to sunset colours an hour
before sunset and to night 30 minutes after it. Without a recent time from the PC,
Mayoy sleeps under a night sky.

### Using another city

1. In `tft-companion/pc/sun.py`, set `LATITUDE` and `LONGITUDE` to your city's
   decimal coordinates (north and east are positive, south and west negative).
   For example, London is `51.5074, -0.1278`.
2. Set the Windows time zone to that city's. The clock and the sun times both use
   it, including summer time.
3. Restart the PC script. This is enough to move the sky; no reflash is needed.
4. Optional: to change Mayoy's hours, edit `currentMood()` in
   `tft-companion/companion/companion.ino` (times are minutes after midnight, so
   `8 * 60` is 8:00 AM), update the table above if you keep a fork, and upload the
   firmware again. The sky offsets are in `currentSky()` just below it.

The sun calculation doesn't handle places and dates where the sun never rises or
never sets (inside the polar circles).

If you're updating from an earlier version, update both the firmware and the PC
script: the time message between them has changed.

## Voice commands

Hold the button, speak, let go. Speech is recognised on your PC
(faster-whisper). A short tap clears the screen.

| Say | What happens |
|---|---|
| open / launch / start / play *app* | Opens it (Start menu, desktop, Steam, Riot and Epic games) |
| play *song* on YouTube | Plays it in your default browser |
| play *song* on my speaker | Connects the Bluetooth speaker, switches to it and plays the song from YouTube |
| switch to speaker | Moves the sound to the Bluetooth speaker |
| switch back to headphones | Returns to the output used before the speaker |
| close / quit *app* | Closes it |
| search for *words* | Google search; also "... on YouTube" |
| search Spotify for *song* | Shows the results in Spotify |
| next song, previous song, pause, resume | Controls Spotify or the YouTube song you asked for |
| ask Gemini *question* | Full answer in Chrome, short one on the screen |
| volume 40, volume up, volume down by 20, max volume | Changes the PC's main volume |
| mute, unmute | Mutes or restores the PC's sound |
| set Spotify volume to 30, turn Discord up, mute Chrome | Changes one app's Volume Mixer slider |

Volume steps are 10 points unless you say another amount. Raising or setting a
volume also unmutes it. An app can only be changed once Windows has an audio
control for it, so play something in it first if it isn't found. The screen shows
a volume bar.

Newly installed apps are found automatically: the list is rescanned when an app
isn't found. Add nicknames or other programs in `pc/apps.json`.

Notes:

- Closing normally works like clicking the window's X. **Discord and Spotify are
  force-closed**, because their X only hides them.
- "Ask Gemini" types into Chrome and presses Enter, only when Gemini is in front.
  You need to be signed in.

### YouTube songs (TFT version)

No Spotify Premium or YouTube API key is needed;
[yt-dlp](https://github.com/yt-dlp/yt-dlp) is used only to search. Official audio
and lyric uploads are preferred. For a song you asked for by voice, the screen
shows a large cover with the title and progress bar, **without lyrics**, because
YouTube uploads are timed too differently. If the browser moves on to another
video, the screen no longer follows it. Browser autoplay settings and adverts can
affect playback.

### Bluetooth speaker (TFT version)

The sound goes from the PC to the speaker, not through the ESP32, so the PC needs
Bluetooth. Pair the speaker in Windows first. Then add its name, as Windows shows
it in brackets (for example "Headphones (MT)" is `MT`), to `pc/apps.json`:

```json
"speaker": "MT"
```

Optional settings in the same file:

- `"headphones"`: the full output name to fall back to when no earlier output is
  remembered, or it isn't available. Default:
  `"Headphones (High Definition Audio Device)"`.
- `"speaker_delay"`: how many seconds Spotify lyrics are held back while the
  speaker is in use (default 1.0).

The earlier output is saved in `pc/audio_state.json`, which git ignores. Switching
to the speaker leaves the Windows calls output alone, and apps set to a specific
output keep it. `python speaker.py` lists the outputs.

### Gemini short answers (optional)

Create a key in [Google AI Studio](https://aistudio.google.com/apikey) and save
it as the only line of `tft-companion/pc/gemini_key.txt`. That file is ignored by
git; keep it private. The short answer is a separate reply from the one in
Chrome, doesn't use web search, and can be wrong or out of date.

## Privacy

Sound is sent to the PC only while the button is held (plus a moment after). The
latest recording is kept in `pc/last_command.wav`, and `pc/companion.log` records
what was heard. Searches (including YouTube song requests) and Gemini questions
are sent to those services. Lyrics
come from [lrclib.net](https://lrclib.net).
