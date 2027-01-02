"""Public Spotify page scraper (no API credentials). Vendored from playlist_manager/spotify_handler.py."""
import base64
import json
import os
import re
import time
from email.utils import parsedate_to_datetime

GONE = "Spotify does not show this playlist: it was deleted or made private"
EMBED_HOLDS = 100  # songs on the small page made for showing a playlist on other sites

_SPOTIFY_PUBLIC_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13; Pixel 7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


class RateLimited(ValueError):
    """Spotify asked for a break (HTTP 429). `wait`: for how many seconds, if it said."""

    def __init__(self, wait=None):
        self.wait = wait
        how_long = f"{round(wait / 60)} min" if wait and wait >= 90 else f"{round(wait)} s" if wait else "a while"
        super().__init__(f"Spotify asks to wait {how_long}: too many of its pages were opened in a short time")


def _retry_after(response):
    """The seconds in a Retry-After header, which may also be a date; None if there is none."""
    value = (response.headers.get("Retry-After") or "").strip()
    if value.isdigit():
        return int(value)
    try:
        return max(0, round(parsedate_to_datetime(value).timestamp() - time.time()))
    except (TypeError, ValueError):
        return None


def _fetch_spotify_page(url):
    import requests  # here: it takes a third of a second to load, and the app starts without it
    from requests.adapters import HTTPAdapter, Retry

    with requests.Session() as session:
        session.mount(
            "https://",
            HTTPAdapter(max_retries=Retry(  # not 429: that is for the caller to heed, not to knock again
                total=3,
                backoff_factor=1,
                status_forcelist=[502, 503, 504],
                respect_retry_after_header=False,
            )),
        )
        response = session.get(url, headers=_SPOTIFY_PUBLIC_HEADERS, timeout=20)
        if response.status_code == 429:
            raise RateLimited(_retry_after(response))
        if response.status_code == 404:
            raise ValueError(GONE)
        response.raise_for_status()
        return response.text


def _extract_spotify_initial_state(html):
    match = re.search(
        r'<script id="initialState"[^>]*>(.*?)</script>',
        html,
        re.DOTALL,
    )
    if match:
        encoded_state = match.group(1).strip()
        padding = "=" * (-len(encoded_state) % 4)
        return json.loads(base64.b64decode(encoded_state + padding))

    match = re.search(
        r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>',
        html,
        re.DOTALL,
    )
    if match:
        return json.loads(match.group(1))

    raise ValueError("Could not find public Spotify page data")


def scrape_profile_playlists(profile_url):
    """Return public playlists listed on a Spotify user profile page."""
    return scrape_profile(profile_url)["playlists"]


def scrape_profile(profile_url):
    """{"owner", "total", "playlists"} of a Spotify user profile page.

    `total` is how many public playlists Spotify says the profile has; a logged-out page only embeds
    about ten of them, so `len(playlists)` can be smaller.
    """
    profile_url = re.sub(r"[?#].*$", "", profile_url.strip()).rstrip("/")
    if not re.fullmatch(
        r"https?://open\.spotify\.com/user/[^/]+",
        profile_url,
        re.IGNORECASE,
    ):
        raise ValueError("Invalid Spotify user profile URL")

    state = _extract_spotify_initial_state(_fetch_spotify_page(profile_url))
    entities = state.get("entities", {}).get("items", {})
    playlists, owner, total = [], "", 0

    for entity_key, entity in entities.items():
        if not entity_key.startswith("spotify:user:"):
            continue

        owner = entity.get("name", "") or owner
        public = entity.get("publicPlaylistsV2", {})
        total = max(total, public.get("totalCount") or 0)
        playlist_items = public.get("items", [])
        for item in playlist_items:
            data = item.get("data", {})
            playlist_name = data.get("name", "")
            playlist_uri = data.get("uri") or item.get("_uri", "")
            playlist_id = playlist_uri.split(":")[-1] if playlist_uri else ""
            if playlist_name and playlist_id:
                playlists.append({
                    "name": playlist_name,
                    "url": f"https://open.spotify.com/playlist/{playlist_id}",
                    "owner": owner,
                })

    return {"owner": owner, "total": max(total, len(playlists)), "playlists": playlists}


