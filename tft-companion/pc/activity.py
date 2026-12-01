"""Works out what to write on the idle screen for the app in focus.

The first word matters: reactionFor() in companion.ino picks the capybara's
animation from it ("playing" -> headset and controller, "coding" -> laptop...).

python activity.py        prints what the screen would say, as you switch windows
"""
import ctypes
import os
import re
import time
from ctypes import wintypes

import actions
import library

MAX_ACTIVITY = 25  # characters that fit on the screen in the small font

# What to show for each program. Keys are .exe names in lowercase (see Task
# Manager -> Details). You can add your own in apps.json under "activities".
ACTIVITIES = {
    # games and game launchers
    "league of legends.exe": "playing League of Legends",
    "leagueclient.exe": "in the League client",
    "leagueclientux.exe": "in the League client",
    "leagueclientuxrender.exe": "in the League client",
    "valorant.exe": "playing VALORANT",
    "valorant-win64-shipping.exe": "playing VALORANT",
    "cs2.exe": "playing CS2",
    "discovery.exe": "playing The Finals",
    "r5apex.exe": "playing Apex Legends",
    "r5apex_dx12.exe": "playing Apex Legends",
    "cod.exe": "playing Call of Duty",
    "fortniteclient-win64-shipping.exe": "playing Fortnite",
    "gta5.exe": "playing GTA V",
    "gta5_enhanced.exe": "playing GTA V",
    "rocketleague.exe": "playing Rocket League",
    "javaw.exe": "playing Minecraft",
    "minecraft.windows.exe": "playing Minecraft",
    "robloxplayerbeta.exe": "playing Roblox",
    "fishaogame.exe": "playing Fishao",
    "riotclientservices.exe": "in the Riot Client",
    "riot client.exe": "in the Riot Client",
    "riotclientux.exe": "in the Riot Client",
    "steam.exe": "browsing Steam",
    "steamwebhelper.exe": "browsing Steam",
    "epicgameslauncher.exe": "browsing Epic Games",
    "eadesktop.exe": "browsing the EA app",
    "battle.net.exe": "browsing Battle.net",
    "launcher.exe": "",
    "playnite.desktopapp.exe": "picking a game",
    "xboxpcapp.exe": "browsing Xbox",
    # gaming tools
    "overwolf.exe": "checking game stats",
    "outplayed.exe": "watching game clips",
    "medal.exe": "watching game clips",
    "u.gg.exe": "checking builds",
    "ltk-manager.exe": "modding League",
    "modrinthapp.exe": "modding Minecraft",
    "modrinth app.exe": "modding Minecraft",
    "exitlag.exe": "lowering ping",
    "rawaccel.exe": "tuning the mouse",
    "nvidia app.exe": "tweaking graphics",
    "nvcplui.exe": "tweaking graphics",
    # browsers (the website in front can change this, see SITES)
    "chrome.exe": "browsing Chrome",
    "msedge.exe": "browsing Edge",
    "firefox.exe": "browsing Firefox",
    "brave.exe": "browsing Brave",
    "opera.exe": "browsing Opera GX",
    # chatting and calls
    "discord.exe": "chatting on Discord",
    "discordcanary.exe": "chatting on Discord",
    "whatsapp.exe": "chatting on WhatsApp",
    "whatsapp.root.exe": "chatting on WhatsApp",
    "telegram.exe": "chatting on Telegram",
    "ms-teams.exe": "chatting on Teams",
    "skype.exe": "chatting on Skype",
    "zoom.exe": "in a Zoom meeting",
    "phoneexperiencehost.exe": "checking the phone",
    "outlook.exe": "emailing in Outlook",
    "olk.exe": "emailing in Outlook",
    "hxoutlook.exe": "checking mail",
    # coding
    "code.exe": "coding in VS Code",
    "devenv.exe": "coding in Visual Studio",
    "antigravity.exe": "coding in Antigravity",
    "antigravity ide.exe": "coding in Antigravity",
    "cursor.exe": "coding in Cursor",
    "pycharm64.exe": "coding in PyCharm",
    "idea64.exe": "coding in IntelliJ",
    "arduino ide.exe": "coding in Arduino",
    "pythonw.exe": "coding in Python",
    "python.exe": "coding in Python",
    "git-gui.exe": "coding with Git",
    "windowsterminal.exe": "in the terminal",
    "powershell.exe": "in the terminal",
    "powershell_ise.exe": "coding in PowerShell",
    "cmd.exe": "in the terminal",
    "mintty.exe": "in the terminal",
    # AI
    "claude.exe": "working with Claude",
    "chatgpt.exe": "working with ChatGPT",
    "lm studio.exe": "working with local AI",
    # work and study
    "winword.exe": "writing in Word",
    "excel.exe": "working in Excel",
    "powerpnt.exe": "making slides",
    "onenote.exe": "taking notes",
    "notepad.exe": "taking notes",
    "notepad++.exe": "taking notes",
    "obsidian.exe": "taking notes",
    "msaccess.exe": "working in Access",
    "mspub.exe": "designing a page",
    "acrobat.exe": "reading a PDF",
    "acrord32.exe": "reading a PDF",
    "yacreader.exe": "reading comics",
    "yacreaderlibrary.exe": "reading comics",
    # making things
    "canva.exe": "designing in Canva",
    "mspaint.exe": "drawing in Paint",
    "paintstudio.view.exe": "drawing in Paint 3D",
    "photoshop.exe": "editing in Photoshop",
    "adobe premiere pro.exe": "editing in Premiere",
    "afterfx.exe": "editing in After Effects",
    "resolve.exe": "editing in Resolve",
    "capcut.exe": "editing in CapCut",
    "clipchamp.exe": "editing in Clipchamp",
    "handbrake.exe": "editing a video",
    "blender.exe": "building in Blender",
    "studio.exe": "building in LEGO",
    "obs64.exe": "recording with OBS",
    "nvidia broadcast.exe": "streaming setup",
    "snippingtool.exe": "taking a screenshot",
    # watching and listening
    "vlc.exe": "watching VLC",
    "microsoft.media.player.exe": "watching a video",
    "video.ui.exe": "watching a movie",
    "stremio.exe": "watching Stremio",
    "netflix.exe": "watching Netflix",
    "harbor.exe": "watching Harbor",
    "spotify.exe": "picking a song",
    "microsoft.photos.exe": "looking at photos",
    "photos.exe": "looking at photos",
    # downloading and looking after the PC
    "neatdm.exe": "downloading files",
    "utweb.exe": "downloading files",
    "utorrent.exe": "downloading files",
    "qbittorrent.exe": "downloading files",
    "winrar.exe": "unzipping files",
    "7zfm.exe": "unzipping files",
    "taskmgr.exe": "checking the PC",
    "systemsettings.exe": "tweaking settings",
    "regedit.exe": "tweaking Windows",
    "mmc.exe": "tweaking Windows",
    "windscribe.exe": "setting up the VPN",
    "cloudflare warp.exe": "setting up the VPN",
    "teamviewer.exe": "remote controlling",
    "mstsc.exe": "remote controlling",
    "calculatorapp.exe": "doing some math",
    # desktop, taskbar, folders: just chill
    "explorer.exe": "",
    "lockapp.exe": "",
    "searchhost.exe": "",
    "startmenuexperiencehost.exe": "",
    "shellexperiencehost.exe": "",
}

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"}

