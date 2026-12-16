"""Looking at many online playlists for new songs, without asking too much of Spotify or YouTube.

- One page at a time, with a pause after each. A playlist costs one request when nothing changed: its page says how many
  songs it has and shows the first 30, which is compared with what was there the last time the library had all of it.
- Only a playlist that looks different is read whole: up to 100 songs take one more small page, longer ones the hidden browser.
- When a site asks for a break (HTTP 429), it gets it: a short one is waited out, once, and the pauses are longer from then
  on; a long or a second one ends the check. Those looked at keep their date, so the next check goes on with the others.

Nothing is added to the library here but those dates: `check` says what is new, `apply` adds it."""
import random
import time

from . import sync, youtube_login
from .spotify_scrape import RateLimited, read_playlist_page, read_the_rest

PAUSE = 2.0            # seconds between two requests, and up to half as much more, at random...
PAUSE_AFTER_429 = 6.0  # ...and once a site has asked for a break
LONGEST_WAIT = 120     # a break asked for is waited out up to this many seconds
RECENT = 12 * 3600     # a playlist looked at less than this long ago can be left out
SECONDS_EACH = 3.5     # about what one unchanged playlist takes, for an estimate


def candidates(lib, names=None):
    """The playlists that can be looked at (those with a link), the ones looked at longest ago first."""
    rows = lib.conn.execute("SELECT * FROM playlists WHERE url<>'' AND COALESCE(source,'')<>? "
                            "ORDER BY COALESCE(checked_at,0), name COLLATE NOCASE", (lib.MANUAL,)).fetchall()
    return rows if names is None else [r for r in rows if r["name"] in set(names)]


def not_recent(rows, now=None):
    now = time.time() if now is None else now
    return [r for r in rows if (r["checked_at"] or 0) < now - RECENT]


def _look(lib, row, rest, cancel):
    """(the difference, as sync.diff_playlist gives it, plus name, url, owner and online) of one playlist; the difference is
    None when nothing seems to have changed. `rest()` is called before each request after the first."""
    name, url = row["name"], row["url"]
    if sync.is_spotify(url, row["source"]):
        page = read_playlist_page(url)
        total, complete, tracks, owner = page["total_tracks"], page["complete"], page["tracks"], page["owner"]
        d = sync.diff_playlist(lib, name, tracks, complete)
        if not complete:
            had = row["online_total"] if row["online_total"] is not None else d["library_total"]
            if total == had and not d["new"]:
                return None, total
            rest()
            page = read_the_rest(page, cancel)
            complete = page["complete"]
            d = sync.diff_playlist(lib, name, page["tracks"], complete)
    else:
        pl = sync.fetch_remote(url, row["source"], youtube_login.choice(lib))
        total, complete, owner = pl["total"], pl["complete"], pl["owner"]
        d = sync.diff_playlist(lib, name, pl["tracks"], complete)
    return {**d, "name": name, "url": url, "owner": owner, "online": total, "complete": complete}, total


def check(lib, rows, on_count=None, cancel=None, log=None, pause=None):
    """Look at these playlists (rows of `candidates`). Returns {"checked": how many, "changed": [a difference per playlist
    with new songs or songs that are gone], "failed": [(name, why)], "left": how many were not looked at, "stopped": why
    it ended early, or None}."""
    out = {"checked": 0, "changed": [], "failed": [], "left": 0, "stopped": None}
    state = {"pause": PAUSE if pause is None else pause, "asked": False}

    def sleep(seconds):
        if cancel is not None:
            cancel.wait(seconds)
        elif seconds:
            time.sleep(seconds)

    def rest():
        sleep(state["pause"] * (1 + random.random() / 2))

    cancelled = lambda: cancel is not None and cancel.is_set()  # noqa: E731
    for n, row in enumerate(rows):
        if n:
            rest()
        if cancelled():
            out["stopped"] = "cancelled"
            break
        if log:
            log(f"Looking at '{row['name']}' ({n + 1} of {len(rows)})")
        try:
            try:
                d, total = _look(lib, row, rest, cancel)
            except RateLimited as exc:
                if state["asked"] or (exc.wait or 60) > LONGEST_WAIT:
                    raise
                state["asked"], state["pause"] = True, max(state["pause"], PAUSE_AFTER_429) if state["pause"] else 0
                if log:
                    log(f"{exc}. Waiting...")
                sleep((exc.wait or 60) + 1)
                d, total = _look(lib, row, rest, cancel)
        except RateLimited as exc:
            out["stopped"] = str(exc)
            break
        except Exception as exc:  # noqa: BLE001 - one that cannot be read does not stop the others
            out["failed"].append((row["name"], str(exc)))
        else:
            if cancelled():  # perhaps in the middle of reading it
                out["stopped"] = "cancelled"
                break
            if d and (d["new"] or d["gone"]):
                out["changed"].append(d)
            if d and not d["complete"]:
                out["failed"].append((row["name"], f"only {d['read']} of its {d['online']} songs could be read"))
            elif not d or not d["new"]:  # the library has all of it; one with new songs is looked at again until they are added
                lib.mark_checked(row["name"], total)
        out["checked"] = n + 1
        if on_count:
            on_count(n + 1, len(rows))
    out["left"] = len(rows) - out["checked"]
    return out


def apply(lib, changed, remove_gone=False, on_count=None, cancel=None):
    """Add the new songs of these playlists (from `check`), and take out those no longer online if `remove_gone`. Returns
    {"playlists", "added", "removed"}."""
    out = {"playlists": 0, "added": 0, "removed": 0}
    for n, d in enumerate(changed, 1):
        if cancel is not None and cancel.is_set():
            break
        done = sync.apply_diff(lib, d["name"], d, remove_gone, url=d["url"], owner=d["owner"])
        if d["complete"]:
            lib.mark_checked(d["name"], d["online"])
        out["playlists"] += bool(done["added"] or done["removed"])
        out["added"] += done["added"]
        out["removed"] += done["removed"]
        if on_count:
            on_count(n, len(changed))
    return out


def summary(res):
    """What `check` found, in a sentence or two."""
    new = sum(len(d["new"]) for d in res["changed"])
    with_new = sum(bool(d["new"]) for d in res["changed"])
    text = f"Looked at {res['checked']} playlist{'s' * (res['checked'] != 1)}: "
    text += f"{new} new song{'s' * (new != 1)} in {with_new} of them." if new else "no new songs."
    if res["failed"]:
        text += f" {len(res['failed'])} could not be read."
    if res["left"]:
        why = "" if res["stopped"] == "cancelled" else f"{res['stopped']}. "
        text += f" {why}{res['left']} were not looked at; the next check starts with them."
    return text
