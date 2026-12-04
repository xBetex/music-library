import re
import unicodedata

_NOISE = re.compile(
    r"\s*[\(\[][^\)\]]*(official|video|audio|lyrics?|visuali[sz]er|remaster(ed)?|hd|hq|4k)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)


def norm(text: str) -> str:
    """Lowercase, strip accents, noise tags like (Official Video), punctuation and extra spaces."""
    text = _NOISE.sub("", text or "")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def track_key(artist: str, title: str) -> str:
    return f"{norm(artist)}|{norm(title)}"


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
