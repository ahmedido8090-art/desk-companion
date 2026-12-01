"""Voice commands:
  open <app>             (also launch, start, run, play)
  close <app>            (also quit, exit)
  search for <words>     (also google, look up; "... on youtube")
  search spotify for <song>  (shows the results in Spotify)
  next song, previous song, pause, resume      (Spotify or the YouTube song)
  play <song> on youtube
  play <song> on my speaker  (connects the speaker and plays through it)
  switch to speaker, switch back to headphones
  ask gemini <question>      (full answer in Chrome, short one on the screen)
  volume 40, volume up/down, mute, unmute      (the whole PC)
  set <app> volume to 30, turn <app> down, mute <app>

python voice.py --list            show every app that can be opened
python voice.py "open steam"      show what a phrase would open (does nothing)
python voice.py --wav file.wav    transcribe a recording and show the command
"""
import difflib
import json
import os
import re
import subprocess
import sys
import threading
import time
import wave

import numpy as np

import actions
import gemini
import library
import speaker
import volume
import youtube
from actions import FORCE_CLOSE as FORCE

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "apps.json")  # your nicknames and extra apps
LAST_WAV = os.path.join(HERE, "last_command.wav")  # overwritten every time
MODEL = "small.en"  # "base.en" is faster, but gets more names wrong
RATE = 16000
VERBS = ("open up", "open", "launch", "start up", "start", "run", "play")
MIN_SCORE = 0.76  # below this nothing is opened

# what people call games, and mishearings; apps.json nicknames override these
GAME_NICKNAMES = {
    "final": "THE FINALS",
    "finals": "THE FINALS",
    "league": "League of Legends",
    "lol": "League of Legends",
    "val": "VALORANT",
    "valo": "VALORANT",
    "tft": "Teamfight Tactics",
    "team fight tactics": "Teamfight Tactics",
    "cs": "Counter-Strike 2",
    "cs2": "Counter-Strike 2",
    "cs 2": "Counter-Strike 2",
    "cs two": "Counter-Strike 2",
    "counter strike": "Counter-Strike 2",
    "apex": "Apex Legends",
    "arc": "ARC Raiders",
    "l4d2": "Left 4 Dead 2",
    "left for dead 2": "Left 4 Dead 2",
    "bg3": "Baldur's Gate 3",
}

# never opened by voice: uninstallers, manuals, links and the like
JUNK = re.compile(
    r"uninstall|documentation|website|web site|\bhelp\b|manual|release notes|"
    r"what is new|reset preferences|updater|error reporter|\bsample |"
    r"tools for |safe mode|module docs|\bfaqs?\b|support center", re.I)


def read_settings():
    try:
        with open(SETTINGS, encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        print("Can't read apps.json:", error)
        return {}


def start_menu_apps():
    """Everything in the Start menu, including Microsoft Store apps."""
    command = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
               "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
    output = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command], capture_output=True,
        timeout=60, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    apps = {}
    for item in json.loads(output.decode("utf-8-sig") or "[]"):
        name, app_id = item["Name"], item["AppID"]
        if app_id.lower().startswith("http") or re.search(
                r"\.(txt|html?|chm|url|bat|pdf)$", app_id, re.I):
            continue
        if app_id.startswith("steam://"):
            apps[name] = app_id
        else:
            apps[name] = "shell:AppsFolder\\" + app_id
    return apps