def _scrape_playlist_tracks_in_browser(playlist_url, total_tracks, cancel=None):
    """(tracks, whether the end of the playlist was reached), read by scrolling through it in a hidden Microsoft Edge."""
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        print(f"Playwright is unavailable; using only embedded playlist entries: {exc}")
        return [], False

    try:
        with sync_playwright() as playwright:
            launch_options = {"headless": True}
            if os.name == "nt":
                launch_options["channel"] = "msedge"
            try:
                browser = playwright.chromium.launch(**launch_options)
            except PlaywrightError as exc:
                print(f"Could not launch a browser for the public playlist: {exc}")
                return [], False

            try:
                page = browser.new_page()
                response = page.goto(
                    playlist_url,
                    wait_until="domcontentloaded",
                    timeout=45000,
                )
                if response is not None and response.status == 429:
                    raise RateLimited()
                page.wait_for_selector(
                    '[data-testid="playlist-tracklist"]',
                    timeout=30000,
                )

                collected, seen = {}, set()
                scroll_position = 0
                max_scroll_steps = min(max(total_tracks + 20, 100), 2000)
                for _ in range(max_scroll_steps):
                    if cancel is not None and cancel.is_set():
                        break
                    scroll_info = page.evaluate(
                        """position => {
                            const scroller = [...document.querySelectorAll('*')]
                                .find(element =>
                                    getComputedStyle(element).overflowY === 'scroll' &&
                                    element.scrollHeight > element.clientHeight + 150
                                );
                            if (!scroller) return null;
                            scroller.scrollTop = position;
                            return {
                                top: scroller.scrollTop,
                                height: scroller.clientHeight,
                                scrollHeight: scroller.scrollHeight
                            };
                        }""",
                        scroll_position,
                    )
                    if not scroll_info:
                        break

                    page.wait_for_timeout(350)
                    rows = page.locator(
                        '[data-testid="playlist-tracklist"] '
                        '[data-testid="tracklist-row"]'
                    )
                    visible_tracks = rows.evaluate_all(
                        """rows => rows.map(row => {
                            const links = [...row.querySelectorAll('a')];
                            const titleLink = links.find(link =>
                                /\\/(track|episode)\\//.test(link.href)
                            );
                            const index = row.innerText.trim().match(/^\\s*(\\d+)/);
                            const position = index ? Number(index[1]) : null;
                            if (!titleLink) return {position, title: null};  // a file of the owner's PC
                            const artists = links
                                .filter(link => /\\/(artist|show)\\//.test(link.href))
                                .map(link => link.innerText.trim())
                                .filter(Boolean);
                            return {
                                position,
                                title: titleLink.innerText.trim(),
                                artist: [...new Set(artists)].join(', '),
                                url: titleLink.href
                            };
                        })"""
                    )
                    for track in visible_tracks:
                        position = track["position"]
                        if position is None:
                            position = max(seen, default=0) + 1
                        seen.add(position)
                        if track["title"] is None:
                            continue
                        collected[position] = {
                            "title": track["title"],
                            "artist": track["artist"],
                            "url": track["url"],
                        }

                    if len(seen) >= total_tracks:
                        break

                    if (
                        scroll_info["top"] + scroll_info["height"]
                        >= scroll_info["scrollHeight"] - 5
                    ):
                        before_count = len(seen)
                        page.wait_for_timeout(900)
                        latest_info = page.evaluate(
                            """() => {
                                const scroller = [...document.querySelectorAll('*')]
                                    .find(element =>
                                        getComputedStyle(element).overflowY === 'scroll' &&
                                        element.scrollHeight > element.clientHeight + 150
                                    );
                                return scroller ? {
                                    top: scroller.scrollTop,
                                    height: scroller.clientHeight,
                                    scrollHeight: scroller.scrollHeight
                                } : null;
                            }"""
                        )
                        if (
                            latest_info
                            and latest_info["top"] + latest_info["height"]
                            >= latest_info["scrollHeight"] - 5
                            and len(seen) == before_count
                        ):
                            break
                        if latest_info:
                            scroll_position = latest_info["top"] + 550
                            continue

                    scroll_position += 550

                return [collected[position] for position in sorted(collected)], len(seen) >= total_tracks
            finally:
                browser.close()
    except PlaywrightError as exc:
        print(f"Could not read the full public Spotify playlist in a browser: {exc}")
        return [], False


def _item_track(item_type, item_id, title, artist, seconds=None):
    track = {"title": title, "artist": artist, "url": f"https://open.spotify.com/{item_type}/{item_id}"}
    # Length is optional: it only helps pick the right YouTube match and veto false duplicates.
    if isinstance(seconds, (int, float)) and seconds > 0:
        track["duration"] = float(seconds)
    return track


def _parse_item(item):
    """One playlist entry from the page state -> {title, artist, url[, duration]} or None.

    Spotify has shipped two layouts: the current `itemV3` (Entity traits) and the older `itemV2`."""
    v3 = (item.get("itemV3") or {}).get("data") if isinstance(item.get("itemV3"), dict) else None
    if v3:
        uri = v3.get("uri", "")
        item_type = uri.split(":")[1] if ":" in uri else ""
        ident = v3.get("identityTrait") or {}
        title = ident.get("name", "")
        item_id = uri.split(":")[-1]
        if item_type not in {"track", "episode"} or not title or not item_id:
            return None
        artist = ", ".join(
            c.get("name", "") for c in (ident.get("contributors") or {}).get("items", []) if isinstance(c, dict)
        )
        if item_type == "episode":
            parent = ident.get("contentHierarchyParent") or {}
            artist = (parent.get("identityTrait") or {}).get("name", "") or artist
        seconds = ((v3.get("consumptionExperienceTrait") or {}).get("duration") or {}).get("seconds")
        return _item_track(item_type, item_id, title, artist, seconds)

    data = item.get("itemV2", {}).get("data", {})
    uri = data.get("uri", "")
    item_type = uri.split(":")[1] if ":" in uri else ""
    if item_type not in {"track", "episode"}:
        return None
    title = data.get("name", "")
    item_id = uri.split(":")[-1]
    artists = data.get("artists", {})
    artist_items = artists.get("items", []) if isinstance(artists, dict) else []
    artist = ", ".join(
        a.get("profile", {}).get("name", "") for a in artist_items if isinstance(a, dict)
    )
    if item_type == "episode":
        artist = data.get("podcastV2", {}).get("data", {}).get("name", "") or artist
    if not title or not item_id:
        return None
    td = data.get("trackDuration")
    ms = td.get("totalMilliseconds") if isinstance(td, dict) else None
    return _item_track(item_type, item_id, title, artist, ms / 1000.0 if isinstance(ms, (int, float)) else None)


