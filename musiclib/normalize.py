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


def split_filename(stem: str):
    """'Artist - Title' -> (artist, title); no dash -> ('', stem)."""
    if " - " in stem:
        artist, title = stem.split(" - ", 1)
        return artist.strip(), title.strip()
    return "", stem.strip()


def safe_filename(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "", text).strip().rstrip(".")
