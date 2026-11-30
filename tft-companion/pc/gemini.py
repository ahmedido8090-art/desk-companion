"""A very short answer from the Gemini API, for the companion's little screen.

The key is read from gemini_key.txt next to this file. Keep it private.
"""
import json
import os
import re
import urllib.error
import urllib.request

KEY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gemini_key.txt")
# tried in order, so a busy or retired model doesn't stop the answers
MODELS = ("gemini-flash-lite-latest", "gemini-flash-latest")
URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
MAX_CHARS = 170  # about what fits on the screen
INSTRUCTION = (
    "You answer on a tiny screen. Reply with a direct, quick answer in English, "
    "in at most 25 words and 160 characters. Plain text only: no markdown, "
    "lists, emojis or special symbols. For long requests such as recipes, give "
    "only a brief summary. If it needs live information you don't have, say so.")


def shorten(text):
    text = " ".join(re.sub(r"[*_#`]+", "", text).split())
    if len(text) <= MAX_CHARS:
        return text
    return text[:MAX_CHARS - 3].rsplit(" ", 1)[0] + "..."


def short_answer(question):
    """-> (worked?, answer or what went wrong)"""
    try:
        with open(KEY_FILE, encoding="utf-8-sig") as file:
            key = file.read().strip()
    except OSError:
        key = ""
    if not key:
        return False, "no Gemini key"
    body = json.dumps({
        "system_instruction": {"parts": [{"text": INSTRUCTION}]},
        "contents": [{"role": "user", "parts": [{"text": question}]}],
    }).encode("utf-8")
    problem = "no short answer"
    for model in MODELS:
        request = urllib.request.Request(URL.format(model), data=body, headers={
            "Content-Type": "application/json", "x-goog-api-key": key,
            "User-Agent": "desk-companion/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                result = json.load(response)
            parts = result["candidates"][0]["content"]["parts"]
            text = shorten("".join(p.get("text", "") for p in parts
                                   if not p.get("thought")))
            if text:
                return True, text
        except urllib.error.HTTPError as error:
            print(f"Gemini: {model} answered HTTP {error.code}")
            if error.code in (401, 403):
                return False, "Gemini key was refused"
            problem = ("Gemini limit reached" if error.code == 429
                       else "Gemini API error")
        except (OSError, ValueError, KeyError, IndexError) as error:
            print(f"Gemini: {model} failed: {type(error).__name__}")
            problem = "no answer from Gemini"
    return False, problem
