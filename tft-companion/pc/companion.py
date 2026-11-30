"""Reads Spotify from Windows, fetches synced lyrics, sends them to the ESP32.

Usage:  python companion.py             (finds the ESP32 automatically)
        python companion.py COM5        (use a specific port)
        python companion.py --preview   (no ESP32 needed, prints to the terminal)
"""
import asyncio
import bisect
import ctypes
import io
import json
import os
import queue
import re
import sys
import threading
import urllib.parse
import urllib.request
from ctypes import wintypes
from datetime import datetime, timezone

import serial
from PIL import Image, ImageFilter, ImageOps
from serial.tools import list_ports
from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as MediaManager,
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
)
from winrt.windows.storage.streams import Buffer, InputStreamOptions

LYRIC_OFFSET = 0.3  # seconds; raise if lyrics feel late, lower if early
USB_VENDORS = {0x10C4, 0x1A86, 0x0403, 0x303A}  # CP210x, CH340, FTDI, Espressif
API = "https://lrclib.net/api/"
BAUD = 460800  # must match Serial.begin in companion.ino
COVER_SIZE = 88  # must match COVER_SIZE in companion.ino


MAX_ACTIVITY = 21  # characters that fit on the screen

# What to show for the focused app. Keys are .exe names in lowercase (see Task
# Manager -> Details). Add your own here, then restart the companion.
ACTIVITIES = {
    "league of legends.exe": "playing League of Legends",
    "leagueclient.exe": "in the League client",
    "leagueclientux.exe": "in the League client",
    "valorant-win64-shipping.exe": "playing VALORANT",
    "cs2.exe": "playing CS2",
    "fortniteclient-win64-shipping.exe": "playing Fortnite",
    "gta5.exe": "playing GTA V",
    "rocketleague.exe": "playing Rocket League",
    "javaw.exe": "playing Minecraft",
    "minecraft.windows.exe": "playing Minecraft",
    "robloxplayerbeta.exe": "playing Roblox",
    "steam.exe": "browsing Steam",
    "steamwebhelper.exe": "browsing Steam",
    "chrome.exe": "browsing Chrome",
    "msedge.exe": "browsing Edge",
    "firefox.exe": "browsing Firefox",
    "brave.exe": "browsing Brave",
    "opera.exe": "browsing Opera",
    "discord.exe": "chatting on Discord",
    "code.exe": "coding in VS Code",
    "windowsterminal.exe": "in the terminal",
    "powershell.exe": "in the terminal",
    "cmd.exe": "in the terminal",
    "explorer.exe": "",  # desktop, taskbar, folders: just chill
    "lockapp.exe": "",
    "searchhost.exe": "",
    "startmenuexperiencehost.exe": "",
    "shellexperiencehost.exe": "",
    "applicationframehost.exe": "",
    "spotify.exe": "picking a song",
    "obs64.exe": "using OBS",
    "winword.exe": "writing in Word",
    "excel.exe": "working in Excel",
    "powerpnt.exe": "making slides",
    "notepad.exe": "taking notes",
    "vlc.exe": "watching VLC",
}


def focused_exe():
    """File name of the app whose window is in focus, or "" if unknown."""
    user32 = ctypes.WinDLL("user32")
    kernel32 = ctypes.WinDLL("kernel32")
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    window = user32.GetForegroundWindow()
    if not window:
        return ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    process = kernel32.OpenProcess(0x1000, False, pid.value)  # query limited info
    if not process:
        return ""  # for example an app running as administrator
    try:
        path = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(path))
        if not kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)):
            return ""
        return os.path.basename(path.value)
    finally:
        kernel32.CloseHandle(process)


def activity_for(exe):
    if not exe:
        return ""
    label = ACTIVITIES.get(exe.lower())
    if label is None:
        label = "using " + os.path.splitext(exe)[0]
    return label[:MAX_ACTIVITY]