# What to show for a website, found in the browser window's title. The first match
# wins. Only these fixed words are sent to the screen, never the title itself.
SITES = (
    (r"youtube music", "listening to YT Music"),
    (r"- youtube\b", "watching YouTube"),
    (r"\btwitch\b", "watching Twitch"),
    (r"\bnetflix\b", "watching Netflix"),
    (r"\b(prime video|disney\+|crunchyroll|shahid)", "watching a show"),
    (r"\btiktok\b", "watching TikTok"),
    (r"\binstagram\b", "scrolling Instagram"),
    (r"\breddit\b|: r/", "scrolling Reddit"),
    (r"(/ x|\| facebook|\bfacebook)$", "scrolling social media"),
    (r"\bwhatsapp\b", "chatting on WhatsApp"),
    (r"\bdiscord\b", "chatting on Discord"),
    (r"\bgmail\b|- outlook$", "emailing"),
    (r"google meet|^meet [-–]", "in a meeting"),
    (r"google docs", "writing in Docs"),
    (r"google sheets", "working in Sheets"),
    (r"google slides", "making slides"),
    (r"google classroom|\bmoodle\b|\bcoursera\b|khan academy", "studying online"),
    (r"\bgithub\b|stack overflow", "coding online"),
    (r"\b(claude|chatgpt)\b|google gemini|^gemini\b", "asking an AI"),
    (r"\bcanva\b", "designing in Canva"),
    (r"\bfigma\b", "designing in Figma"),
    (r"\b(amazon|noon|aliexpress|ebay)\b", "browsing the shops"),
    (r"\b(u\.gg|op\.gg|porofessor|tracker\.gg)", "checking game stats"),
)

