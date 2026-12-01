"""Plays a song on YouTube and recognises it again in what Windows reports.

python youtube.py "blinding lights"     show which video would be played
"""
import asyncio
import os
import re
import sys
import webbrowser

SEARCH_COUNT = 8
AD_MARGIN = 5  # seconds; a different length under the song's title is an advert
# versions that are only picked when you ask for them
OTHER_VERSIONS = ("live", "cover", "remix", "karaoke", "instrumental", "acoustic",
                  "sped up", "slowed", "nightcore", "reverb", "8d", "reaction",
                  "tutorial", "1 hour", "10 hours", "loop")
# words in a video title that are not part of the song's name
EXTRAS = re.compile(
    r"official|video|audio|lyric|visuali[sz]er|remaster|\bhd\b|\bhq\b|\b4k\b|"
    r"\bmv\b|explicit|color coded", re.I)

# the video asked for last; only this one gets lyrics on the screen
wanted = None


def plain(text):
    return " ".join(re.sub(r"[^\w]+", " ", text.lower()).split())


def has_phrase(text, phrase):
    return f" {phrase} " in f" {plain(text)} "


def points(entry, rank, query):
    """How good a search result is for singing along. Higher is better."""
    title = entry.get("title") or ""
    channel = entry.get("channel") or entry.get("uploader") or ""
    total = 10.0 - rank  # YouTube's own order matters most
    for version in OTHER_VERSIONS:
        if has_phrase(title, version) and not has_phrase(query, version):
            total -= 20
    if re.search(r"official audio", title, re.I) or channel.endswith(" - Topic"):
        total += 6  # same length as the real song, so the lyrics fit
    elif re.search(r"lyric", title, re.I):
        total += 2
    elif re.search(r"official (music )?video", title, re.I):
        total -= 1  # often has an intro, which puts the lyrics out
    duration = entry.get("duration") or 0
    if not 60 <= duration <= 600:
        total -= 15
    # a popular upload is less likely to be a copy or something else
    total += min(len(str(int(entry.get("view_count") or 0))), 10) * 0.4
    asked = plain(query).split()
    found = plain(f"{title} {channel}").split()
    if asked:
        total += 8 * sum(word in found for word in asked) / len(asked)
    return total


def best_video(entries, query):
    usable = [(points(e, rank, query), -rank, e) for rank, e in enumerate(entries)
              if e and e.get("id") and e.get("title")]
    return max(usable, key=lambda item: item[:2])[2] if usable else None


def search(query):
    """The best video for a spoken song name, or None."""
    import yt_dlp
    options = {"quiet": True, "no_warnings": True, "extract_flat": True,
               "skip_download": True, "socket_timeout": 15}
    with yt_dlp.YoutubeDL(options) as tool:  # only searches, downloads nothing
        result = tool.extract_info(
            f"ytsearch{SEARCH_COUNT}:{query} official audio", download=False)
    return best_video(result.get("entries") or [], query)


def song_names(video_title, channel):
    """("The Weeknd - Blinding Lights (Official Audio)", ...) -> title, artist."""
    def trim(match):
        return "" if EXTRAS.search(match[0]) else match[0]

    title = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", trim, video_title)
    title = title.split(" | ")[0]
    artist = re.sub(r"( - Topic|VEVO| Official)$", "", channel or "").strip()
    parts = re.split(r"\s+[-–—]\s+", title, maxsplit=1)
    # a "- Topic" channel already names the artist, and its titles are just the song
    if len(parts) == 2 and not (channel or "").endswith(" - Topic"):
        first, second = parts
        if EXTRAS.search(second):  # "Song - Official Audio"
            title = first
        elif artist and plain(second) == plain(artist):  # "Song - Artist"
            title = first
        else:
            artist, title = first, second
    title = re.sub(r"\s+(ft|feat)\.? .*$", "", title, flags=re.I)
    return " ".join(title.split()).strip(' "'), " ".join(artist.split())


def same_video(session_title):
    """Is this the title of the video that was asked for?"""
    if not wanted or not session_title:
        return False
    return plain(session_title) == plain(wanted["video_title"])


def is_advert(duration):
    expected = wanted["duration"] if wanted else 0
    return bool(duration and expected and abs(duration - expected) > AD_MARGIN)


async def find_session(manager):
    """The browser's media session while it has our video, else None."""
    if wanted is None:
        return None
    for session in manager.get_sessions():
        if "spotify" in session.source_app_user_model_id.lower():
            continue
        try:
            media = await session.try_get_media_properties_async()
        except OSError:
            continue  # the tab was closed just now
        if same_video(media.title):
            return session
    return None


async def pause_everything():
    """So a new song doesn't play on top of the old one."""
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as MediaManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus)
    manager = await MediaManager.request_async()
    ours = await find_session(manager)
    ids = [ours.source_app_user_model_id] if ours else []
    for session in manager.get_sessions():
        name = session.source_app_user_model_id
        if "spotify" in name.lower() or name in ids:
            if session.get_playback_info().playback_status == PlaybackStatus.PLAYING:
                await session.try_pause_async()


def play(query):
    """-> (worked?, message for the screen)"""
    global wanted
    try:
        video = search(query)
    except Exception as error:  # yt-dlp has its own kinds of errors
        print("YouTube: search failed:", repr(error))
        return False, "YouTube search failed"
    if video is None:
        return False, f"found nothing for {query}"
    channel = video.get("channel") or video.get("uploader") or ""
    title, artist = song_names(video["title"], channel)
    try:
        asyncio.run(pause_everything())
    except OSError as error:
        print("YouTube: couldn't pause the old music:", error)
    wanted = {"video_title": video["title"], "title": title, "artist": artist,
              "duration": float(video.get("duration") or 0)}
    url = "https://www.youtube.com/watch?v=" + video["id"]
    print(f"YouTube: playing {video['title']!r} by {channel!r} -> {url}")
    if os.name == "nt":
        os.startfile(url)  # the default browser
    else:
        webbrowser.open(url)
    return True, f"Playing {title}"


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        for phrase in sys.argv[1:]:
            found = search(phrase)
            if found is None:
                print(f"{phrase!r} -> nothing")
                continue
            by = found.get("channel") or found.get("uploader") or ""
            print(f"{phrase!r} -> {found['title']!r} ({found.get('duration')}s) "
                  f"-> {song_names(found['title'], by)}")