def api_get(path, params):
    url = API + path + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": "oled-companion/1.0"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def parse_lrc(text):
    lines = []
    for row in text.splitlines():
        match = re.match(r"\[(\d+):(\d+(?:\.\d+)?)\](.*)", row)
        if match:
            minutes, seconds, words = match.groups()
            lines.append((int(minutes) * 60 + float(seconds), words.strip()))
    return sorted(lines)


def fetch_lyrics(title, artist, duration):
    """Return a list of (time, text). Empty list means no synced lyrics."""
    results = api_get("search", {"track_name": title, "artist_name": artist})
    synced = [r for r in results if r.get("syncedLyrics")]
    if duration:
        # a different version of the song would be out of sync
        synced = [r for r in synced if abs((r.get("duration") or 0) - duration) <= 4]
        synced.sort(key=lambda r: abs(r["duration"] - duration))
    return parse_lrc(synced[0]["syncedLyrics"]) if synced else []


async def read_spotify(manager):
    """Return info about the playing track, or None if Spotify isn't playing."""
    for session in manager.get_sessions():
        if "spotify" not in session.source_app_user_model_id.lower():
            continue
        status = session.get_playback_info().playback_status
        if status != PlaybackStatus.PLAYING:
            return None
        media = await session.try_get_media_properties_async()
        timeline = session.get_timeline_properties()
        # Windows only updates the position now and then, so add the elapsed time
        age = (datetime.now(timezone.utc) - timeline.last_updated_time).total_seconds()
        duration = timeline.end_time.total_seconds()
        position = timeline.position.total_seconds() + max(age, 0)
        if duration:
            position = min(position, duration)
        return {
            "title": media.title,
            "artist": media.artist,
            "position": position,
            "duration": duration,
            "thumbnail": media.thumbnail,
        }
    return None


def encode_cover(data):
    """Turn a cover image into RGB565 pixels, as 4 hex digits each."""
    image = Image.open(io.BytesIO(data)).convert("RGB")
    # shrink the whole picture without cropping (padded if it isn't square)
    image = ImageOps.pad(image, (COVER_SIZE, COVER_SIZE), Image.Resampling.LANCZOS)
    image = image.filter(ImageFilter.UnsharpMask(radius=1, percent=60, threshold=0))
    pixels = image.tobytes()
    return "".join(
        f"{(r & 0xF8) << 8 | (g & 0xFC) << 3 | b >> 3:04x}"
        for r, g, b in zip(pixels[0::3], pixels[1::3], pixels[2::3]))


async def read_cover(thumbnail):
    """Return the encoded cover, or None if it isn't available."""
    if thumbnail is None:
        return None
    try:
        stream = await thumbnail.open_read_async()
        buffer = Buffer(stream.size)
        result = await stream.read_async(buffer, stream.size, InputStreamOptions.NONE)
        return encode_cover(bytes(result))
    except (OSError, ValueError):
        return None  # the lyrics still work without a cover


def clean(text):
    for fancy, plain in {"’": "'", "‘": "'", "“": '"', "”": '"', "…": "...",
                         "—": "-", "–": "-"}.items():
        text = text.replace(fancy, plain)
    return " ".join(text.split())[:180]


def karaoke_line(lines, position):
    """Return (text, ms since the line started, ms the highlight should take)."""
    index = bisect.bisect_right([t for t, _ in lines], position) - 1
    if index < 0 or not lines[index][1]:
        return "~ ~ ~", 0, 0
    start, text = lines[index]
    gap = lines[index + 1][0] - start if index + 1 < len(lines) else 6.0
    # only line timings exist: estimate singing time so long pauses don't slow it
    sing = min(gap * 0.95, 1.0 + len(text) * 0.12)
    return text, int((position - start) * 1000), max(int(sing * 1000), 1)


def find_port():
    for port in list_ports.comports():
        if port.vid in USB_VENDORS:
            return port.device
    return None