def desktop_apps():
    apps = {}
    folders = [os.path.join(os.path.expanduser("~"), "Desktop"),
               os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop"),
               os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop")]
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        for file in os.listdir(folder):
            name, kind = os.path.splitext(file)
            if kind.lower() in (".lnk", ".url"):
                name = re.sub(r"(\.exe|\.bat)?( - Shortcut)?$", "", name)
                apps[name] = os.path.join(folder, file)
    return apps


def installed_games():
    """Steam, Riot and Epic games. These win over shortcuts of the same name."""
    return {g["name"]: g["target"] for g in library.all_games(fresh=True)}


def nickname_list():
    """Built-in short names for games; the ones in apps.json come first."""
    both = dict(GAME_NICKNAMES)
    both.update(read_settings().get("nicknames", {}))
    return {squash(k): v for k, v in both.items()}


def find_apps():
    """Return {name: target}. The same app found twice is listed once."""
    found = {}
    for source in (desktop_apps, start_menu_apps, installed_games):
        try:
            for name, target in source().items():
                if not JUNK.search(name):
                    found[squash(name)] = (name, target)  # later sources win
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print("Couldn't list some apps:", error)
    apps = dict(found.values())
    apps.update(read_settings().get("extra_apps", {}))
    return apps


def words(text):
    text = text.lower().replace("&", " and ").replace("'", "")
    return re.sub(r"[^a-z0-9]+", " ", text).split()


def squash(text):
    return "".join(words(text))


def command_target(heard):
    """'Hey, can you open Steam please.' -> 'steam', or None without a verb."""
    phrase = " ".join(words(heard))
    phrase = re.sub(r"^((hey|ok|okay|please|can you|could you) )+", "", phrase)
    for verb in VERBS:
        if phrase.startswith(verb + " "):
            rest = phrase[len(verb) + 1:]
            rest = re.sub(r"^(the|my|a) ", "", rest)
            rest = re.sub(r"( (please|for me|app|application|game))+$", "", rest)
            return rest or None
    return None


def score(wanted, name):
    """How well the spoken words fit an app name, from 0 to 1."""
    spoken, real = squash(wanted), squash(name)
    if not spoken or not real:
        return 0.0
    if spoken == real:
        return 1.0
    spoken_words, real_words = words(wanted), words(name)
    # "chrome" -> "Google Chrome": every spoken word is a whole word of the name
    if all(word in real_words for word in spoken_words) and len(spoken) >= 3:
        return 0.80 + 0.15 * len(spoken) / len(real)
    # "photo shop" or a slightly misheard name
    alike = difflib.SequenceMatcher(None, spoken, real).ratio()
    if len(spoken) >= 4 and real.startswith(spoken):
        alike = max(alike, 0.77 + 0.15 * len(spoken) / len(real))
    return alike * 0.98


def match_app(wanted, apps):
    """Return (name, score) of the best app, or (None, best score)."""
    nicknames = nickname_list()
    nickname = nicknames.get(squash(wanted))
    if nickname:
        wanted = nickname
    if not apps:
        return None, 0.0
    # on a tie the shorter name wins
    best = max(apps, key=lambda name: (score(wanted, name), -len(name)))
    points = score(wanted, best)
    return (best if points >= MIN_SCORE else None), points


MUSIC = {
    "next": r"(play )?(the )?next( (song|track|one))?|skip( (this|the))?( (song|track|one))?",
    "previous": r"(play )?(the )?(previous|last)( (song|track|one))|previous|"
                r"go back( a (song|track))?",
    "pause": r"(pause|stop)( (the|my))?( (music|song|track|spotify))?",
    "play": r"(resume|unpause|continue)( (the|my))?( (music|song|track|spotify))?|"
            r"play( (the|my|some))?( (music|song))?",
}
POLITE = r"^\W*(?:(?:hey|ok|okay|please|can you|could you)\b\W*)+"


def parse_search(heard):
    """'Open Chrome and search for cats.' -> (query, site, browser) or None."""
    text = re.sub(POLITE, "", heard.strip(), flags=re.I).rstrip(" .!?")
    text = re.sub(r"[ ,]+please$", "", text, flags=re.I)
    browser = site = None
    first = re.match(r"(?:open|launch|start)(?: up)? (.+?)[ ,.]+(?:and |then )+"
                     r"(?=search|google|look up)", text, re.I)
    if first:
        browser = first[1].lower()
        text = text[first.end():]
        if browser in actions.SEARCH_URLS:
            browser, site = None, browser
    found = re.match(r"(search(?: on| in)? (?:youtube|google|spotify)(?: for)?|"
                     r"search(?: up)?(?: for)?|google|look up|youtube search(?: for)?)"
                     r"\b[ ,:.]*(.+)", text, re.I)
    if not found:
        return None
    command, query = found[1].lower(), found[2].strip()
    named = re.search(r"youtube|google|spotify", command)
    if named:
        site = named[0]
    ending = re.search(r"[ ,]+(?:on|in) (youtube|google|spotify)$", query, re.I)
    if ending:
        site, query = ending[1].lower(), query[:ending.start()]
    query = query.strip(' "')
    return (query, site or "google", browser) if query else None


def parse_gemini(heard):
    """'Ask Gemini for a pasta recipe.' -> 'a pasta recipe.', else None."""
    text = re.sub(POLITE, "", heard.strip(), flags=re.I)
    found = re.match(
        r"(?:(?:open|launch)(?: up)? (?:google )?chrome[ ,.]+(?:and |then )+)?"
        r"ask(?:ed)? (?:google )?(?:gemini|gemeni|jemini|jiminy)\b[ ,:.]*"
        r"(?:(?:for|about|to)\b[ ,:]*)?(.+)", text, re.I)
    return found[1].strip(' "') or None if found else None


def parse_youtube(heard):
    """'Play Blinding Lights on my speaker.' -> ('Blinding Lights', True), else None.

    The second value says whether the speaker was asked for.
    """
    text = re.sub(POLITE, "", heard.strip(), flags=re.I).rstrip(" .!?")
    text = re.sub(r"[ ,]+(please|for me)$", "", text, flags=re.I)
    found = re.match(
        r"(?:play|put on)\b[ ,:]*(?:me )?(.+?)[ ,.]+(?:on|in|from|through|to) "
        r"(?:(?:my|the) )?((?:bluetooth )?speakers?|you ?tube)$", text, re.I)
    if not found:
        return None
    # "play X on youtube on my speaker" names both
    song = re.sub(r"[ ,.]+(?:on|from) you ?tube$", "", found[1], flags=re.I)
    song = song.strip(' ,"')
    return (song, "speaker" in found[2].lower()) if song else None


def parse_output(phrase):
    """'switch back to headphones' -> 'back', 'switch to speaker' -> 'speaker'."""
    if re.fullmatch(
            r"(?:(?:switch|go|change|move|swap)(?: (?:the )?(?:sound|audio))?"
            r"(?: back)? (?:to|on) (?:(?:my|the) )?(?:head ?phones?|headset)|"
            r"(?:switch|go|change|swap) back)", phrase):
        return "back"
    if re.fullmatch(
            r"(?:switch|go|change|move|swap|connect)(?: (?:the )?(?:sound|audio))?"
            r"(?: back)?(?: (?:to|on))? (?:(?:my|the) )?(?:bluetooth )?speakers?",
            phrase):
        return "speaker"
    return None


def play_song(song, on_speaker):
    """'play <song> on my speaker / on youtube' -> screen message."""
    if on_speaker:
        worked, message = speaker.use_speaker()
        if not worked:
            return worked, message
    # "play music on my speaker" names no song: carry on with what was on
    if re.fullmatch(r"(?:(?:the|my|some) )?(?:music|song|it|this)",
                    " ".join(words(song))):
        return actions.music("play")
    return youtube.play(song)


def parse_command(heard):
    """-> ("youtube", song), ("gemini", question), ("music", action),
    ("search", (query, site, browser)), ("close", name), ("open", name) or None."""
    question = parse_gemini(heard)
    if question:
        return "gemini", question
    phrase = " ".join(words(heard))
    phrase = re.sub(r"^((hey|ok|okay|please|can you|could you) )+", "", phrase)
    phrase = re.sub(r"( please)+$", "", phrase)
    for action, pattern in MUSIC.items():
        if re.fullmatch(pattern, phrase):
            return "music", action
    output = parse_output(phrase)
    if output:
        return "output", output
    song = parse_youtube(heard)
    if song:
        return "youtube", song
    search = parse_search(heard)
    if search:
        return "search", search
    sound = volume.parse_volume(phrase)
    if sound:
        return "volume", sound
    closing = re.fullmatch(r"(?:close|quit|exit|shut down) (?:(?:the|my) )?(.+?)"
                           r"(?: (?:app|application|game|for me))*", phrase)
    if closing:
        return "close", closing[1]
    wanted = command_target(heard)
    return ("open", wanted) if wanted else None


def close_score(wanted, name):
    """Stricter than score(): closing the wrong app is worse than not closing."""
    spoken, real = squash(wanted), squash(name)
    if not spoken or not real:
        return 0.0
    if spoken == real:
        return 1.0
    if len(spoken) >= 4 and all(word in words(name) for word in words(wanted)):
        return 0.9
    return difflib.SequenceMatcher(None, spoken, real).ratio()


def find_windows(names, windows):
    """The windows of the one running app that fits any of `names` best."""
    ranked = []
    for window in windows:
        _, title, exe, path = window
        points = 0.0
        game = library.game_for(path)
        if game and squash(game) in [squash(name) for name in names]:
            points = 0.98
        # titles must match exactly: a web page about Steam is not Steam
        for part in (title, re.split(r" [-–—] ", title)[-1]):
            if squash(part) in [squash(name) for name in names]:
                points = max(points, 0.97)
        if exe not in ("applicationframehost.exe", ""):
            description = actions.file_description(path) if path else ""
            for known in (os.path.splitext(exe)[0], description):
                for name in names:
                    points = max(points, close_score(name, known))
        ranked.append((points, window))
    best = max(ranked, key=lambda item: item[0], default=(0.0, None))
    if best[0] < 0.85:
        return []
    exe = best[1][2]
    if exe in ("applicationframehost.exe", "explorer.exe", ""):
        return [w for points, w in ranked if points >= 0.85 and w[2] == exe]
    return [w for _, w in ranked if w[2] == exe]  # all windows of that program


def close_app(wanted, apps):
    """-> (worked?, message for the screen)"""
    installed, _ = match_app(wanted, apps)
    nicknames = nickname_list()
    names = [n for n in (wanted, installed, nicknames.get(squash(wanted))) if n]
    label = installed or wanted
    if squash(label) in ("fileexplorer", "files"):
        names.append("explorer")  # what Windows calls the program
    force = FORCE | {n.lower() for n in read_settings().get("force_close", [])}
    running = actions.running_programs()

    # Steam and some others keep running without a window
    if squash(label) == "steam":
        if "steam.exe" not in running:
            return False, "Steam isn't open"
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Valve\Steam") as key:
                steam = winreg.QueryValueEx(key, "SteamExe")[0]
            subprocess.Popen([os.path.normpath(steam), "-shutdown"])
        except OSError as error:
            print("Voice: couldn't close Steam:", error)
            return False, "couldn't close Steam"
        return True, "Closing Steam"
    for exe in sorted(force & running - actions.NEVER_END):
        if max(close_score(n, os.path.splitext(exe)[0]) for n in names) >= 0.85:
            print("Voice: ending", exe)
            done = actions.end_program(exe)
            return done, f"Closed {label}" if done else f"couldn't close {label}"

    windows = find_windows(names, actions.open_windows())
    if not windows:
        return False, f"{label} isn't open"
    for handle, title, exe, _ in windows:
        print(f"Voice: closing window of {exe}: {title}")
    sent = [actions.post_close(window[0]) for window in windows]
    if not all(sent):  # for example an app running as administrator
        return False, f"couldn't close {label}"
    return True, f"Closing {label}"


def set_volume(command, apps):
    """-> (screen message kind, text)"""
    target, action, amount = command
    if amount is not None and not 0 <= amount <= 100:
        return False, "volume goes from 0 to 100"
    if target is None:
        return volume.change_main(action, amount)
    if target in ("mic", "microphone"):
        return False, "I can't change the mic"
    installed, _ = match_app(target, apps)
    nicknames = nickname_list()
    names = [n for n in (target, installed, nicknames.get(squash(target))) if n]
    label = installed or target.title()
    chosen = volume.pick_sessions(names, volume.audio_sessions(), close_score,
                                  squash, actions.open_windows())
    if not chosen:
        return False, f"no sound from {label} yet"
    print(f"Voice: volume of {chosen[0][1]} ({len(chosen)} slider(s))")
    return volume.change_app(label, chosen, action, amount)


def launch(target):
    if target.startswith("riot:"):
        library.launch_riot(target[len("riot:"):])
    elif target.startswith("shell:"):
        subprocess.Popen(["explorer.exe", target])
    else:
        os.startfile(target)


LONG_ANSWER = 2  # the screen shows this kind full size and for longer
typing_lock = threading.Lock()  # one question at a time gets typed


def ask_gemini(question):
    """The full answer opens in Chrome, a short one goes to the little screen."""
    in_chrome = []

    def open_in_chrome():
        with typing_lock:
            try:
                in_chrome.append(actions.ask_gemini(question))
            except OSError as error:
                print("Voice: Chrome failed:", error)
                in_chrome.append((False, "couldn't ask in Chrome"))
            print("Voice: Chrome:", in_chrome[0][1])

    browser = threading.Thread(target=open_in_chrome, daemon=True)
    browser.start()
    worked, answer = gemini.short_answer(question)
    if worked:  # shown right away, Chrome carries on by itself
        print("Voice: short answer:", answer)
        return LONG_ANSWER, answer
    print("Voice: no short answer:", answer)
    browser.join(timeout=30)
    if in_chrome and not in_chrome[0][0]:
        return in_chrome[0]
    return False, answer


def save_wav(path, pcm):
    with wave.open(path, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(pcm)


def prepare_audio(pcm):
    """16-bit PCM bytes -> centred, normalised floats for the recogniser."""
    audio = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
    if audio.size == 0:
        return audio, 0.0
    audio -= audio.mean()
    loud = float(np.percentile(np.abs(audio), 99.5))
    audio /= 32768.0
    if loud > 0:
        audio *= min(0.7 / (loud / 32768.0), 40.0)  # quiet voice -> louder
    return np.clip(audio, -1.0, 1.0), loud


class Voice:
    def __init__(self):
        self.model = None
        self.apps = {}
        self.listed_at = 0.0

    def load(self):
        if self.model is None:
            from faster_whisper import WhisperModel
            try:  # no internet needed once the model has been downloaded
                self.model = WhisperModel(MODEL, device="cpu", compute_type="int8",
                                          local_files_only=True)
            except (OSError, ValueError, RuntimeError):
                self.model = WhisperModel(MODEL, device="cpu", compute_type="int8")
        self.refresh()

    def refresh(self, now=False):
        # now and then, so newly installed apps are picked up
        if now or not self.apps or time.time() - self.listed_at > 300:
            self.apps = find_apps()
            self.listed_at = time.time()
            print(f"Voice: {len(self.apps)} apps known")

    def hint(self):
        """Names the recogniser should expect (it only has room for a few)."""
        settings = read_settings()
        names = list(settings.get("nicknames", {})) + list(settings.get("extra_apps", {}))
        # the games played most recently; not the desktop toys
        recent = sorted(library.all_games(), key=lambda g: -g["played"])
        games = list(dict.fromkeys(
            g["name"] for g in recent
            if not re.search(r"wallpaper|bongo|task bar", g["name"], re.I)))
        games = list(dict.fromkeys(
            ["THE FINALS", "League of Legends", "VALORANT"] + games))[:12]
        common = ["Steam", "Discord", "Spotify", "Google Chrome", "Opera GX",
                  "VALORANT", "Visual Studio Code", "OBS Studio", "Epic Games",
                  "Riot Client", "Modrinth", "ARC Raiders", "Apex Legends",
                  "Playnite", "Calculator", "Notepad", "Settings", "File Explorer"]
        others = [n for n in dict.fromkeys(names + common) if n not in games]
        return ("Volume up. Set Spotify volume to 30. Mute Discord. "
                "Next song. Pause. Resume. Search for cat videos. "
                "Search Spotify for a song. Ask Gemini a question. Close Discord. "
                "Play Blinding Lights on my speaker. Play a song on YouTube. "
                "Switch back to headphones. Switch to speaker. "
                "Commands like: open " + ", open ".join(others[:16]) + ". "
                "Play " + ", play ".join(reversed(games)) + ".")

    def transcribe(self, audio):
        segments, _ = self.model.transcribe(
            audio, language="en", beam_size=5, vad_filter=True,
            condition_on_previous_text=False, initial_prompt=self.hint())
        return " ".join(s.text for s in segments if s.no_speech_prob < 0.8).strip()

    def handle(self, pcm):
        """Recording -> (opened?, message for the screen)."""
        save_wav(LAST_WAV, pcm)
        audio, loud = prepare_audio(pcm)
        seconds = audio.size / RATE
        if seconds < 0.6:  # a tap: just clears what's on the screen
            print(f"Voice: tap ({seconds:.1f}s)")
            return False, ""
        self.load()
        started = time.time()
        heard = self.transcribe(audio)
        print(f'Voice: {seconds:.1f}s, loudness {loud:.0f}, heard "{heard}" '
              f"({time.time() - started:.1f}s to recognise)")
        if not heard:
            return False, "didn't hear anything"
        command = parse_command(heard)
        if command is None:
            return False, f'say "open ..." (heard: {heard})'
        kind, wanted = command
        if kind == "gemini":
            print(f"Voice: asking Gemini '{wanted}'")
            return ask_gemini(wanted)
        if kind == "youtube":
            print(f"Voice: YouTube song '{wanted[0]}' (speaker: {wanted[1]})")
            return play_song(*wanted)
        if kind == "output":
            print("Voice: sound output:", wanted)
            try:
                if wanted == "speaker":
                    return speaker.use_speaker()
                return speaker.use_previous()
            except Exception as error:  # Windows audio errors come in many kinds
                print("Voice: switching failed:", repr(error))
                return False, "couldn't switch sound"
        if kind == "music":
            print("Voice: music", wanted)
            return actions.music(wanted)
        if kind == "volume":
            print("Voice: volume", wanted)
            try:
                return set_volume(wanted, self.apps)
            except Exception as error:  # Windows audio errors come in many kinds
                print("Voice: volume failed:", repr(error))
                return False, "couldn't change volume"
        if kind == "search":
            query, site, browser = wanted
            print(f"Voice: searching {site} for '{query}' (browser: {browser})")
            actions.web_search(query, site, browser)
            return True, f"Searching: {query}"
        if kind == "close":
            return close_app(wanted, self.apps)
        name, points = match_app(wanted, self.apps)
        if name is None and time.time() - self.listed_at > 10:
            # maybe it was installed a moment ago: look again, then try once more
            print(f"Voice: '{wanted}' not found, rescanning apps")
            self.refresh(now=True)
            name, points = match_app(wanted, self.apps)
        if name is None:
            print(f"Voice: no app close enough to '{wanted}' (best {points:.2f})")
            return False, f"no app called {wanted}"
        print(f"Voice: opening {name} ({points:.2f}) -> {self.apps[name]}")
        try:
            launch(self.apps[name])
        except OSError as error:
            print("Voice: couldn't open it:", error)
            return False, f"couldn't open {name}"
        return True, f"Opening {name}"


def main():
    voice = Voice()
    if sys.argv[1:] == ["--list"]:
        for name, target in sorted(find_apps().items(), key=lambda x: x[0].lower()):
            print(f"{name}  ->  {target}")
    elif len(sys.argv) == 3 and sys.argv[1] == "--wav":
        with wave.open(sys.argv[2], "rb") as file:
            pcm = file.readframes(file.getnframes())
        voice.load()
        heard = voice.transcribe(prepare_audio(pcm)[0])
        print("heard:", heard)
        print("command:", parse_command(heard))
    elif len(sys.argv) > 1:
        apps = find_apps()
        for phrase in sys.argv[1:]:
            command = parse_command(phrase)
            if command and command[0] == "open":
                name, points = match_app(command[1], apps)
                print(f"{phrase!r} -> open {name} ({points:.2f})")
            else:
                print(f"{phrase!r} -> {command}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