def _embed_tracks(playlist_id):
    """(the first EMBED_HOLDS songs of a playlist, how many entries they came from), from the small page other sites show it
    with: one request, where the hidden browser makes a hundred. ([], 0) if that page is not what it used to be."""
    state = _extract_spotify_initial_state(_fetch_spotify_page(f"https://open.spotify.com/embed/playlist/{playlist_id}"))
    try:
        items = state["props"]["pageProps"]["state"]["data"]["entity"]["trackList"]
        tracks = []
        for item in items:
            kind, item_id = item["uri"].split(":")[1:3]
            if kind in ("track", "episode") and item.get("title"):
                tracks.append(_item_track(kind, item_id, item["title"], (item.get("subtitle") or "").replace("\xa0", " "),
                                          (item.get("duration") or 0) / 1000.0))
        return tracks, len(items)
    except (KeyError, TypeError, ValueError):
        return [], 0


def read_embed(kind, its_id):
    """(name, songs) of a "track" or an "album", from the small page other sites show it with."""
    state = _extract_spotify_initial_state(_fetch_spotify_page(f"https://open.spotify.com/embed/{kind}/{its_id}"))
    try:
        entity = state["props"]["pageProps"]["state"]["data"]["entity"]
        if kind == "track":
            artist = ", ".join(a["name"] for a in entity["artists"])
            return entity["name"], [_item_track("track", its_id, entity["name"], artist, (entity.get("duration") or 0) / 1000)]
        tracks = [_item_track("track", t["uri"].split(":")[2], t["title"], (t.get("subtitle") or "").replace("\xa0", " "),
                              (t.get("duration") or 0) / 1000) for t in entity["trackList"]]
        return " - ".join(x for x in (entity["name"], entity.get("subtitle")) if x), tracks
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError(f"Spotify shows no such {'song' if kind == 'track' else 'album'}, or not to everyone.") from exc


def read_playlist_page(playlist_url):
    """What a playlist's page says, with one request: {"id", "name", "url", "owner", "total_tracks", "tracks" (the first 30
    or so), "complete" (whether those are all)}. Raises ValueError for a playlist that is not there, RateLimited."""
    playlist_url = re.sub(r"[?#].*$", "", playlist_url.strip()).rstrip("/")
    match = re.fullmatch(
        r"https?://open\.spotify\.com/playlist/([^/]+)",
        playlist_url,
        re.IGNORECASE,
    )
    if not match:
        raise ValueError("Invalid Spotify playlist URL")

    playlist_id = match.group(1)
    state = _extract_spotify_initial_state(_fetch_spotify_page(playlist_url))
    entities = state.get("entities", {}).get("items", {})
    playlist = entities.get(f"spotify:playlist:{playlist_id}") or {}
    if not playlist.get("name") and not playlist.get("content"):
        raise ValueError(GONE)
    owner = (
        playlist.get("ownerV2", {})
        .get("data", {})
        .get("name", "")
    )
    content = playlist.get("content", {})
    content_items = content.get("items", [])
    tracks = []

    for item in content_items:
        track = _parse_item(item)
        if track:
            tracks.append(track)

    total_tracks = content.get("totalCount")
    if not isinstance(total_tracks, int):
        total_tracks = len(content_items)
    return {
        "id": playlist_id,
        "name": playlist.get("name") or "Unknown Playlist",
        "url": playlist_url,
        "owner": owner,
        "tracks": tracks,
        "total_tracks": total_tracks,
        "complete": len(content_items) >= total_tracks,  # some entries may be no songs, such as files of the owner's PC
    }


def read_the_rest(page, cancel=None):
    """`page` (from read_playlist_page) with all its songs: from the small page when that holds them, else by scrolling
    through the playlist in a hidden browser. "complete" says whether all were found."""
    if page["complete"]:
        return page
    total = page["total_tracks"]
    tracks, complete = [], False
    if total <= EMBED_HOLDS:
        tracks, entries = _embed_tracks(page["id"])
        complete = entries >= total
    if not complete and not (cancel is not None and cancel.is_set()):
        more, complete = _scrape_playlist_tracks_in_browser(page["url"], total, cancel)
        tracks = more if len(more) > len(tracks) else tracks
    return {**page, "tracks": max(page["tracks"], tracks, key=len), "complete": complete}


def scrape_playlist_tracks(playlist_url):
    """A public playlist with all its songs, if they can be had (see read_the_rest)."""
    return read_the_rest(read_playlist_page(playlist_url))


