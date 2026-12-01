"""Volume by voice: the PC's main volume, or one app's slider in the Volume Mixer.

parse_volume(phrase) -> (target, action, amount) or None
    target  None for the main volume, else the spoken app name
    action  "set", "up", "down", "mute" or "unmute"
change_volume(...) -> (kind, text) for the companion's screen
"""
import os
import re
import sys

import actions

STEP = 10  # percent, for "volume up" and "volume down"
VOLUME_BAR = 3  # screen message kind: text is "<percent> <label>"
# words that mean the whole PC rather than one app
MAIN = {"", "pc", "computer", "master", "main", "system", "windows", "everything",
        "all", "speakers", "speaker"}
UP = r"(?:up|louder)"
DOWN = r"(?:down|quieter)"
ONES = ("zero one two three four five six seven eight nine ten eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()


def digits(phrase):
    """'volume twenty five' -> 'volume 25'"""
    phrase = re.sub(r"\b(?:a|one) hundred\b|\bhundred\b", "100", phrase)
    phrase = re.sub(
        r"\b(%s)(?: (%s))?\b" % ("|".join(TENS), "|".join(ONES[1:10])),
        lambda m: str(20 + 10 * TENS.index(m[1]) + (ONES.index(m[2]) if m[2] else 0)),
        phrase)
    return re.sub(r"\b(?:to|at|by|volume) (%s)\b" % "|".join(ONES),
                  lambda m: f"{m[0].split()[0]} {ONES.index(m[1])}", phrase)


def target_of(*parts):
    """The app named in the leftover words, or None for the main volume."""
    text = " ".join(part for part in parts if part)
    text = re.sub(r"\b(volume|sound|audio|it|of|on|for|in)\b", " ", text)
    text = " ".join(text.split())
    return None if text in MAIN else text


def parse_volume(phrase):
    """`phrase` is lower case words without punctuation."""
    text = re.sub(r"\b(percent|the|my|please)\b", " ", digits(phrase))
    text = " ".join(text.split())
    # never mistake other commands for volume ones
    if re.match(r"(open|launch|start|close|quit|exit|play|search|google)\b", text):
        return None

    found = re.fullmatch(r"(un ?mute|mute)(?: (.+))?", text)
    if found:
        action = "mute" if found[1] == "mute" else "unmute"
        return target_of(found[2]), action, None

    found = re.fullmatch(r"(?:max|maximum|full) volume(?: (?:on|for) (.+))?", text)
    if found:
        return target_of(found[1]), "set", 100

    # "set volume to 50", "volume 50", "spotify volume 30", "volume of chrome to 20"
    found = re.fullmatch(
        r"(?:(?:set|change|turn|put|increase|raise|lower|decrease|reduce) )?"
        r"(?:(.+?) )?(?:volume|sound)(?: (?:of|on|for|in) (.+?))?"
        r"(?: (?:to|at))? (\d+|max|maximum|full|half)", text)
    if not found:  # "set spotify to 30"
        found = re.fullmatch(
            r"(?:set|change|put|turn) (.+?)() (?:to|at) (\d+|max|maximum|full|half)",
            text)
    if found and not re.search(r"\b(up|down)$", found[1] or ""):
        words = {"max": 100, "maximum": 100, "full": 100, "half": 50}
        level = words.get(found[3])
        return (target_of(found[1], found[2]), "set",
                int(found[3]) if level is None else level)

    by = r"(?: by (\d+)| (\d+))?"
    patterns = [  # (pattern, group with the direction, groups naming the app)
        (rf"turn (up|down) ?(.*?){by}", 1, (2,)),             # turn up discord
        (rf"turn (?:(.+?) )?(up|down){by}", 2, (1,)),         # turn discord down
        (rf"(?:(.+?) )?(?:volume|sound) (up|down){by}", 2, (1,)),  # chrome volume up
        (rf"volume (up|down) (?:on|for) (.+?){by}", 1, (2,)),
        (rf"(increase|raise|lower|decrease|reduce) (.*?(?:volume|sound).*?){by}",
         1, (2,)),
    ]
    for pattern, direction, names in patterns:
        found = re.fullmatch(pattern, text)
        if found:
            up = found[direction] in ("up", "increase", "raise")
            amount = found[found.lastindex] if found.lastindex else None
            step = int(amount) if amount and amount.isdigit() else STEP
            return (target_of(*(found[n] for n in names)),
                    "up" if up else "down", step)

    found = re.fullmatch(rf"(?:make it )?({UP}|{DOWN})", text)
    if found and found[1] in ("louder", "quieter"):
        return None, "up" if found[1] == "louder" else "down", STEP
    return None


def start_com():
    """Windows audio needs this once on every thread that uses it.

    It must be the "multithreaded" mode. comtypes picks the other one by default,
    and in that mode Windows never answers our requests about the playing song,
    so the companion freezes.
    """
    if not hasattr(sys, "coinit_flags"):
        sys.coinit_flags = 0  # multithreaded; read when comtypes is first imported
    import comtypes
    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError:
        pass  # this thread was already started in another mode


def main_volume():
    start_com()
    from pycaw.pycaw import AudioUtilities
    return AudioUtilities.GetSpeakers().EndpointVolume


def audio_sessions():
    """[(process id, exe name, exe path, slider)] on every active output."""
    start_com()
    import comtypes
    import psutil
    from pycaw.pycaw import (AudioUtilities, IAudioSessionControl2,
                             IAudioSessionManager2, ISimpleAudioVolume)
    outputs = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(0, 1)
    found = []
    for number in range(outputs.GetCount()):
        try:
            manager = outputs.Item(number).Activate(
                IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None
            ).QueryInterface(IAudioSessionManager2)
            sessions = manager.GetSessionEnumerator()
            for index in range(sessions.GetCount()):
                control = sessions.GetSession(index).QueryInterface(
                    IAudioSessionControl2)
                pid = control.GetProcessId()
                if not pid:
                    continue  # Windows system sounds
                try:
                    process = psutil.Process(pid)
                    exe = process.name().lower()
                except psutil.Error:
                    continue
                try:
                    path = process.exe()
                except psutil.Error:
                    path = ""
                found.append((pid, exe, path,
                              control.QueryInterface(ISimpleAudioVolume)))
        except (OSError, comtypes.COMError) as error:
            print("Volume: skipped an output:", error)
    return found


def pick_sessions(names, sessions, score, squash, windows=()):
    """All sliders of the one app that fits any of `names` best."""
    ranked = {}
    for _, exe, path, _ in sessions:
        if exe in ranked:
            continue
        known = [os.path.splitext(exe)[0]]
        if path:
            known.append(actions.file_description(path))
        points = max(score(name, k) for name in names for k in known)
        # games often have odd file names, but their window has the real one
        titles = [squash(w[1]) for w in windows if w[2] == exe]
        if any(squash(name) in titles for name in names):
            points = max(points, 0.97)
        ranked[exe] = points
    best = max(ranked, key=ranked.get, default=None)
    if best is None or ranked[best] < 0.85:
        return []
    return [s for s in sessions if s[1] == best]


def new_level(current, action, amount):
    """Percent after the change."""
    if action == "set":
        return amount
    return max(0, min(100, current + (amount if action == "up" else -amount)))


def result(label, level, muted):
    text = f"{label} muted" if muted else f"{label}: {level}%"
    return VOLUME_BAR, f"{0 if muted else level} {text}"


def change_main(action, amount):
    control = main_volume()
    if action in ("mute", "unmute"):
        control.SetMute(action == "mute", None)
    else:
        current = round(control.GetMasterVolumeLevelScalar() * 100)
        control.SetMasterVolumeLevelScalar(
            new_level(current, action, amount) / 100, None)
        if action != "down":
            control.SetMute(0, None)  # asking for louder should be heard
    return result("Volume", round(control.GetMasterVolumeLevelScalar() * 100),
                  bool(control.GetMute()))


def change_app(label, chosen, action, amount):
    sliders = [s[3] for s in chosen]
    if action in ("mute", "unmute"):
        for slider in sliders:
            slider.SetMute(action == "mute", None)
    else:
        current = round(max(s.GetMasterVolume() for s in sliders) * 100)
        level = new_level(current, action, amount) / 100
        for slider in sliders:
            slider.SetMasterVolume(level, None)
            if action != "down":
                slider.SetMute(0, None)
    return result(label, round(max(s.GetMasterVolume() for s in sliders) * 100),
                  all(s.GetMute() for s in sliders))