class BoardReader:
    """Reads the ESP32 in the background: text lines mixed with mic sound.

    Sound comes in packets that start with A5 5A (see mic.h). It arrives too
    fast to be read only once per round of the main loop.
    """

    MARK = b"\xa5\x5a"
    MAX_SOUND = 16000 * 2 * 12  # 12 seconds, the board stops after 10

    def __init__(self, link, recordings):
        self.link = link
        self.recordings = recordings  # finished recordings are put here
        self.cover_wanted = threading.Event()
        self.failed = threading.Event()
        self.pending = b""
        self.text = b""
        self.sound = None  # bytearray while recording
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        try:
            while self.link.is_open:
                data = self.link.read(max(self.link.in_waiting, 1))
                if data:
                    self.feed(data)
        except (serial.SerialException, OSError, TypeError, AttributeError):
            self.failed.set()  # unplugged or closed

    def add_text(self, data):
        self.text = (self.text + data)[-64:]
        if b"?cover" in self.text:
            self.text = b""
            self.cover_wanted.set()

    def feed(self, data):
        self.pending += data
        while True:
            start = self.pending.find(self.MARK)
            if start < 0:
                # keep a last A5, it may be the start of the next packet
                keep = 1 if self.pending.endswith(self.MARK[:1]) else 0
                self.add_text(self.pending[:len(self.pending) - keep])
                self.pending = self.pending[len(self.pending) - keep:]
                return
            self.add_text(self.pending[:start])
            self.pending = self.pending[start:]
            if len(self.pending) < 3:
                return
            kind = self.pending[2:3]
            if kind == b"D":
                if len(self.pending) < 5:
                    return
                length = int.from_bytes(self.pending[3:5], "little")
                if length > 1024:  # damaged
                    self.pending = self.pending[2:]
                    continue
                if len(self.pending) < 5 + length:
                    return
                if self.sound is not None and len(self.sound) < self.MAX_SOUND:
                    self.sound += self.pending[5:5 + length]
                self.pending = self.pending[5 + length:]
                continue
            if kind == b"S":
                self.sound = bytearray()
                print("Voice: listening...")
            elif kind == b"E" and self.sound is not None:
                self.recordings.put(bytes(self.sound))
                self.sound = None
            self.pending = self.pending[3:]


def voice_worker(recordings, answers):
    """Turns recordings into actions, off the main loop as it takes a moment."""
    try:
        from voice import Voice
        listener = Voice()
        listener.load()
        print("Voice: ready")
    except Exception as error:  # lyrics must keep working without voice
        print("Voice: not available:", repr(error))
        listener = None
    while True:
        pcm = recordings.get()
        try:
            if listener is None:
                from voice import Voice
                listener = Voice()
            answers.put(listener.handle(pcm))
        except Exception as error:
            print("Voice: failed:", repr(error))
            answers.put((False, "voice error"))


def open_serial(name):
    link = serial.Serial()
    link.port = name
    link.baudrate = BAUD
    link.timeout = 0.05
    link.write_timeout = 3
    link.dtr = False  # avoid holding the ESP32 in reset
    link.rts = False
    link.open()
    return link


