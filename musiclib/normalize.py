import re
import unicodedata

_NOISE = re.compile(
    r"\s*[\(\[][^\)\]]*(official|video|audio|lyrics?|visuali[sz]er|remaster(ed)?|hd|hq|4k)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)


def norm(text: str) -> str:
    """Lowercase, strip accents, noise tags like (Official Video), punctuation and extra spaces. A text with nothing else in
    it, such as the titles "???" and "+", keeps them: without, they would all be the same."""
    raw, text = text, _NOISE.sub("", text or "")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip() or " ".join(fold(raw).split())


def only_symbols(text: str) -> bool:
    """Has it no letter and no digit?"""
    return not re.search(r"\w", text or "")


def fold(text: str) -> str:
    """For searching: lower case and no accents ("Legião Urbana" -> "legiao urbana"). Unlike norm() it keeps the
    punctuation and noise words, so what is typed matches what is shown."""
    text = text or ""
    if text.isascii():
        return text.lower()
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).casefold()


def search_words(text: str) -> list:
    """The words typed in a search or filter box, folded. A text matches when it holds every one of them, in any
    order: has_words(fold(text), words)."""
    return fold(text).split()


def has_words(folded: str, words) -> bool:
    return all(w in folded for w in words)


def track_key(artist: str, title: str) -> str:
    return f"{norm(artist)}|{norm(title)}"


_BETWEEN_ARTISTS = re.compile(r"\s*[,;/&]\s*|[\s(\[]+(?:feat|ft|featuring)\b\.?", re.IGNORECASE)
_NOBODY = {"various artists", "various", "varios artistas"}


def artist_names(artist: str) -> list:
    """"A/B", "A, B", "A & B" and "A feat. B" -> ["a", "b"]. "Various Artists" is no one's name."""
    names = (norm(a) for a in _BETWEEN_ARTISTS.split(artist or ""))
    return [n for n in names if n and n not in _NOBODY]


def same_artists(a: list, b: list) -> bool:
    """Do two lists from artist_names differ only in how many guests they name? The first name has to be the same:
    "Frank Sinatra" and "Luciano Pavarotti & Frank Sinatra" sing different recordings."""
    return bool(a and b) and a[0] == b[0] and (set(a) <= set(b) or set(b) <= set(a))


_VIDEO_ID = re.compile(r"\s*\[([A-Za-z0-9_-]{11})\]\s*$")


def strip_video_id(text: str) -> str:
    """Drop the trailing ' [dQw4w9WgXcQ]' that yt-dlp adds to file names. An 11-letter word such as
    '[Remastered]' is kept: a real id has a digit, '-', '_' or a capital after the first letter."""
    m = _VIDEO_ID.search(text or "")
    if m:
        vid = m.group(1)
        if any(c.isdigit() or c in "-_" for c in vid) or any(c.isupper() for c in vid[1:]):
            return text[:m.start()].rstrip()
    return (text or "").strip()


def clean_title(artist: str, title: str) -> str:
    """Remove a leading 'Artist - ' that some sources repeat inside the title."""
    title = (title or "").strip()
    a = (artist or "").strip()
    if a and title.lower().startswith(a.lower() + " - "):
        rest = title[len(a) + 3:].strip()
        if rest:
            return rest
    return title


def split_filename(stem: str):
    """'Artist - Title [video id]' -> (artist, title); no dash -> ('', stem)."""
    stem = strip_video_id(stem)
    if " - " in stem:
        artist, title = stem.split(" - ", 1)
        return artist.strip(), title.strip()
    return "", stem.strip()


def safe_filename(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "", text).strip().rstrip(".")
