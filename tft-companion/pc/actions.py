"""What voice commands can do besides opening apps: close them, search, music."""
import asyncio
import csv
import ctypes
import io
import os
import subprocess
import time
import urllib.parse
import webbrowser
from ctypes import wintypes

import youtube

SEARCH_URLS = {
    "google": "https://www.google.com/search?q=",
    "youtube": "https://www.youtube.com/results?search_query=",
    "spotify": "spotify:search:",  # opens in the Spotify app
}
BROWSERS = {  # spoken name -> .exe registered in Windows
    "chrome": "chrome.exe", "google chrome": "chrome.exe",
    "edge": "msedge.exe", "microsoft edge": "msedge.exe",
    "firefox": "firefox.exe", "brave": "brave.exe",
    "opera": "opera.exe", "opera gx": "opera.exe",
}
# These hide in the tray when their window is closed, so they are ended instead.
# Add to "force_close" in apps.json only apps that can't lose unsaved work.
FORCE_CLOSE = {"discord.exe", "spotify.exe"}
NEVER_END = {"explorer.exe", "applicationframehost.exe", "python.exe",
             "pythonw.exe"}
WM_CLOSE = 0x0010


# ---- web search ----

def browser_path(exe):
    import winreg
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, "SOFTWARE\\Microsoft\\Windows\\CurrentVersion"
                                      "\\App Paths\\" + exe) as key:
                path = winreg.QueryValueEx(key, "")[0].strip('"')
            if os.path.isfile(path):
                return path
        except OSError:
            pass
    return None


def search_url(query, site):
    if site == "spotify":  # it wants %20 for spaces, not +
        return SEARCH_URLS[site] + urllib.parse.quote(query, safe="")
    return SEARCH_URLS[site] + urllib.parse.quote_plus(query)


def web_search(query, site="google", browser=None):
    """Return False if the asked-for browser wasn't found (default one used)."""
    url = search_url(query, site)
    path = browser_path(BROWSERS[browser]) if browser in BROWSERS else None
    if site == "spotify":
        os.startfile(url)  # starts Spotify if it isn't running
        return True
    if path:
        subprocess.Popen([path, url])
    else:
        webbrowser.open(url)
    return browser is None or path is not None


# ---- asking Gemini ----

GEMINI_URL = "https://gemini.google.com/app"
GEMINI_SETTLE = 3.5  # seconds for the page to be ready; raise it on slow internet


class KeyboardInput(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("extra", ctypes.c_size_t)]


class MouseInput(ctypes.Structure):  # unused, but it sets the size Windows expects
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class InputUnion(ctypes.Union):
    _fields_ = [("key", KeyboardInput), ("mouse", MouseInput)]


class Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", InputUnion)]


def send_keys(keys):
    """keys: (virtual key, character code, flags). Sent as one uninterrupted batch."""
    events = (Input * (2 * len(keys)))()
    for number, (vk, scan, flags) in enumerate(keys):
        for up in (0, 1):
            event = events[2 * number + up]
            event.type = 1  # keyboard
            event.union.key = KeyboardInput(vk, scan, flags | (2 if up else 0), 0, 0)
    return ctypes.WinDLL("user32").SendInput(
        len(events), events, ctypes.sizeof(Input)) == len(events)


def type_text(text):
    data = text.encode("utf-16-le")
    return send_keys([(0, int.from_bytes(data[i:i + 2], "little"), 4)  # 4 = unicode
                      for i in range(0, len(data), 2)])


def press_enter():
    return send_keys([(0x0D, 0, 0)])


def front_window():
    """(title, exe name) of the window that would receive typing."""
    user32 = ctypes.WinDLL("user32")
    user32.GetForegroundWindow.restype = wintypes.HWND
    handle = user32.GetForegroundWindow()
    for window in open_windows():
        if window[0] == handle:
            return window[1], window[2]
    return "", ""


def gemini_in_front():
    title, exe = front_window()
    return exe == "chrome.exe" and "gemini" in title.lower()