# Windows Store apps all run inside one program, so the window title names them
STORE_APPS = {
    "calculator": "doing some math",
    "settings": "tweaking settings",
    "microsoft store": "browsing the Store",
    "photos": "looking at photos",
    "movies & tv": "watching a movie",
    "media player": "watching a video",
    "mail": "checking mail",
    "calendar": "planning the day",
    "clock": "checking the clock",
    "solitaire & casual games": "playing Solitaire",
    "microsoft to do": "planning the day",
}

# Steam items that aren't played like games
STEAM_TOOLS = {"wallpaper engine": "picking a wallpaper"}

# shorter names for the little screen
SHORT_NAMES = {
    "the finals": "The Finals",
    "the last of us part i": "The Last of Us",
    "counter-strike 2": "CS2",
    "grand theft auto v": "GTA V",
    "sekiro: shadows die twice": "Sekiro",
    "the first berserker khazan": "Khazan",
    "ghost of tsushima dc": "Ghost of Tsushima",
    "tbh: task bar hero": "Task Bar Hero",
    "discoelysium": "Disco Elysium",
    "gtav": "GTA V",
    "gtavenhanced": "GTA V",
}


def fit(text):
    """Cut to the screen's width, between words when possible."""
    if len(text) <= MAX_ACTIVITY:
        return text
    cut = text[:MAX_ACTIVITY + 1].rsplit(" ", 1)[0]
    if len(cut) < MAX_ACTIVITY // 2 or len(cut) > MAX_ACTIVITY:
        cut = text[:MAX_ACTIVITY]
    return cut.rstrip(" :-,")


def playing(name):
    if name.lower() in STEAM_TOOLS:
        return STEAM_TOOLS[name.lower()]
    if name.lower() in SHORT_NAMES:
        name = SHORT_NAMES[name.lower()]
    elif name.isupper() and " " in name:
        name = name.title()  # "ELDEN RING" reads better as "Elden Ring"
    if len("playing " + name) > MAX_ACTIVITY and ":" in name:
        name = name.split(":")[0]  # drop the subtitle
    return "playing " + name


def program_name(path, exe):
    """The program's own name for itself, else the file name."""
    name = actions.file_description(path) if path else ""
    name = library.tidy(re.sub(r"\.exe$", "", name or "", flags=re.I))
    if not name or len("using " + name) > MAX_ACTIVITY:
        name = os.path.splitext(exe)[0]
    return name


def activity_for(path, title="", own=None):
    """What the screen says for the program at `path` with window `title`."""
    exe = os.path.basename(path).lower()
    if not exe:
        return ""
    own = {k.lower(): v for k, v in (own or {}).items()}
    if exe in own:
        return fit(own[exe])
    if exe == "applicationframehost.exe":
        return STORE_APPS.get(title.strip().lower(), "")
    if exe in BROWSERS:
        for pattern, label in SITES:
            if re.search(pattern, title, re.I):
                return fit(label)
    if exe == "javaw.exe" and title and "minecraft" not in title.lower():
        return "using Java"
    # programs inside the Riot folders that have their own wording come first
    if exe in ACTIVITIES and exe not in ("launcher.exe", "studio.exe"):
        return fit(ACTIVITIES[exe])
    name = library.game_for(path) or library.guess_from_folder(path)
    if name:
        return fit(playing(name))
    if exe in ACTIVITIES:
        return fit(ACTIVITIES[exe])
    return fit("using " + program_name(path, os.path.basename(path)))


def focused_window():
    """(program path, window title) of the window in focus, "" if unknown."""
    user32 = ctypes.WinDLL("user32")
    kernel32 = ctypes.WinDLL("kernel32")
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    window = user32.GetForegroundWindow()
    if not window:
        return "", ""
    title = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(window, title, len(title))
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    process = kernel32.OpenProcess(0x1000, False, pid.value)  # query limited info
    if not process:
        return "", title.value  # for example an app running as administrator
    try:
        path = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(path))
        if not kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)):
            return "", title.value
        return path.value, title.value
    finally:
        kernel32.CloseHandle(process)


if __name__ == "__main__":
    last = None
    while True:
        window_path, window_title = focused_window()
        now = (os.path.basename(window_path), activity_for(window_path, window_title))
        if now != last:
            print(f"{now[0] or '?'} -> {now[1]!r}")
            last = now
        time.sleep(0.5)
