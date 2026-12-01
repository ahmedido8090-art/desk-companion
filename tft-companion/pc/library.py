"""The games installed on this PC (Steam, Riot, Epic), read from their own files.

Used to open games by voice and to show a game's real name on the screen, even
when its program is called something else (THE FINALS runs as Discovery.exe).

python library.py     lists the games that were found
"""
import json
import os
import re
import subprocess
import time

RIOT_DATA = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Riot Games")
EPIC_MANIFESTS = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                              "Epic", "EpicGamesLauncher", "Data", "Manifests")
RIOT_NAMES = {
    "league_of_legends": "League of Legends",
    "valorant": "VALORANT",
    "teamfighttactics": "Teamfight Tactics",
    "bacon": "Legends of Runeterra",
    "lion": "2XKO",
}
NOT_GAMES = re.compile(r"redistributable|proton|steam linux|steamvr", re.I)
RESCAN_SECONDS = 120  # so newly installed games are picked up


def tidy(name):
    return " ".join(re.sub(r"[™®©]", "", name).split())


def folder_key(path):
    return os.path.normcase(os.path.normpath(path)) + os.sep


def read_text(path):
    with open(path, encoding="utf-8", errors="replace") as file:
        return file.read()


def game(name, target, folder, played=0):
    return {"name": tidy(name), "target": target, "folder": folder_key(folder),
            "played": played}


def steam_games():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam = winreg.QueryValueEx(key, "SteamPath")[0]
        text = read_text(os.path.join(steam, "steamapps", "libraryfolders.vdf"))
    except OSError:
        return []
    games = []
    for library in re.findall(r'"path"\s+"([^"]+)"', text):
        folder = os.path.join(library.replace("\\\\", "\\"), "steamapps")
        if not os.path.isdir(folder):
            continue
        for file in os.listdir(folder):
            if not re.fullmatch(r"appmanifest_\d+\.acf", file):
                continue
            try:
                manifest = read_text(os.path.join(folder, file))
            except OSError:
                continue
            fields = {k.lower(): v for k, v in
                      re.findall(r'"(\w+)"\s+"([^"]*)"', manifest)}
            number, name = fields.get("appid"), fields.get("name")
            if not (number and name and fields.get("installdir")):
                continue
            if NOT_GAMES.search(name):
                continue
            played = fields.get("lastplayed", "0")
            games.append(game(name, "steam://rungameid/" + number,
                              os.path.join(folder, "common", fields["installdir"]),
                              int(played) if played.isdigit() else 0))
    return games


def riot_games():
    games = []
    metadata = os.path.join(RIOT_DATA, "Metadata")
    for product, name in RIOT_NAMES.items():
        settings = os.path.join(metadata, product + ".live",
                                product + ".live.product_settings.yaml")
        try:
            found = re.search(r'^product_install_full_path:\s*"?([^"\r\n]+)',
                              read_text(settings), re.M)
        except OSError:
            continue  # not installed
        if found and os.path.isdir(found[1]):
            games.append(game(name, "riot:" + product, found[1]))
    return games


def epic_games():
    games = []
    try:
        files = os.listdir(EPIC_MANIFESTS)
    except OSError:
        return []
    for file in files:
        if not file.endswith(".item"):
            continue
        try:
            item = json.loads(read_text(os.path.join(EPIC_MANIFESTS, file)))
            name, number = item["DisplayName"], item["AppName"]
            folder = item["InstallLocation"]
        except (OSError, ValueError, KeyError):
            continue
        if os.path.isdir(folder):
            target = f"com.epicgames.launcher://apps/{number}?action=launch&silent=true"
            games.append(game(name, target, folder))
    return games


_games, _listed_at = [], 0.0


def all_games(fresh=False):
    """[{name, target, folder, played}]. A later source wins for the same name."""
    global _games, _listed_at
    if fresh or not _listed_at or time.time() - _listed_at > RESCAN_SECONDS:
        found = []
        for source in (epic_games, steam_games, riot_games):
            try:
                found += source()
            except (OSError, ValueError) as error:
                print("Couldn't list some games:", error)
        _games, _listed_at = found, time.time()
    return _games


def game_for(path):
    """The installed game that the program at `path` belongs to, or None."""
    if not path:
        return None
    program = os.path.normcase(os.path.normpath(path))
    inside = [g for g in all_games() if program.startswith(g["folder"])]
    # the deepest folder is the most exact one
    return max(inside, key=lambda g: len(g["folder"]))["name"] if inside else None


def guess_from_folder(path):
    """For games no launcher lists: the folder name inside a games folder."""
    found = re.search(r"\\(?:steamapps\\common|games|xboxgames|epic games)\\([^\\]+)\\",
                      os.path.normpath(path or ""), re.I)
    if not found or found[1].lower() in ("steamapps", "launcher", "steamworks shared"):
        return None
    name = re.sub(r"\[[^\]]*\]|\([^)]*\)", "", found[1])
    return tidy(name.replace("_", " ")) or None


def riot_client():
    """Path of RiotClientServices.exe, or None."""
    try:
        installs = json.loads(read_text(os.path.join(RIOT_DATA,
                                                     "RiotClientInstalls.json")))
    except (OSError, ValueError):
        return None
    for key in ("rc_default", "rc_live"):
        path = installs.get(key)
        if path and os.path.isfile(path):
            return os.path.normpath(path)
    return None


def launch_riot(product):
    client = riot_client()
    if client is None:
        raise OSError("the Riot Client wasn't found")
    subprocess.Popen([client, "--launch-product=" + product,
                      "--launch-patchline=live"], cwd=os.path.dirname(client))


if __name__ == "__main__":
    for item in sorted(all_games(), key=lambda g: g["name"].lower()):
        print(f'{item["name"]}  ->  {item["target"]}  ({item["folder"]})')