async def main():
    args = sys.argv[1:]
    preview = "--preview" in args
    fixed_port = next((a for a in args if not a.startswith("-")), None)

    if not preview:
        # only one copy may run, otherwise they fight over the COM port
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW(None, False, "oled-companion")
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            print("The companion is already running.")
            return

    manager = await MediaManager.request_async()
    link = None
    last_message = None
    track = None
    lyrics_task = None
    retry_at = 0.0
    cover = None
    track_started = 0.0
    cover_read_at = 0.0
    cover_sent_at = 0.0
    cover_pending = False
    reader = None
    recordings = queue.Queue()
    answers = queue.Queue()
    loop = asyncio.get_running_loop()
    if not preview:
        threading.Thread(target=voice_worker, args=(recordings, answers),
                         daemon=True).start()

    while True:
        if not preview and link is None:
            name = fixed_port or find_port()
            try:
                if name:
                    link = open_serial(name)
                    print("Connected to", name)
                    await asyncio.sleep(2)  # the board may reboot on connect
                    link.reset_input_buffer()
                    reader = BoardReader(link, recordings)
            except serial.SerialException as error:
                print("Can't open port:", error)
            if link is None:
                print("Waiting for the ESP32...")
                await asyncio.sleep(3)
                continue

        try:
            now = await read_spotify(manager)
        except OSError:
            now = None  # Spotify closed while we were reading it

        today = datetime.now()
        # used only when no music is playing, so Spotify always has priority
        message = (f"I\t{today:%H:%M}\t{today:%a} {today.day} {today:%b %Y}"
                   f"\t{clean(activity_for(focused_exe()))}")
        shown = message
        if now and now["title"]:
            key = (now["title"], now["artist"])
            if key != track:
                cover = None
                cover_pending = False
                track_started = loop.time()
                cover_read_at = 0.0
            # Windows can lag behind with the new picture, so keep checking briefly
            age = loop.time() - track_started
            if (cover is None or age < 6) and loop.time() - cover_read_at >= 1:
                cover_read_at = loop.time()
                latest = await read_cover(now["thumbnail"])
                if latest and latest != cover:
                    cover = latest
                    cover_pending = True  # send right away
            failed = (lyrics_task is not None and lyrics_task.done()
                      and lyrics_task.exception() is not None)
            if key != track or (failed and loop.time() >= retry_at):
                track = key
                retry_at = loop.time() + 15
                lyrics_task = asyncio.create_task(asyncio.to_thread(
                    fetch_lyrics, now["title"], now["artist"], now["duration"]))

            elapsed_ms, length_ms = 0, 0
            if not lyrics_task.done():
                lyric = "finding lyrics..."
            elif lyrics_task.exception() is not None:
                lyric = "lyrics unavailable"
            else:
                lines = lyrics_task.result()
                if not lines:
                    lyric = "~ no lyrics, just vibes ~"
                else:
                    lyric, elapsed_ms, length_ms = karaoke_line(
                        lines, now["position"] + LYRIC_OFFSET)

            heading = clean(f'{now["title"]} - {now["artist"]}')
            message = "\t".join([
                "P", heading, str(int(now["position"])), str(int(now["duration"])),
                str(elapsed_ms), str(length_ms), clean(lyric)])
            shown = f"{heading} | {clean(lyric)}"

        if preview:
            if shown != last_message:
                print(shown.replace("\t", " | "))
                last_message = shown
        else:
            try:
                if reader.failed.is_set():
                    raise serial.SerialException("read failed")
                while not answers.empty():
                    opened, reply = answers.get()
                    link.write(f"V\t{int(opened)}\t{clean(reply)}\n".encode("utf-8"))
                link.write((message + "\n").encode("utf-8"))
                # the board asks again if the cover got lost or it restarted
                if reader.cover_wanted.is_set():
                    reader.cover_wanted.clear()
                    if loop.time() - cover_sent_at >= 1.5:
                        cover_pending = True
                # sent after the song info, so the board knows which song it is
                if message.startswith("P") and cover and cover_pending:
                    link.write(f"A\t{cover}\n".encode("ascii"))
                    cover_pending = False
                    cover_sent_at = loop.time()
            except (serial.SerialException, OSError):
                print("ESP32 disconnected")
                link.close()
                link = None

        await asyncio.sleep(0.2)


if __name__ == "__main__":
    if sys.stdout is None:  # run by pythonw.exe, for example at Windows startup
        log = os.path.join(os.path.dirname(os.path.abspath(__file__)), "companion.log")
        sys.stdout = sys.stderr = open(log, "w", encoding="utf-8", errors="replace",
                                       buffering=1)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
