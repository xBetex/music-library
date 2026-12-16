"""Choose the right YouTube video for a track instead of trusting the first search hit.

`rank_candidates` and `good_ones` are pure (testable offline); `find_urls` does the yt-dlp search.
"""
import re
from collections import Counter

from rapidfuzz import fuzz

from .normalize import fold, norm, only_symbols

# Versions nobody wants unless the song title itself asks for them.
_BAD_PHRASES = ("live", "cover", "slowed", "reverb", "sped up", "speed up", "nightcore", "karaoke", "8d",
                "instrumental", "remix", "reaction", "tutorial", "lesson", "mashup", "bass boosted",
                "full album", "compilation", "playlist", "mix", "1 hour", "10 hours", "loop", "acoustic",
                "ao vivo", "tribute")
MIN_SCORE = 45.0
# Words in a title that say nothing about the recording.
_HARMLESS = Counter({w: 9 for w in ("official", "oficial", "audio", "video", "clipe", "clip", "videoclipe", "music", "hq", "hd",
                                    "4k", "lyrics", "lyric", "letra", "legendado", "legendada", "original", "remaster",
                                    "remastered", "remasterizado", "feat", "ft")})
SAME_LENGTH = 10  # seconds
OTHERS = 3        # videos tried after the best one


def _has_phrase(text, phrase):
    return f" {phrase} " in f" {text} "


def score_candidate(row, entry):
    """Higher is better. `row` has artist/title/duration, `entry` has title/duration/channel."""
    artist, title = norm(row["artist"]), norm(row["title"])
    e_title = norm(entry.get("title") or "")
    channel = norm(entry.get("channel") or entry.get("uploader") or "")
    want = f"{artist} {title}".strip()

    score = float(max(fuzz.token_sort_ratio(want, e_title), fuzz.token_set_ratio(want, e_title) * 0.9))
    if artist and (artist in e_title or artist in channel):
        score += 15
    if (entry.get("channel") or entry.get("uploader") or "").endswith("- Topic"):
        score += 10  # auto-generated artist channels carry the studio recording
    if _has_phrase(e_title, "official audio"):
        score += 5

    if only_symbols(title) and title not in fold(entry.get("title")):
        score -= 40  # norm() has taken the likes of "???" out of the video's title

    wanted_words = f"{artist} {title}"
    for phrase in _BAD_PHRASES:
        if _has_phrase(e_title, phrase) and not _has_phrase(wanted_words, phrase):
            score -= 40

    dur, want_dur = entry.get("duration"), row["duration"]
    if dur:
        if want_dur:
            diff = abs(dur - want_dur)
            if diff <= 3:
                score += 25
            elif diff <= 10:
                score += 10
            else:
                score -= min(60.0, diff)
        else:  # unknown target length: avoid clips and hour-long mixes
            if dur > 600:
                score -= 30
            elif dur < 60:
                score -= 20
    return score


def rank_candidates(row, entries):
    """[(score, entry)] best first."""
    scored = [(score_candidate(row, e), e) for e in entries if e and (e.get("title") or e.get("id"))]
    return sorted(scored, key=lambda x: x[0], reverse=True)


def best_candidate(row, entries, min_score=MIN_SCORE):
    ranked = rank_candidates(row, entries)
    if ranked and ranked[0][0] >= min_score:
        return ranked[0][1]
    return None


def _is_the_song(row, title, entry):
    """Is it called just like the song, by its artist? Anything more in the title may be another recording (a concert, a
    remix, "Sour Sour Times")."""
    artist, its = Counter(norm(row["artist"]).split()), Counter(norm(entry.get("title") or "").split())
    if title - its or its - title - artist - _HARMLESS:
        return False
    channel = norm(entry.get("channel") or entry.get("uploader") or "")
    names = [n for n in (norm(a) for a in re.split(r"[,;&]", row["artist"] or "")) if n]
    return any(f" {n} " in f" {norm(entry.get('title'))} " or n in channel for n in names) or not names and bool(row["duration"])


def good_ones(row, entries):
    """The best match, then others to take when YouTube does not give that one: surely the same song, and of the right length
    (the one most of them have, if the song's is not known)."""
    best = best_candidate(row, entries)
    title = Counter(norm(row["title"]).split())
    same = [e for _, e in rank_candidates(row, entries) if e.get("duration") and _is_the_song(row, title, e)]
    want = row["duration"] or max((e["duration"] for e in same), default=0, key=lambda d: sum(
        abs(d - e["duration"]) <= SAME_LENGTH for e in same))
    others = [e for e in same if e is not best and abs(e["duration"] - want) <= SAME_LENGTH]
    return ([best] if best else []) + others[:OTHERS]


def entry_url(entry):
    url = entry.get("url") or entry.get("webpage_url") or ""
    if url and not url.startswith("http") and entry.get("id"):
        url = f"https://www.youtube.com/watch?v={entry['id']}"
    if not url and entry.get("id"):
        url = f"https://www.youtube.com/watch?v={entry['id']}"
    return url


def search_youtube(row, n=8, ydl_opts=None):
    """Top n search results (flat, no download)."""
    import yt_dlp

    opts = {"extract_flat": True, "quiet": True, "skip_download": True, "no_warnings": True,
            "ignoreerrors": True}
    opts.update(ydl_opts or {})
    query = f"{row['artist']} {row['title']}".strip()
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{n}:{query}", download=False) or {}
    return [e for e in (info.get("entries") or []) if e]


def find_urls(row, n=8, ydl_opts=None):
    """URLs of the best-matching video and of the others that will do; [] when nothing is convincing."""
    return [entry_url(e) for e in good_ones(row, search_youtube(row, n, ydl_opts))]