def ask_gemini(question):
    """-> (worked?, message for the screen)"""
    chrome = browser_path("chrome.exe")
    if not chrome:
        return False, "Chrome not found"
    subprocess.Popen([chrome, "--new-window", GEMINI_URL])
    deadline = time.time() + 20
    time.sleep(1)
    while not gemini_in_front():
        if time.time() > deadline:
            return False, "Gemini didn't come to the front"
        time.sleep(0.3)
    time.sleep(GEMINI_SETTLE)
    # checked again right before typing and before sending
    if not gemini_in_front() or not type_text(question):
        return False, "didn't type: Gemini not in front"
    time.sleep(0.4)
    if not gemini_in_front() or not press_enter():
        return False, "press Enter in Gemini yourself"
    return True, "Asked Gemini"


# ---- music ----

async def media_control(action):
    """-> (player's name, worked?) or None when there is nothing to control."""
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as MediaManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus)
    manager = await MediaManager.request_async()
    players = []  # the YouTube song asked for comes before Spotify
    video = await youtube.find_session(manager)
    if video:
        players.append(("YouTube", video))
    players += [("Spotify", s) for s in manager.get_sessions()
                if "spotify" in s.source_app_user_model_id.lower()]
    if not players:
        return None
    # whichever is making sound right now wins
    name, session = next(
        (p for p in players
         if p[1].get_playback_info().playback_status == PlaybackStatus.PLAYING),
        players[0])
    method = {"next": session.try_skip_next_async,
              "previous": session.try_skip_previous_async,
              "pause": session.try_pause_async,
              "play": session.try_play_async}[action]
    return name, bool(await method())


def music(action):
    """-> (worked?, message for the screen)"""
    result = asyncio.run(media_control(action))
    if result is None:
        return False, "no music is open"
    name, worked = result
    if not worked:
        return False, f"{name} said no"
    return True, {"next": "Next song", "previous": "Previous song",
                  "pause": "Music paused", "play": "Playing music"}[action]


# ---- closing apps ----

def file_description(path):
    """The friendly name stored in an .exe, e.g. "Google Chrome"."""
    version = ctypes.WinDLL("version")
    size = version.GetFileVersionInfoSizeW(path, None)
    if not size:
        return ""
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(path, 0, size, data):
        return ""
    value, length = ctypes.c_void_p(), wintypes.UINT()
    if not version.VerQueryValueW(data, "\\VarFileInfo\\Translation",
                                  ctypes.byref(value), ctypes.byref(length)):
        return ""
    if length.value < 4:
        return ""
    language, codepage = ctypes.cast(value, ctypes.POINTER(wintypes.WORD))[0:2]
    key = f"\\StringFileInfo\\{language:04x}{codepage:04x}\\FileDescription"
    if not version.VerQueryValueW(data, key, ctypes.byref(value),
                                  ctypes.byref(length)) or not length.value:
        return ""
    return ctypes.wstring_at(value, length.value).rstrip("\0")


def open_windows():
    """Every visible window with a title: (handle, title, exe name, exe path)."""
    user32 = ctypes.WinDLL("user32")
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    for name in ("IsWindowVisible", "GetWindowTextLengthW"):
        getattr(user32, name).argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    found = []

    def visit(handle, _):
        length = user32.GetWindowTextLengthW(handle)
        if not user32.IsWindowVisible(handle) or not length:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, title, length + 1)
        kind = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(handle, kind, 256)
        if kind.value in ("Progman", "WorkerW", "Shell_TrayWnd"):
            return True  # the desktop and taskbar: closing these asks to shut down
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        if pid.value == os.getpid():
            return True
        path = ""
        process = kernel32.OpenProcess(0x1000, False, pid.value)
        if process:
            buffer = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buffer))
            if kernel32.QueryFullProcessImageNameW(process, 0, buffer,
                                                   ctypes.byref(size)):
                path = buffer.value
            kernel32.CloseHandle(process)
        found.append((handle, title.value, os.path.basename(path).lower(), path))
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return found


def running_programs():
    output = subprocess.run(
        ["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
        errors="replace", timeout=20, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return {row[0].lower() for row in csv.reader(io.StringIO(output)) if row}


def post_close(handle):
    user32 = ctypes.WinDLL("user32")
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM]
    return bool(user32.PostMessageW(handle, WM_CLOSE, 0, 0))


def end_program(exe):
    return subprocess.run(
        ["taskkill", "/f", "/im", exe], capture_output=True, timeout=20,
        creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0
