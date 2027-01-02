import contextlib
import io
import json
import math
import os
import random
import shutil
import sqlite3
import struct
import sys
import threading
import time
import wave

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")  # no real sound device needed in tests

import pytest

from musiclib import dedupe, download, export, files, fingerprint, pick, resolver, share, smart, stats, tags
from musiclib.db import Library

DAY = 86400.0


def lib():
    return Library(":memory:")


def set_cols(l, title, **cols):
    sets = ", ".join(f"{k}=?" for k in cols)
    with l.tx():
        l.conn.execute(f"UPDATE tracks SET {sets} WHERE title=?", (*cols.values(), title))


# --- database -----------------------------------------------------------------------------
def test_old_database_is_migrated(tmp_path):
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE tracks(id INTEGER PRIMARY KEY, artist TEXT NOT NULL DEFAULT '', title TEXT NOT NULL,
            key TEXT NOT NULL UNIQUE, spotify_url TEXT, youtube_url TEXT, local_path TEXT, duration REAL);
        CREATE TABLE playlists(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, url TEXT, source TEXT, owner TEXT);
        CREATE TABLE playlist_tracks(playlist_id INTEGER NOT NULL, track_id INTEGER NOT NULL,
            PRIMARY KEY(playlist_id, track_id));
        INSERT INTO tracks(artist,title,key) VALUES('A','Old','a|old');
    """)
    c.commit()
    c.close()
    l = Library(path)
    row = l.tracks()[0]
    assert row["title"] == "Old" and row["play_count"] == 0 and row["last_played"] is None
    l.record_play(row["id"])
    assert l.tracks()[0]["play_count"] == 1
    l.close()
    Library(path).close()  # opening twice must not fail on the already-added columns


def test_settings_and_smart_storage():
    l = lib()
    assert l.get_setting("x", "d") == "d"
    l.set_setting("x", "1")
    l.set_setting("x", "2")
    assert l.get_setting("x") == "2"
    l.set_setting("x", None)
    assert l.get_setting("x") is None
    l.save_smart("S", "local")
    l.save_smart("S", "missing")
    assert l.smart_query("S") == "missing" and len(l.smart_playlists()) == 1
    assert l.delete_smart("S") == 1 and l.smart_query("S") is None


def test_merge_combines_play_history():
    l = lib()
    a = l.upsert_track("X", "Song")
    b = l.upsert_track("X", "Songg")
    l.record_play(a, when=100.0)
    l.record_play(b, when=500.0)
    l.record_play(b, when=600.0)
    with l.tx():
        l.merge_tracks(a, b)
    row = l.tracks()[0]
    assert row["play_count"] == 3 and row["last_played"] == 600.0


def test_spotify_style_duration_does_not_overwrite_file_length():
    l = lib()
    l.upsert_track("A", "T", local_path="f.mp3", duration=200.0)
    l.add_playlist("P", [{"artist": "A", "title": "T", "duration": 205.0}])
    assert l.tracks()[0]["duration"] == 200.0
    l.add_playlist("P", [{"artist": "B", "title": "U", "duration": 180.0}])
    assert [r["duration"] for r in l.tracks() if r["title"] == "U"] == [180.0]


# --- smart shuffle ----------------------------------------------------------------------------
def test_smart_pick_respects_cooldown_and_favours_unheard():
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": f"T{i}"} for i in range(6)])
    now = time.time()
    set_cols(l, "T0", last_played=now - 3600, play_count=5)       # heard an hour ago
    set_cols(l, "T1", last_played=now - 30 * DAY, play_count=1)   # heard a month ago
    for _ in range(40):
        got = {r["title"] for r in pick.random_track(l, n=3, cooldown_days=7)}
        assert "T0" not in got
    # tiny library: cooldown is relaxed instead of returning too few
    l2 = lib()
    l2.add_playlist("P", [{"artist": "A", "title": "Only"}])
    set_cols(l2, "Only", last_played=time.time())
    assert len(pick.random_track(l2, n=1, cooldown_days=7)) == 1


def test_smart_pick_statistically_prefers_unplayed():
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": "Fresh"}, {"artist": "A", "title": "Worn"}])
    set_cols(l, "Worn", play_count=40, last_played=time.time() - 8 * DAY)
    random.seed(1)
    wins = sum(pick.random_track(l, n=1, cooldown_days=7)[0]["title"] == "Fresh" for _ in range(300))
    assert wins > 240


def test_uniform_and_explicit_rows():
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": "One"}, {"artist": "A", "title": "Two"}])
    rows = l.tracks()[:1]
    assert [r["title"] for r in pick.random_track(l, rows=rows, n=5)] == ["One"]
    assert len(pick.random_track(l, smart=False, n=5)) == 2


def test_forgotten_playlist():
    l = lib()
    l.add_playlist("Old", [{"artist": "A", "title": "o1"}])
    l.add_playlist("Recent", [{"artist": "A", "title": "r1"}])
    set_cols(l, "o1", last_played=time.time() - 200 * DAY)
    set_cols(l, "r1", last_played=time.time() - DAY)
    name, days, n = pick.forgotten_playlist(l)
    assert name == "Old" and 199 < days < 201 and n == 1
    l.add_playlist("Never", [{"artist": "A", "title": "n1"}])
    assert pick.forgotten_playlist(l)[0] == "Never"
    assert pick.forgotten_playlist(l, local_only=True) is None


# --- resolver ---------------------------------------------------------------------------------
def _entry(title, duration=None, channel="Chan"):
    return {"title": title, "duration": duration, "channel": channel, "id": title.replace(" ", "")}


def test_resolver_prefers_studio_version_with_matching_length():
    row = {"artist": "Legião Urbana", "title": "Tempo Perdido", "duration": 301.0}
    entries = [
        _entry("Legião Urbana - Tempo Perdido (Ao Vivo)", 340),
        _entry("Tempo Perdido - slowed + reverb", 420),
        _entry("Legião Urbana - Tempo Perdido", 302, channel="Legião Urbana - Topic"),
        _entry("Legião Urbana - Tempo Perdido (Cover)", 300),
    ]
    assert resolver.best_candidate(row, entries)["title"] == "Legião Urbana - Tempo Perdido"


def test_resolver_rejects_unrelated_and_avoids_mixes_without_length():
    row = {"artist": "Foo", "title": "Bar", "duration": None}
    assert resolver.best_candidate(row, [_entry("Completely different thing", 200)]) is None
    entries = [_entry("Foo - Bar (1 hour loop)", 3600), _entry("Foo - Bar", 215)]
    assert resolver.best_candidate(row, entries)["duration"] == 215
    # the song itself being a live/remix version is respected
    live = {"artist": "Foo", "title": "Bar Live", "duration": None}
    assert resolver.best_candidate(live, [_entry("Foo - Bar Live", 250)]) is not None


# --- downloads (network mocked) -----------------------------------------------------------------
def test_cookie_problem_detection_and_strategy(tmp_path):
    assert download.is_cookie_problem("ERROR: Failed to decrypt with DPAPI")
    assert download.is_cookie_problem("Sign in to confirm you're not a bot")
    assert download.is_cookie_problem("ERROR: unable to download video data: HTTP Error 403: Forbidden")
    assert not download.is_cookie_problem("Video unavailable")
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape")
    s = download.CookieStrategy("chrome", None, auto=True, extra_files=[cookie_file])
    attempts = s.snapshot()
    # requested browser first, then no cookies (cheap and usually enough), then Firefox/cookies.txt
    assert attempts[0] == ("chrome", None) and attempts[1] == (None, None) and (None, str(cookie_file)) in attempts
    assert download.CookieStrategy(None, None, auto=True, extra_files=[cookie_file]).snapshot()[0] == (None, None)
    s.mark_good((None, str(cookie_file)))
    assert s.snapshot()[0] == (None, str(cookie_file))
    assert download.CookieStrategy("chrome", None, auto=False).snapshot() == [("chrome", None)]


def test_download_missing_and_retry_failed_update_the_log(tmp_path, monkeypatch):
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": "Good"}, {"artist": "A", "title": "Bad"}])
    calls = []

    def fake(row, dest, cookies_from_browser=None, cookies_file=None, strategy=None, embed_art=True, strict_match=True):
        calls.append(row["title"])
        if row["title"] == "Bad" and len(calls) < 3:
            raise RuntimeError("boom")
        return str(dest / f"{row['title']}.mp3")

    monkeypatch.setattr(download, "download_track", fake)
    log = tmp_path / "failed.json"
    ok, failed = download.download_missing(l, tmp_path, failed_log=str(log), progress=lambda m: None)
    assert ok == 1 and [f["title"] for f in failed] == ["Bad"]
    assert [e["title"] for e in json.loads(log.read_text())] == ["Bad"]
    ok, failed, skipped = download.retry_failed(l, tmp_path, str(log), progress=lambda m: None)
    assert ok == 1 and failed == [] and json.loads(log.read_text()) == []
    assert l.stats()["missing"] == 0
    # nothing left: retry is a harmless no-op
    assert download.retry_failed(l, tmp_path, str(log), progress=lambda m: None)[0] == 0


def test_download_missing_with_explicit_rows_skips_local(tmp_path, monkeypatch):
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": "One"}, {"artist": "A", "title": "Two"}])
    (tmp_path / "x.mp3").write_bytes(b"x")
    set_cols(l, "One", local_path=str(tmp_path / "x.mp3"))
    seen = []
    monkeypatch.setattr(download, "download_track",
                        lambda row, dest, **kw: seen.append(row["title"]) or str(dest / "f.mp3"))
    download.download_missing(l, tmp_path, rows=l.tracks(), progress=lambda m: None)
    assert seen == ["Two"]


# --- tags --------------------------------------------------------------------------------------
def _wav(path, secs=0.3):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(i / 9))) for i in range(int(8000 * secs))))


def _mp3(path):
    """A few silent MPEG-1 layer III frames (128 kbps, 44.1 kHz): valid for mutagen, no ID3 header."""
    path.write_bytes((bytes([0xFF, 0xFB, 0x90, 0x00]) + bytes(413)) * 12)


def test_write_tags_fills_but_does_not_overwrite_by_default(tmp_path):
    p = tmp_path / "a.mp3"
    _mp3(p)  # valid frames, no ID3 header yet
    assert tags.write_tags(p, "Artist", "Title") == ["artist", "title"]
    assert tags.write_tags(p, "Other", "Other") == []
    assert tags.write_tags(p, "Other", "Title", overwrite=True) == ["artist"]
    import mutagen
    f = mutagen.File(str(p), easy=True)
    assert f["artist"] == ["Other"] and f["title"] == ["Title"]


def test_tag_library_preview_then_apply(tmp_path):
    p = tmp_path / "a.mp3"
    _mp3(p)
    l = lib()
    l.upsert_track("Band", "Song", local_path=str(p))
    todo, changed = tags.tag_library(l)
    assert len(todo) == 1 and changed == []
    todo, changed = tags.tag_library(l, apply=True)
    assert len(changed) == 1
    assert tags.tag_library(l)[0] == []  # nothing left to do


# --- smart playlists ----------------------------------------------------------------------------
def _smart_lib():
    l = lib()
    l.add_playlist("Rock 2019", [{"artist": "Legião Urbana", "title": "Tempo Perdido"},
                                  {"artist": "Titãs", "title": "Comida"}])
    l.add_playlist("Chill", [{"artist": "Titãs", "title": "Comida"}, {"artist": "Gal Costa", "title": "Baby"}])
    l.add_playlist("Third", [{"artist": "Titãs", "title": "Comida"}])
    l.upsert_track("Loner", "Orphan Song")
    set_cols(l, "Tempo Perdido", local_path="a.mp3", play_count=0, duration=300.0)
    set_cols(l, "Comida", local_path="b.mp3", play_count=7, last_played=time.time() - 100 * DAY, duration=200.0)
    return l


def titles(rows):
    return sorted(r["title"] for r in rows)


def test_smart_queries():
    l = _smart_lib()
    q = lambda text: titles(smart.run(l, text))
    assert q("local") == ["Comida", "Tempo Perdido"]
    assert q("missing") == ["Baby", "Orphan Song"]
    assert q("artist:legiao") == ["Tempo Perdido"]            # accents and case ignored
    assert q("tit") == ["Comida"]                              # bare word
    assert q("playlists:>=3") == ["Comida"]
    assert q("orphan") == ["Orphan Song"]
    assert q("playlist:chill") == ["Baby", "Comida"]
    assert q('playlist:chill -title:baby') == ["Comida"]
    assert q("plays:>5") == ["Comida"] and q("plays:0 local") == ["Tempo Perdido"]
    assert q("unplayed:90d") == ["Baby", "Comida", "Orphan Song", "Tempo Perdido"]
    assert q("unplayed:200d") == ["Baby", "Orphan Song", "Tempo Perdido"]   # Comida was heard 100 days ago
    assert q("played:>90d local") == ["Comida", "Tempo Perdido"]   # never-played counts as old
    assert q("played:<30d") == []
    assert q("duration:>250") == ["Tempo Perdido"] and q("duration:4:00..5:30") == ["Tempo Perdido"]
    assert q("-has:file") == ["Baby", "Orphan Song"]
    assert q("added:<1d") == ["Baby", "Comida", "Orphan Song", "Tempo Perdido"]


def test_smart_errors_and_saved_names():
    l = _smart_lib()
    for bad in ("", "nonsense:1", "plays:abc", "has:vinyl", "played:3x", "artist:"):
        with pytest.raises(ValueError):
            smart.run(l, bad)
    l.save_smart("Heard a lot", "plays:>5")
    assert titles(smart.run_named(l, "Heard a lot")) == ["Comida"]
    assert titles(smart.run_named(l, "local")) == ["Comida", "Tempo Perdido"]  # ad-hoc fallback


def test_export_m3u_supports_smart_playlists(tmp_path):
    l = _smart_lib()
    l.save_smart("Heard", "plays:>5")
    out = tmp_path / "x.m3u"
    assert export.export_m3u(l, "Heard", out) == (1, 0)
    assert "b.mp3" in out.read_text()
    assert export.export_m3u(l, "no such list", out) == (0, 0)


# --- dedupe ------------------------------------------------------------------------------------------
def test_dedupe_duration_veto_and_boost():
    l = lib()
    # near-identical names but 40 s apart: a different recording, not a duplicate
    l.add_playlist("A", [{"artist": "Daft Punk", "title": "One More Time", "duration": 320.0},
                         {"artist": "Daft Punk", "title": "One More Tyme", "duration": 280.0}])
    assert dedupe.find_duplicates(l) == []
    # same two, lengths agree: merged
    l2 = lib()
    l2.add_playlist("A", [{"artist": "Daft Punk", "title": "One More Time", "duration": 320.0},
                          {"artist": "Daft Punk", "title": "One More Tyme", "duration": 321.0}])
    assert len(dedupe.find_duplicates(l2)) == 1
    # a slightly weaker name match still merges when the lengths agree, but not when unknown
    l3 = lib()
    l3.add_playlist("A", [{"artist": "Band", "title": "Midnight Rider Song", "duration": 200.0},
                          {"artist": "Band", "title": "Midnight Ryder Song", "duration": 200.5}])
    assert len(dedupe.find_duplicates(l3, threshold=96)) == 1
    l4 = lib()
    l4.add_playlist("A", [{"artist": "Band", "title": "Midnight Rider Song"},
                          {"artist": "Band", "title": "Midnight Ryder Song"}])
    assert dedupe.find_duplicates(l4, threshold=96) == []


# --- fingerprints --------------------------------------------------------------------------------------
def test_fingerprint_similarity_and_roundtrip():
    rnd = random.Random(7)
    a = [rnd.getrandbits(32) for _ in range(400)]
    assert fingerprint.decode(fingerprint.encode(a)) == a
    noisy = [x ^ (1 << rnd.randrange(32)) if rnd.random() < 0.3 else x for x in a]   # ~1% bit errors
    shifted = noisy[3:]
    unrelated = [rnd.getrandbits(32) for _ in range(400)]
    assert fingerprint.similarity(a, a) == 1.0
    assert fingerprint.similarity(a, shifted) > 0.95          # survives re-encode noise and a small offset
    assert fingerprint.similarity(a, unrelated) < 0.6


def test_find_audio_duplicates_from_stored_fingerprints():
    rnd = random.Random(3)
    a = [rnd.getrandbits(32) for _ in range(300)]
    b = [x ^ 1 if i % 10 == 0 else x for i, x in enumerate(a)]
    c = [rnd.getrandbits(32) for _ in range(300)]
    l = lib()
    for title, fp, dur in (("Same A", a, 200.0), ("Same B", b, 200.5), ("Other", c, 200.2)):
        tid = l.upsert_track("X", title, local_path=f"{title}.mp3", duration=dur)
        with l.tx():
            l.conn.execute("UPDATE tracks SET fingerprint=? WHERE id=?", (fingerprint.encode(fp), tid))
    groups = fingerprint.find_audio_duplicates(l)
    assert len(groups) == 1 and sorted(r["title"] for r in groups[0]) == ["Same A", "Same B"]


def test_fingerprint_without_fpcalc_explains(monkeypatch):
    monkeypatch.delenv("MUSICLIB_FPCALC", raising=False)
    monkeypatch.setattr(fingerprint.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="fpcalc"):
        fingerprint.fingerprint_library(lib())


# --- discord share ---------------------------------------------------------------------------------------
def test_share_formats_within_discord_limit_and_never_pings():
    l = lib()
    l.add_playlist("Big", [{"artist": "A" * 30, "title": f"Song {i}", "url": f"https://open.spotify.com/track/{i}"}
                           for i in range(120)])
    msgs = share.format_messages("Big", "https://open.spotify.com/playlist/p", l.tracks())
    assert len(msgs) > 1 and all(len(m) <= 2000 for m in msgs)
    assert msgs[0].startswith("**Big**\nhttps://open.spotify.com/playlist/p")
    assert "<https://open.spotify.com/track/" in msgs[0]            # wrapped: no preview spam


def test_share_post_validates_retries_and_masks():
    good = "https://discord.com/api/webhooks/123456/abc_DEF-ghi"
    assert share.valid_webhook(good) and not share.valid_webhook("https://evil.example/api/webhooks/1/x")
    assert not share.valid_webhook("") and "abc_DEF" not in share.mask(good)

    class Resp:
        def __init__(self, code, body=None):
            self.status_code, self._b, self.text = code, body or {}, "x"

        def json(self):
            return self._b

    class Session:
        def __init__(self):
            self.sent, self.queue = [], [Resp(429, {"retry_after": 0.01}), Resp(204), Resp(204)]

        def post(self, url, json=None, timeout=None):
            self.sent.append(json)
            return self.queue.pop(0)

    s = Session()
    assert share.post(good, ["one", "two"], sleep=lambda t: None, session=s) == 2
    assert len(s.sent) == 3 and all(p["allowed_mentions"] == {"parse": []} for p in s.sent)
    with pytest.raises(ValueError):
        share.post("https://example.com/hook", ["x"], session=s)


# --- stats -------------------------------------------------------------------------------------------------
def test_stats_compute_and_html_escapes():
    l = _smart_lib()
    l.add_playlist("<script>alert(1)</script>", [{"artist": "<b>Evil</b>", "title": "x"}], owner="o&o")
    l.record_play(l.tracks()[0]["id"])
    data = stats.compute(l)
    assert data["totals"]["tracks"] == 5 and data["totals"]["local"] == 2 and data["totals"]["plays"] == 8
    page = stats.render_html(data)
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
    assert page.count("<script>") == 1  # only our own tooltip script


# --- player ---------------------------------------------------------------------------------------------------
def test_player_queue_seek_counting_and_unplayable(tmp_path):
    pytest.importorskip("pygame")
    from musiclib.player import Player

    l = lib()
    for name in ("a", "b"):
        _wav(tmp_path / f"{name}.wav", 1.0)
        l.upsert_track("T", name, local_path=str(tmp_path / f"{name}.wav"))
    l.upsert_track("T", "c", local_path=str(tmp_path / "c.m4a"))
    (tmp_path / "c.m4a").write_bytes(b"x")
    events, counted, bad = [], [], []
    p = Player(lambda r, s: events.append((r["title"] if r else None, s)), lambda r: counted.append(r["title"]),
               lambda r, why: bad.append(r["title"]))
    try:
        assert p.set_queue(l.tracks(), 0)
        assert p.current["title"] == "a" and 0.9 < p.duration < 1.1
        p.pause()
        pos = p.position()
        time.sleep(0.2)
        assert abs(p.position() - pos) < 0.05          # paused: the clock stands still
        p.resume()
        p.seek(0.5)
        assert p.position() >= 0.45
        deadline = time.time() + 6
        while p.current is not None and time.time() < deadline:
            p.tick()
            time.sleep(0.05)
        assert p.current is None                        # reached the end of the queue
        assert counted == ["a", "b"] and bad == ["c"]   # m4a skipped, never counted
        assert p.set_queue([r for r in l.tracks() if r["title"] == "c"], 0) is False
    finally:
        p.close()


def test_player_shuffle_repeat_and_previous(tmp_path):
    pytest.importorskip("pygame")
    from musiclib.player import Player

    l = lib()
    for name in ("a", "b", "c"):
        _wav(tmp_path / f"{name}.wav", 5.0)
        l.upsert_track("T", name, local_path=str(tmp_path / f"{name}.wav"))
    p = Player()
    try:
        p.set_shuffle(True)
        assert p.set_queue(l.tracks(), 1) and p.current["title"] == "b"   # chosen track plays first
        seen = {p.current["title"]}
        for _ in range(2):
            p.next()
            seen.add(p.current["title"])
        assert seen == {"a", "b", "c"}                                    # shuffle visits each once
        p.set_shuffle(False)
        p.set_queue(l.tracks(), 2)
        p.repeat = "all"
        p.next()
        assert p.current["title"] == "a"                                  # wraps around
        p.seek(0)
        p.previous()
        assert p.current["title"] == "c"                                  # near start: goes to previous
    finally:
        p.close()


# --- spotify page parsing ----------------------------------------------------------------------------------
def test_spotify_item_parsing_current_and_legacy_layouts():
    from musiclib.spotify_scrape import _parse_item

    v3 = {"itemV3": {"data": {
        "uri": "spotify:track:abc123",
        "identityTrait": {"name": "Criminal Influencer", "contributors": {"items": [{"name": "LEALL"}, {"name": "Tarcis"}]}},
        "consumptionExperienceTrait": {"duration": {"seconds": 116}},
    }}}
    assert _parse_item(v3) == {"title": "Criminal Influencer", "artist": "LEALL, Tarcis",
                               "url": "https://open.spotify.com/track/abc123", "duration": 116.0}

    v2 = {"itemV2": {"data": {
        "uri": "spotify:track:xyz", "name": "Old Layout",
        "artists": {"items": [{"profile": {"name": "Band"}}]}, "trackDuration": {"totalMilliseconds": 200500},
    }}}
    assert _parse_item(v2) == {"title": "Old Layout", "artist": "Band",
                               "url": "https://open.spotify.com/track/xyz", "duration": 200.5}

    episode = {"itemV3": {"data": {
        "uri": "spotify:episode:ep1",
        "identityTrait": {"name": "Episode 5", "contributors": {"items": []},
                          "contentHierarchyParent": {"identityTrait": {"name": "The Podcast"}}},
    }}}
    parsed = _parse_item(episode)
    assert parsed["artist"] == "The Podcast" and "duration" not in parsed   # a missing length is fine


def test_spotify_item_parsing_ignores_unknown_entries():
    from musiclib.spotify_scrape import _parse_item

    assert _parse_item({}) is None
    assert _parse_item({"itemV3": {"data": {"uri": "spotify:album:1", "identityTrait": {"name": "X"}}}}) is None
    assert _parse_item({"itemV3": {"data": {"uri": "spotify:track:", "identityTrait": {"name": "X"}}}}) is None
    assert _parse_item({"itemV2": {"data": {"uri": "spotify:track:1", "name": ""}}}) is None


BOT = ("ERROR: [youtube] dZtyPKiLWYU: Sign in to confirm you\u2019re not a bot. Use --cookies-from-browser or --cookies for "
       "the authentication. See  https://github.com/yt-dlp/yt-dlp/wiki/FAQ  for how to")
SIGNED_IN = {"LOGIN_INFO": "a", "SAPISID": "b", "PREF": "c"}


def _firefox(folder, cookies, where="", version=17, expires=4_000_000_000):
    """A Firefox profile with these youtube.com cookies. Returns its connection: while that is open, as while Firefox
    runs, what was written is only in the journal."""
    folder.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(folder / "cookies.sqlite")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA user_version={version}")
    conn.execute("CREATE TABLE IF NOT EXISTS moz_cookies (host, name, value, path, expiry, isSecure, originAttributes)")
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.executemany("INSERT INTO moz_cookies VALUES ('.youtube.com', ?, ?, '/', ?, 1, ?)",
                     [(n, v, expires * (1000 if version >= 16 else 1), where) for n, v in cookies.items()])
    conn.execute("INSERT INTO moz_cookies VALUES ('.bank.example', 'secret', 'x', '/', ?, 1, '')", (expires * 1000,))
    conn.commit()
    return conn


def test_the_youtube_sign_in_is_read_from_firefox_also_while_it_runs(tmp_path, monkeypatch):
    from yt_dlp.cookies import YoutubeDLCookieJar

    from musiclib import youtube_login as yt

    monkeypatch.setattr(yt, "_firefox_dirs", lambda: [tmp_path, tmp_path / "not there"])
    assert yt.firefox_cookies() == [] and not yt.ready(("firefox", None))
    _firefox(tmp_path / "a", {"PREF": "c", "VISITOR_INFO1_LIVE": "d"}).close()
    assert not yt.ready(("firefox", None)) and yt.ydl_opts("firefox") == {"cookiesfrombrowser": ("firefox",)}
    before = yt.stamp()
    running = _firefox(tmp_path / "b", SIGNED_IN)
    alone = tmp_path / "alone.sqlite"
    shutil.copy(tmp_path / "b" / "cookies.sqlite", alone)
    with contextlib.closing(sqlite3.connect(alone)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM moz_cookies").fetchone()[0] == 0  # the file alone does not have them
    assert yt.stamp() != before and yt.ready(("firefox", None))
    jar = YoutubeDLCookieJar(yt.ydl_opts("firefox")["cookiefile"])
    jar.load()
    assert {c.name: c.value for c in jar} == SIGNED_IN and {c.domain for c in jar} == {".youtube.com"}  # nobody else's
    assert {c.expires for c in jar} == {4_000_000_000}
    jar.save()  # as yt-dlp does at the end: nothing is written anywhere
    running.execute("DELETE FROM moz_cookies WHERE name='LOGIN_INFO'")  # signed out
    running.commit()
    assert not yt.ready(("firefox", None))
    running.close()

    inside = "^partitionKey=%28https%2Cblog.example%29"  # cookies of a video inside another site are no sign-in...
    _firefox(tmp_path / "c", SIGNED_IN, where=inside).close()
    _firefox(tmp_path / "d", SIGNED_IN, expires=1_000_000_000).close()  # ...nor are ones that have run out
    assert not yt.ready(("firefox", None))
    _firefox(tmp_path / "e", SIGNED_IN, where="^userContextId=2", version=15).close()  # in a container, an older Firefox
    assert yt.ready(("firefox", None))


def test_a_cookies_txt_file_is_only_read(tmp_path):
    from yt_dlp.cookies import YoutubeDLCookieJar

    from musiclib import youtube_login as yt

    path = tmp_path / "cookies.txt"
    good = yt.as_text([yt.Cookie(".youtube.com", n, v, "/", 4_000_000_000, True) for n, v in SIGNED_IN.items()])
    path.write_text("\n".join(good.splitlines()[1:]).replace(".youtube.com", "#HttpOnly_.youtube.com", 1), encoding="utf-8")
    was = path.read_bytes()
    assert yt.ready((None, str(path)))  # also without the first line that yt-dlp asks for
    jar = YoutubeDLCookieJar(yt.ydl_opts(None, str(path))["cookiefile"])
    jar.load()
    jar.save()
    assert {c.name for c in jar} == set(SIGNED_IN) and path.read_bytes() == was
    path.write_text('[{"name": "LOGIN_INFO"}]', encoding="utf-8")
    assert not yt.ready((None, str(path))) and not yt.ready((None, str(tmp_path / "no.txt"))) and not yt.ready(None)


def test_your_sign_in_is_used_only_when_youtube_asks(tmp_path, monkeypatch):
    from musiclib import youtube_login as yt

    assert yt.asks(BOT) and not yt.asks("Private video. Sign in if you've been granted access to this video")
    assert download.failure_reason(BOT) == "YouTube asks for a sign-in (bot check)"
    assert yt.asks(download.failure_reason(BOT))
    assert download.failure_reason("ERROR: [youtube] abc: Strange. Use --cookies to") == "Strange."
    lib_, tried, there = _lib(), [], []
    monkeypatch.setattr(yt, "ready", lambda pair: bool(there) and pair == ("firefox", None))
    wants = {"a": BOT, "b": None, "age": "Sign in to confirm your age. Use --cookies"}

    def fetch(row, dest, stem, attempt, *a):
        tried.append((row["title"], attempt[0] or attempt[1]))
        if wants[row["title"]] and attempt == (None, None):
            raise RuntimeError(wants[row["title"]])
        (dest / f"{stem}.mp3").write_bytes(b"x")

    monkeypatch.setattr(download, "_fetch", fetch)
    monkeypatch.setattr(download.tags, "write_tags", lambda *a, **k: [])
    monkeypatch.chdir(tmp_path)

    def get(*titles):
        tried.clear()
        lib_.conn.execute("DELETE FROM tracks")
        for t in titles:
            lib_.upsert_track("A", t)
        shutil.rmtree(tmp_path / "out", ignore_errors=True)
        return download.download_missing(lib_, tmp_path / "out", workers=1, progress=lambda m: None)

    assert len(get("a", "b")[1]) == 1 and sorted(tried) == [("a", None), ("b", None)]  # not signed in: nothing to try
    there.append(1)
    assert get("a", "b")[0] == 2 and tried[:2] == [("a", None), ("a", "firefox")]
    assert get("age", "b")[0] == 2 and ("b", None) in tried and ("b", "firefox") not in tried  # only that video needed it
    lib_.set_setting(yt.SETTING, yt.NEVER)
    assert len(get("a")[1]) == 1 and tried == [("a", None)]
    lib_.set_setting(yt.SETTING, "file:c.txt")
    monkeypatch.setattr(yt, "ready", lambda pair: pair == (None, "c.txt"))
    assert get("a")[0] == 1 and tried == [("a", None), ("a", "c.txt")]


def test_a_youtube_playlist_that_asks_for_a_sign_in_is_read_with_yours(monkeypatch):
    import yt_dlp

    from musiclib import importers, youtube_login as yt

    used = []

    class Fake:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def extract_info(self, url, download):
            used.append("cookiefile" in self.opts)
            if used[-1]:
                return {"title": "Mine", "entries": [{"title": "A - One", "id": "x"}]}
            self.opts["logger"].error(BOT)

    monkeypatch.setattr(yt_dlp, "YoutubeDL", Fake)
    with pytest.raises(ValueError, match="YouTube asks for a sign-in") as exc:
        importers.read_youtube_playlist("url")
    assert yt.asks(exc.value) and "--cookies" not in str(exc.value) and used == [False]
    monkeypatch.setattr(yt, "firefox_cookies", lambda: [yt.Cookie(".youtube.com", n, v, "/", None, True) for n, v in SIGNED_IN.items()])
    assert importers.read_youtube_playlist("url")["name"] == "Mine" and used == [False, False, True]
    with pytest.raises(ValueError, match="sign-in"):
        importers.read_youtube_playlist("url", yt.NEVER)


def test_a_refused_download_leads_to_the_sign_in_and_back(tmp_path, make_app, monkeypatch):
    from tkinter import filedialog, messagebox

    from musiclib import youtube_login as yt
    from musiclib.ui import youtube_sign_in

    db = tmp_path / "l.db"
    lib_ = Library(db)
    for t in ("One", "Two"):
        lib_.upsert_track("Drizzy", t)
    lib_.conn.commit()
    lib_.close()
    profile, opened, asked = tmp_path / "firefox" / "x", [], []
    monkeypatch.setattr(yt, "_firefox_dirs", lambda: [tmp_path / "firefox"])
    monkeypatch.setattr(yt, "firefox_program", lambda: "firefox")
    monkeypatch.setattr(yt, "open_firefox", lambda: opened.append(1))
    monkeypatch.setattr(youtube_sign_in, "LOOK_EVERY", 30)
    monkeypatch.setattr(messagebox, "askyesno", lambda title, text, **kw: asked.append(text) or True)
    monkeypatch.setattr(messagebox, "showinfo", lambda title, text, **kw: asked.append(text))
    monkeypatch.setattr(filedialog, "askdirectory", lambda **kw: str(tmp_path / "out"))
    monkeypatch.chdir(tmp_path)

    def fetch(row, dest, stem, attempt, *a):
        if row["title"] == "One" and attempt != ("firefox", None):
            raise RuntimeError(BOT)
        _mp3(dest / f"{stem}.mp3")

    monkeypatch.setattr(download, "_fetch", fetch)
    app = make_app(db)
    app.download(app.lib.tracks())
    assert _wait_until(app, lambda: app._failed_window)
    w = app._failed_window
    text = " ".join(_texts(w["win"]))
    assert "1 song downloaded, 1 not" in text and "YouTube asks for a sign-in for 1 of them" in text and "--cookies" not in text
    assert w["tree"].item("0", "values") == ("Drizzy", "One", "YouTube asks for a sign-in (bot check)")
    w["copy"]()
    assert app.clipboard_get().startswith("Drizzy - One: YouTube asks")

    w["sign_in"]()
    s = app._sign_in_window
    assert not w["win"].winfo_exists() and s["way"].get() == "firefox" and s["again"].instate(["disabled"])
    assert "Not signed in" in s["said"]["firefox"].get()
    s["open"]()
    assert opened and "Waiting" in s["said"]["firefox"].get()
    firefox = _firefox(profile, SIGNED_IN)  # you sign in there, and the window notices
    assert _wait_until(app, lambda: "Signed in" in s["said"]["firefox"].get() and s["again"].instate(["!disabled"]))
    asked.clear()
    s["again"].invoke()
    assert _wait_until(app, lambda: asked) and asked == ["1 song downloaded."] and app._sign_in_window is None
    assert (tmp_path / "out" / "Drizzy - One.mp3").exists()
    firefox.close()

    app.youtube_sign_in()  # from the menu: the other choices
    s = app._sign_in_window
    assert "again" not in s
    s["way"].set("never")
    s["save"]()
    assert yt.choice(app.lib) == yt.NEVER and not s["ready"]
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: "")
    s["way"].set("file")
    s["save"]()  # no file chosen: as it was
    assert s["way"].get() == "never" and yt.choice(app.lib) == yt.NEVER
    (tmp_path / "c.txt").write_text("nothing", encoding="utf-8")
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(tmp_path / "c.txt"))
    s["choose"]()
    assert yt.choice(app.lib) == f"file:{tmp_path / 'c.txt'}" and "No YouTube sign-in" in s["said"]["file"].get()
    s["win"].destroy()

    monkeypatch.setattr(app, "youtube_sign_in", lambda: opened.append("window"))
    asked.clear()
    app._handle("error", "Importing youtube", f"Could not read it: {download.failure_reason(BOT)}", None)
    assert "Set that up now?" in asked[0] and opened[-1] == "window" and not app.errors.count


def test_download_track_falls_through_attempts_until_one_works(tmp_path, monkeypatch):
    """Chrome cookies undecryptable -> 403 with other cookies -> works without cookies."""
    row = {"artist": "A", "title": "T", "youtube_url": "https://youtu.be/x", "duration": None, "id": 1, "key": "a|t"}
    tried = []

    def fake_fetch(r, dest, stem, attempt, embed_art):
        tried.append(attempt)
        if attempt == ("chrome", None):
            raise RuntimeError("ERROR: Failed to decrypt with DPAPI")
        if attempt == ("firefox", None):
            raise RuntimeError("unable to download video data: HTTP Error 403: Forbidden")
        (dest / f"{stem}.mp3").write_bytes(b"x")

    monkeypatch.setattr(download, "_fetch", fake_fetch)
    monkeypatch.setattr(download.tags, "write_tags", lambda *a, **k: [])
    strategy = download.CookieStrategy("chrome", None, auto=True, extra_files=[])
    assert download.download_track(row, tmp_path, strategy=strategy).endswith("A - T.mp3")
    assert tried == [("chrome", None), (None, None)]          # worked before Firefox was needed
    assert strategy.snapshot()[0] == (None, None)             # and the winner is remembered

    # a real failure (not cookie related) is not retried with other cookies
    tried.clear()
    monkeypatch.setattr(download.resolver, "search_youtube", lambda *a: [])
    monkeypatch.setattr(download, "_fetch", lambda *a: tried.append(a[3]) or (_ for _ in ()).throw(RuntimeError("Video unavailable")))
    with pytest.raises(RuntimeError, match="unavailable"):
        download.download_track({**row, "title": "U"}, tmp_path, strategy=download.CookieStrategy("chrome", auto=True, extra_files=[]))
    assert len(tried) == 1   # no cookie hopping, and no second try without artwork


def _found(*videos):
    """Search results: (id, title, seconds, channel)."""
    return lambda row, *a, **k: [dict(id=i, title=t, duration=d, channel=c) for i, t, d, c in videos]


def test_other_videos_are_tried_only_if_they_are_the_same_song():
    from musiclib import resolver

    ids = lambda row, *videos: [e["id"] for e in resolver.good_ones(row, _found(*videos)(row))]  # noqa: E731
    row = {"artist": "Teapots", "title": "Purple Tune", "duration": None}
    videos = [("clip", "Teapots - Purple Tune (Official Video)", 204, "Teapots"), ("a", "Teapots - Purple Tune", 255, "Harry"),
              ("live", "Teapots - Purple Tune (Roseland NYC)", 250, "Bram"), ("twice", "Purple Purple Tune", 248, "Teapots"),
              ("b", "Purple Tune", 254, "Teapots"), ("cover", "Purple Tune", 254, "Some Singer"), ("c", "Teapots – Purple Tune HQ", 249, "X")]
    got = ids(row, *videos)
    assert got[0] == "clip" and set(got[1:]) == {"a", "b", "c"}  # the length most of them have
    assert set(ids({**row, "duration": 204}, *videos)) == {"clip"}  # its length is known: no other fits
    assert ids(row, ("no", "Something else", 200, "Y")) == []


def test_a_refused_video_gives_way_to_another_and_the_sign_in_comes_last(tmp_path, monkeypatch):
    from musiclib import resolver, updates, youtube_login as yt

    monkeypatch.setattr(resolver, "search_youtube", lambda row, *a, **k: _found(
        *((i, f"A - {row['title']}", 200, "A") for i in ("one", "two")))(row))
    monkeypatch.setattr(yt, "ready", lambda pair: pair == ("firefox", None))
    monkeypatch.setattr(download.tags, "write_tags", lambda *a, **k: [])
    monkeypatch.chdir(tmp_path)
    tried, says = [], {}

    def fetch(row, dest, stem, attempt, *a):
        key = (row["youtube_url"][-3:], attempt[0])
        tried.append(key)
        if key in says:
            raise RuntimeError(says[key])
        (dest / f"{stem}.mp3").write_bytes(b"x")

    monkeypatch.setattr(download, "_fetch", fetch)
    strategy = download.CookieStrategy(auto=True, extra_files=[])

    def get(title, url=None, **refusals):
        tried.clear()
        says.clear()
        says.update({(k[:3], "firefox" if k.endswith("_signed") else None): v for k, v in refusals.items()})
        return download.download_track(dict(artist="A", title=title, youtube_url=url, duration=200), tmp_path, strategy=strategy)

    get("1", one=BOT)  # the next good one, without your sign-in
    assert tried == [("one", None), ("two", None)]
    get("2", url="https://youtu.be/old", old="Private video")  # its own link is dead: the search
    assert tried == [("old", None), ("one", None)]
    for n in range(strategy.IN_A_ROW):  # all refused: your sign-in, for the best one
        get(f"3{n}", one=BOT, two=BOT)
        assert tried == [("one", None), ("two", None), ("one", "firefox")]
    get("4")
    assert tried == [("one", "firefox")]  # needed for several in a row: first, from now on
    with pytest.raises(OSError):  # not about the video: no other is tried
        monkeypatch.setattr(download, "_fetch", lambda *a: (_ for _ in ()).throw(OSError("no internet")))
        get("6")
    monkeypatch.setattr(download, "_fetch", fetch)

    # with the sign-in YouTube gives no sound: without Deno that is why, and it is not tried for the other songs
    gone = "ERROR: [youtube] one: Requested format is not available. Use --list-formats"
    strategy = download.CookieStrategy(auto=True, extra_files=[])
    monkeypatch.setattr(updates, "deno", lambda: None)
    for title, calls in (("7", 3), ("8", 2)):
        with pytest.raises(RuntimeError) as exc:
            get(title, one=BOT, two=BOT, one_signed=gone)
        assert download.needs_deno(exc.value) and not yt.asks(exc.value) and len(tried) == calls
    assert "Deno" in download.failure_reason(exc.value) and "no sound" in download.failure_reason(gone)
    get("9", one=BOT)
    assert tried == [("one", None), ("two", None)]
    monkeypatch.setattr(updates, "deno", lambda: "deno")
    with pytest.raises(RuntimeError, match="not a bot"):
        get("10", one=BOT, two=BOT, one_signed=gone)


def test_the_window_of_failed_songs_offers_the_helper_program(tmp_path, make_app, monkeypatch):
    from tkinter import messagebox

    from musiclib import updates, youtube_login as yt

    db = tmp_path / "l.db"
    Library(db).close()
    app = make_app(db)
    asked, again, here = [], [], []
    monkeypatch.setattr(updates, "deno", lambda: "deno" if here else None)
    monkeypatch.setattr(updates, "install_deno", lambda: here.append(1) and False)
    monkeypatch.setattr(yt, "ready", lambda pair: True)
    monkeypatch.setattr(messagebox, "askyesno", lambda title, text, **kw: asked.append(text) or len(asked) > 1)
    failed = [{"artist": "A", "title": "One", "error": download.NEEDS_DENO}]
    app.show_failed("1 not", failed, lambda: again.append(1))
    w = app._failed_window
    assert w["sign_in"] is None and "musiclib has yours" in " ".join(_texts(w["win"]))
    w["get_deno"]()  # "No"
    assert "pypi.org" in asked[0] and not here and not app.busy
    app.youtube_sign_in()
    s = app._sign_in_window
    app.update()
    assert s["helper"].winfo_manager() and "Nothing else" not in s["said"]["firefox"].get()
    s["win"].destroy()
    w["get_deno"]()
    assert _wait_until(app, lambda: again, 5) and here and not w["win"].winfo_exists()
    app.show_failed("1 not", failed, lambda: None)
    assert app._failed_window["get_deno"] is None  # it is there now
    app.youtube_sign_in()
    s = app._sign_in_window
    assert not s["helper"].winfo_manager() and "Nothing else to do" in s["said"]["firefox"].get()
    s["win"].destroy()


# --- discord rich presence -------------------------------------------------------------------------------------
class FakeClient:
    """Stands in for pypresence; records what Discord would have been told."""
    log = []
    fail_connect = None

    def __init__(self, client_id):
        self.client_id = client_id

    def connect(self):
        if FakeClient.fail_connect:
            raise FakeClient.fail_connect
        FakeClient.log.append(("connect", self.client_id))

    def update(self, **kw):
        FakeClient.log.append(("update", kw))

    def clear(self):
        FakeClient.log.append(("clear",))

    def close(self):
        FakeClient.log.append(("close",))


class DiscordNotFound(Exception):
    pass


class InvalidID(Exception):
    pass


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def updates():
    return [e[1] for e in FakeClient.log if e[0] == "update"]


@pytest.fixture
def fake_discord():
    FakeClient.log, FakeClient.fail_connect = [], None
    return FakeClient


def row(title="Song", artist="Band"):
    return {"title": title, "artist": artist}


def test_build_activity_shapes():
    from musiclib.presence import build_activity

    a = build_activity(row(), "playing", position=30.0, duration=200.0, now=1000.0)
    assert a == {"details": "Song", "state": "Band", "start": 970, "end": 1170}
    assert "start" not in build_activity(row(), "paused", 30, 200, 1000.0)
    assert build_activity(row(), "paused", 30, 200, 1000.0)["state"] == "Band (paused)"
    assert build_activity(row(), "stopped") is None and build_activity(None, "playing") is None
    assert "end" not in build_activity(row(), "playing", 0, None, 1000.0)          # unknown length: no countdown
    assert build_activity(row(artist=""), "playing", now=5.0)["state"] == "Unknown artist"
    long = build_activity(row("x" * 500), "playing", now=5.0)["details"]
    assert len(long) == 128 and long.endswith("…")
    assert len(build_activity(row("A"), "playing", now=5.0)["details"]) == 2        # Discord minimum is 2 characters
    assert build_activity(row(), "playing", now=5.0, large_image="cover")["large_image"] == "cover"
    leak = str(build_activity({"title": "T", "artist": "A", "local_path": "C:/secret/x.mp3"}, "playing", now=5.0))
    assert "secret" not in leak                                                      # no file paths ever


def test_presence_sends_first_update_immediately_then_coalesces(fake_discord):
    from musiclib.presence import CONNECTED, Presence

    p = Presence("123", min_interval=0.3, factory=fake_discord)
    p.start()
    try:
        p.update(row("One"), "playing", 0, 100)
        assert wait_for(lambda: len(updates()) == 1) and updates()[0]["details"] == "One"
        for t in ("Two", "Three", "Four"):          # a burst inside the rate-limit window
            p.update(row(t), "playing", 0, 100)
        assert wait_for(lambda: len(updates()) == 2)
        assert updates()[1]["details"] == "Four"    # only the latest state is sent
        time.sleep(0.4)
        assert len(updates()) == 2 and p.status == CONNECTED
    finally:
        p.stop()
    assert ("clear",) in FakeClient.log             # leaving clears the activity


def test_presence_clear_is_immediate_and_stop_without_connection_is_quiet(fake_discord):
    from musiclib.presence import Presence

    p = Presence("123", min_interval=60.0, factory=fake_discord)
    p.start()
    try:
        p.update(row(), "playing", 0, 100)
        assert wait_for(lambda: len(updates()) == 1)
        p.clear()                                    # playback stopped: not held back by the 60 s limit
        assert wait_for(lambda: ("clear",) in FakeClient.log)
    finally:
        p.stop()
    FakeClient.log.clear()
    q = Presence("123", factory=fake_discord)
    q.start()
    q.clear()                                        # never connected: nothing to clear, no connection attempt
    q.stop()
    assert FakeClient.log == []


def test_presence_when_discord_is_not_running_retries_then_recovers(fake_discord):
    from musiclib.presence import NOT_RUNNING, Presence

    FakeClient.fail_connect = DiscordNotFound()
    p = Presence("123", min_interval=0.0, retry_interval=0.2, factory=fake_discord)
    p.start()
    try:
        p.update(row(), "playing", 0, 100)
        assert wait_for(lambda: p.status == NOT_RUNNING)
        assert updates() == []
        FakeClient.fail_connect = None               # the user starts Discord
        assert wait_for(lambda: len(updates()) == 1, timeout=3)   # the pending state is delivered
        assert p.status == "connected"
    finally:
        p.stop()


def test_presence_bad_id_or_missing_library_stops_retrying(fake_discord):
    from musiclib.presence import BAD_ID, NO_LIBRARY, Presence

    FakeClient.fail_connect = InvalidID()
    p = Presence("nope", min_interval=0.0, retry_interval=0.05, factory=fake_discord)
    p.start()
    try:
        p.update(row(), "playing", 0, 10)
        assert wait_for(lambda: p.status == BAD_ID)
        FakeClient.log.clear()
        time.sleep(0.3)
        assert FakeClient.log == []                  # no retry storm against a bad ID
    finally:
        p.stop()

    def no_library(client_id):
        raise ImportError("pypresence")

    q = Presence("123", factory=no_library)
    q.start()
    try:
        q.update(row(), "playing", 0, 10)
        assert wait_for(lambda: q.status == NO_LIBRARY)
    finally:
        q.stop()
    assert Presence(None, factory=fake_discord).status == "off"
    r = Presence(None, factory=fake_discord)         # no Application ID configured
    r.start()
    try:
        r.update(row(), "playing", 0, 10)
        assert wait_for(lambda: r.status == BAD_ID)
    finally:
        r.stop()


def test_presence_ignores_updates_while_off(fake_discord):
    from musiclib.presence import Presence

    p = Presence("123", factory=fake_discord)
    p.update(row(), "playing", 0, 10)               # not started: must not connect or queue anything
    time.sleep(0.1)
    assert FakeClient.log == []


# --- filenames from yt-dlp and relinking loose files ---------------------------
_lib = lib


def test_strip_video_id_keeps_real_words():
    from musiclib.normalize import clean_title, split_filename, strip_video_id

    assert strip_video_id("alt-J (∆) Breezeblocks [rVeMiVU77wo]") == "alt-J (∆) Breezeblocks"
    assert strip_video_id("Song [Remastered]") == "Song [Remastered]"  # 11 letters, not an id
    assert strip_video_id("Song [Live Album]") == "Song [Live Album]"
    assert split_filename("Pink Floyd - Time [T13se_2A7c8]") == ("Pink Floyd", "Time")
    assert clean_title("O Terno", "O Terno - Tic Tac") == "Tic Tac"
    assert clean_title("O Terno", "Tic Tac") == "Tic Tac"


def test_scan_matches_artistless_file_with_video_id(tmp_path):
    lib = _lib()
    from musiclib import files

    lib.upsert_track("alt-J", "Breezeblocks")
    (tmp_path / "alt-J (∆) Breezeblocks [rVeMiVU77wo].mp3").write_bytes(b"x")
    out = files.scan_folder(lib, tmp_path)
    # mutagen cannot read the fake file, so the name alone must be enough
    assert out["fuzzy"] == 1 and out["orphans"] == 0
    assert lib.conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 1
    assert lib.conn.execute("SELECT local_path FROM tracks").fetchone()[0].endswith("[rVeMiVU77wo].mp3")


def test_scan_does_not_match_a_different_part(tmp_path):
    lib = _lib()
    from musiclib import files

    lib.upsert_track("Artist", "Song Part 1")
    (tmp_path / "Artist - Song Part 2.mp3").write_bytes(b"x")
    out = files.scan_folder(lib, tmp_path)
    assert out["fuzzy"] == 0 and out["orphans"] == 1


def test_relink_merges_loose_orphans():
    lib = _lib()
    from musiclib import files

    pid = lib.upsert_playlist("Mix")
    lib.link(pid, lib.upsert_track("alt-J", "Breezeblocks", url="https://open.spotify.com/track/1"))
    orphan = lib.upsert_track("", "alt-J (∆) Breezeblocks [rVeMiVU77wo]", local_path="/m/alt-J (∆) Breezeblocks [rVeMiVU77wo].mp3")
    lib.upsert_track("Artist", "Unrelated", local_path="/m/Artist - Unrelated.mp3")  # a real orphan stays
    lib.conn.execute("UPDATE tracks SET play_count=3 WHERE id=?", (orphan,))
    found = files.find_relinks(lib)
    assert [(o["id"], t["title"]) for o, t, _ in found] == [(orphan, "Breezeblocks")]
    assert files.apply_relinks(lib, found) == 1
    row = lib.conn.execute("SELECT * FROM tracks WHERE title='Breezeblocks'").fetchone()
    assert row["local_path"].endswith("[rVeMiVU77wo].mp3") and row["play_count"] == 3
    assert lib.conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 2
    assert files.find_relinks(lib) == []


def test_a_file_that_names_more_artists_is_the_same_song(tmp_path):
    from musiclib import files
    from musiclib.normalize import artist_names, same_artists

    assert artist_names("Serpente Sapiente/Sujoground") == artist_names("Serpente Sapiente, SUJOGROUND")
    assert artist_names("A feat. B") == artist_names("A (ft. B)") == artist_names("A & B") == ["a", "b"]
    assert artist_names("Various Artists/A") == ["a"] and artist_names("") == artist_names("Various Artists") == []
    assert artist_names("Daft Punk") == ["daft punk"] and artist_names("Featherweight") == ["featherweight"]
    same = lambda a, b: same_artists(artist_names(a), artist_names(b))  # noqa: E731
    assert same("A", "A/B") and same("A, C, B", "A & B") and not same("A/B", "A/C") and not same("", "")
    assert not same("Frank Sinatra", "Luciano Pavarotti & Frank Sinatra")  # a duet of somebody else's

    lib = _lib()
    pid = lib.upsert_playlist("Mix")
    for artist, title in (("Serpente Sapiente", "INTRO"), ("Serpente Sapiente", "OUTRO"), ("Serpente Sapiente", "NAVIOS"),
                          ("Gorillaz, Del The Funky Homosapien", "Clint Eastwood"), ("Frank Sinatra", "My Way")):
        lib.link(pid, lib.upsert_track(artist, title))
    lib.conn.execute("UPDATE tracks SET duration=300 WHERE title='NAVIOS'")
    loose = [lib.upsert_track(artist, title, local_path=f"/m/{title}.mp3", duration=100) for artist, title in (
        ("Serpente Sapiente/Sujoground", "INTRO"), ("Serpente Sapiente/Sujoground", "NAVIOS"),
        ("Gorillaz", "Clint Eastwood"), ("Luciano Pavarotti & Frank Sinatra", "My Way"))]
    found = files.find_relinks(lib)
    assert [(o["id"], t["title"]) for o, t, _ in found] == [(loose[0], "INTRO"), (loose[2], "Clint Eastwood")]

    # a scan does the same with a new file, and an exact name still goes first
    lib = _lib()
    few, all_ = lib.upsert_track("Serpente Sapiente", "OUTRO"), lib.upsert_track("Serpente Sapiente, Sujoground, X", "OUTRO")
    (tmp_path / "Serpente Sapiente, Sujoground - OUTRO.mp3").write_bytes(b"x")
    (tmp_path / "Serpente Sapiente - OUTRO.mp3").write_bytes(b"x")
    out = files.scan_folder(lib, tmp_path)
    assert (out["matched"], out["fuzzy"], out["orphans"]) == (1, 1, 0)
    paths = {r["id"]: os.path.basename(r["local_path"]) for r in lib.conn.execute("SELECT * FROM tracks")}
    assert paths == {few: "Serpente Sapiente - OUTRO.mp3", all_: "Serpente Sapiente, Sujoground - OUTRO.mp3"}


# --- audio output selection --------------------------------------------------------
def test_player_switches_output_device_and_keeps_playing(tmp_path, monkeypatch):
    import pygame

    from musiclib.player import Player

    opened = []
    real_init = pygame.mixer.init

    def fake_init(*a, devicename=None, **kw):
        if devicename == "Broken":
            raise pygame.error("no such device")
        opened.append(devicename)
        return real_init(*a, **kw)  # the dummy driver ignores the name

    monkeypatch.setattr(pygame.mixer, "init", fake_init)
    l = lib()
    _wav(tmp_path / "a.wav", 5.0)
    l.upsert_track("T", "a", local_path=str(tmp_path / "a.wav"), duration=5.0)
    p = Player()
    p.volume = 0.0
    p.set_queue(l.tracks())
    p.pause()
    p.set_device("Headphones")
    assert p.device == "Headphones" and opened[-1] == "Headphones"
    assert p.current is not None and p.paused  # same track, still paused
    with pytest.raises(pygame.error):
        p.set_device("Broken")
    assert p.device == "Headphones" and p.current is not None  # previous device restored
    p.set_device(None)
    assert p.device is None and opened[-1] is None
    p.close()


def test_player_falls_back_to_default_when_saved_device_is_gone(monkeypatch):
    import pygame

    from musiclib.player import Player

    real_init = pygame.mixer.init

    def fake_init(*a, devicename=None, **kw):
        if devicename:
            raise pygame.error("gone")
        return real_init(*a, **kw)

    monkeypatch.setattr(pygame.mixer, "init", fake_init)
    p = Player()
    p.device = "Unplugged DAC"
    p._mixer()
    assert p.device is None and p._ready
    p.close()


# --- playlists you make yourself ---------------------------------------------------
def test_manual_playlists():
    l = lib()
    a = l.upsert_track("A", "One")
    b = l.upsert_track("B", "Two")
    pid = l.create_playlist("  Road   trip ", [a])
    assert l.playlist_id("Road trip") == pid and l.is_manual("Road trip") and l.manual_playlists() == ["Road trip"]
    assert l.add_to_playlist("Road trip", [a, b, b]) == 1            # a was already there, b counted once
    assert {r["title"] for r in l.tracks(playlist="Road trip")} == {"One", "Two"}
    assert l.remove_from_playlist("Road trip", [a, 9999]) == 1
    l.rename_playlist("Road trip", "Trip")
    assert l.playlist_id("Road trip") is None and l.playlist_id("Trip") == pid
    for bad in ("", "   ", "Trip", "\u2605 Smart"):                  # empty, taken, clashes with the smart prefix
        with pytest.raises(ValueError):
            l.create_playlist(bad)
    l.delete_playlist("Trip")
    assert l.playlist_id("Trip") is None and l.stats()["tracks"] == 2   # songs survive


def test_imported_playlists_cannot_be_edited():
    l = lib()
    l.add_playlist("Mirror", [{"artist": "A", "title": "One"}], source="Spotify", url="https://open.spotify.com/playlist/x")
    tid = l.upsert_track("B", "Two")
    for call in (lambda: l.add_to_playlist("Mirror", [tid]), lambda: l.remove_from_playlist("Mirror", [tid]),
                 lambda: l.rename_playlist("Mirror", "X"), lambda: l.add_to_playlist("Nope", [tid])):
        with pytest.raises(ValueError):
            call()
    assert len(l.tracks(playlist="Mirror")) == 1


def test_any_playlist_can_be_deleted_its_songs_stay_and_the_files_only_it_has_are_told_apart(tmp_path):
    l = lib()
    l.add_playlist("Mirror", [{"artist": "A", "title": "One"}, {"artist": "B", "title": "Two"},
                              {"artist": "C", "title": "Three"}], source="Spotify", url="https://open.spotify.com/playlist/x")
    one, two = l.track_id("A", "One"), l.track_id("B", "Two")
    for tid, name in ((one, "one.mp3"), (two, "two.mp3")):
        l.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (str(tmp_path / name), tid))
    l.create_playlist("Mine", [two])
    # Two is in Mine too, Three has no file: only One's file is Mirror's alone
    assert l.playlist_files("Mirror") == ({one: str(tmp_path / "one.mp3")}, 1)
    assert l.playlist_files("Mine") == ({}, 1) and l.playlist_files("Nope") == ({}, 0)
    l.delete_playlist("Mirror")                                         # imported: it can go too
    assert l.playlist_id("Mirror") is None and l.stats()["tracks"] == 3  # its songs stay
    assert [r["title"] for r in l.tracks(playlist="Mine")] == ["Two"]
    with pytest.raises(ValueError):
        l.delete_playlist("Mirror")


def test_deleting_files_sends_them_to_the_bin_and_tells_which_stayed(tmp_path, monkeypatch):
    a, b = tmp_path / "a.mp3", tmp_path / "b é.mp3"
    a.write_bytes(b"x")
    b.write_bytes(b"y")
    binned = []

    def to_bin(paths):
        binned.append(paths)
        for p in paths:
            if not p.endswith("b é.mp3"):  # b is open in another program
                os.remove(p)

    monkeypatch.setattr(files, "_to_bin", to_bin)
    assert files.trash([str(a), str(b), str(a), str(tmp_path / "never.mp3"), None]) == [str(b)]
    assert binned == [[str(a), str(b)]] and not a.exists() and b.exists()  # once each; what is not there is skipped
    assert files.trash([str(tmp_path / "never.mp3")]) == [] and len(binned) == 1
    monkeypatch.undo()
    if os.name == "nt" and os.environ.get("CI"):  # the real Recycle Bin, on CI's throwaway Windows machines only
        c = tmp_path / "c ♪.mp3"
        c.write_bytes(b"z")
        with open(b, "rb"):                        # an open file stays where it is, and nothing waits for an answer
            assert files.trash([str(c), str(b)]) == [str(b)] and not c.exists()


# --- up next queue ------------------------------------------------------------------
def _queue_player(tmp_path, n=5, secs=5.0):
    from musiclib.player import Player

    l = lib()
    for i in range(n):
        _wav(tmp_path / f"t{i}.wav", secs)
        l.upsert_track("T", f"t{i}", local_path=str(tmp_path / f"t{i}.wav"), duration=secs)
    rows = {r["title"]: r for r in l.tracks()}
    events, queue_events = [], []
    p = Player(lambda r, s: events.append((r["title"] if r else None, s)), on_queue=lambda: queue_events.append(1))
    p.volume = 0.0
    return p, rows, events, queue_events


def test_up_next_plays_before_the_context_then_context_resumes(tmp_path):
    p, rows, events, qe = _queue_player(tmp_path)
    p.set_queue([rows["t0"], rows["t1"], rows["t2"]], 0)          # context: t0 t1 t2
    assert p.add_last([rows["t3"], rows["t4"]]) == 2 and p.add_next([rows["t4"]]) == 1
    assert [r["title"] for r in p.up_next] == ["t4", "t3", "t4"] and qe
    titles = []
    for _ in range(5):
        assert p.next()
        titles.append(p.current["title"])
    assert titles == ["t4", "t3", "t4", "t1", "t2"]               # queue first, then the context after t0
    assert p.up_next == []
    p.close()


def test_up_next_editing_and_jumping(tmp_path):
    p, rows, events, qe = _queue_player(tmp_path)
    p.set_queue([rows["t0"]], 0)
    p.add_last([rows["t1"], rows["t2"], rows["t3"]])
    assert p.move_up_next(0, 1) == 1 and [r["title"] for r in p.up_next] == ["t2", "t1", "t3"]
    assert p.move_up_next(0, -1) == 0                              # cannot move past the top
    p.remove_up_next([0])
    assert [r["title"] for r in p.up_next] == ["t1", "t3"]
    assert p.play_up_next(1) and p.current["title"] == "t3" and [r["title"] for r in p.up_next] == ["t1"]
    assert p.peek_context() is None                                # t0 was the only context track
    p.seek(1.0)                                                    # seeking keeps the queued track, not the context
    assert p.current["title"] == "t3"
    p.previous()
    assert p.current["title"] == "t3"                              # previous restarts a queued track
    p.clear_up_next()
    assert p.up_next == [] and p.add_next([{"local_path": None, "title": "x"}]) == 0   # no file: not queueable
    p.close()


def test_queue_ends_playback_when_nothing_follows(tmp_path):
    p, rows, events, qe = _queue_player(tmp_path)
    p.add_last([rows["t0"]])
    assert p.current is None and p.next() and p.current["title"] == "t0"   # nothing playing: next starts the queue
    p.stop()
    assert p.current is None
    p.close()


# --- album art for Discord -----------------------------------------------------------
def test_art_lookup_spotify_then_itunes_and_rejects_other_versions(monkeypatch):
    from musiclib import art

    art.clear_cache()
    calls = []

    def fake(url, timeout):
        calls.append(url)
        if "oembed" in url:
            return {"thumbnail_url": "https://i.scdn.co/image/abc"}
        return {"results": [
            {"artistName": "Band", "trackName": "Song (Live)", "artworkUrl100": "https://x/100x100bb.jpg", "collectionName": "Live"},
            {"artistName": "Band", "trackName": "Song", "artworkUrl100": "https://x/100x100bb.jpg", "collectionName": "Studio"},
        ]}

    monkeypatch.setattr(art, "_get_json", fake)
    assert art.lookup("Band", "Song", "https://open.spotify.com/track/abc123") == ("https://i.scdn.co/image/abc", None)
    assert art.lookup("Band", "Song") == ("https://i.scdn.co/image/abc", None)            # cached
    art.clear_cache()
    url, album = art.lookup("Band", "Song")                                               # no Spotify link: iTunes
    assert url == "https://x/512x512bb.jpg" and album == "Studio"                         # not the Live version
    art.clear_cache()
    assert art.lookup("Other Band", "Different Tune") == (None, None)   # the only hit is another song
    art.clear_cache()


def test_art_lookup_errors_are_not_remembered(monkeypatch):
    from musiclib import art

    art.clear_cache()
    state = {"fail": True}

    def fake(url, timeout):
        if state["fail"]:
            raise OSError("offline")
        return {"results": [{"artistName": "Band", "trackName": "Song", "artworkUrl100": "https://x/100x100bb.jpg"}]}

    monkeypatch.setattr(art, "_get_json", fake)
    assert art.lookup("Band", "Song") == (None, None)                 # offline: never raises
    state["fail"] = False
    assert art.lookup("Band", "Song")[0] == "https://x/512x512bb.jpg"  # next try works
    art.clear_cache()


def test_presence_adds_cover_on_the_worker_thread_and_leaks_nothing_else(fake_discord):
    from musiclib.presence import Presence

    seen = []

    def lookup(artist, title, spotify):
        seen.append((artist, title, spotify, threading.current_thread().name))
        return "https://img/cover.jpg", "The Album"

    p = Presence("123", min_interval=0.0, factory=fake_discord, art_lookup=lookup)
    p.start()
    try:
        p.update({"title": "Song", "artist": "Band", "spotify_url": "https://open.spotify.com/track/1",
                  "local_path": "C:/secret/x.mp3"}, "playing", 0, 100)
        assert wait_for(lambda: len(updates()) == 1)
    finally:
        p.stop()
    sent = updates()[0]
    assert sent["large_image"] == "https://img/cover.jpg" and sent["large_text"] == "The Album"
    assert "_art" not in sent and "secret" not in str(sent)
    assert seen == [("Band", "Song", "https://open.spotify.com/track/1", "discord-presence")]


def test_presence_without_cover_or_lookup_is_unchanged(fake_discord):
    from musiclib.presence import Presence

    p = Presence("123", min_interval=0.0, factory=fake_discord, art_lookup=lambda *a: (None, None), large_image="logo")
    p.start()
    try:
        p.update(row(), "playing", 0, 100)
        assert wait_for(lambda: len(updates()) == 1)
    finally:
        p.stop()
    assert updates()[0]["large_image"] == "logo"                      # falls back to the configured image


# --- progress and cancelling --------------------------------------------------------
def test_download_reports_counts_and_cancel_skips_the_rest(monkeypatch, tmp_path):
    l = lib()
    for i in range(6):
        l.upsert_track("A", f"s{i}")
    cancel = threading.Event()
    counts = []

    def fake_download(row, dest, **kw):
        time.sleep(0.05)  # real downloads take a while; later tracks must still be waiting when cancel is set
        if row["title"] == "s1":
            raise RuntimeError("boom")
        return str(tmp_path / f"{row['title']}.mp3")

    monkeypatch.setattr(download, "download_track", fake_download)

    def on_count(done, total):
        counts.append((done, total))
        if done == 2:
            cancel.set()

    log = tmp_path / "failed.json"
    ok, failed = download.download_missing(l, tmp_path, workers=1, failed_log=str(log), progress=lambda m: None,
                                           on_count=on_count, cancel=cancel)
    assert counts[0] == (1, 6) and counts[-1][0] < 6       # stopped before the end
    assert ok + len(failed) == counts[-1][0] and len(failed) == 1
    assert [e["title"] for e in download.load_failed(log)] == ["s1"]   # cancelled tracks are not logged as failures


def test_download_without_progress_arguments_still_works(monkeypatch, tmp_path):
    l = lib()
    l.upsert_track("A", "x")
    monkeypatch.setattr(download, "download_track", lambda row, dest, **kw: str(tmp_path / "x.mp3"))
    assert download.download_missing(l, tmp_path, workers=1, progress=lambda m: None) == (1, [])


def test_scan_reports_counts_and_can_be_cancelled(tmp_path):
    from musiclib import files

    for i in range(5):
        (tmp_path / f"Artist - Song {i}.mp3").write_bytes(b"x")
    l = lib()
    counts = []
    out = files.scan_folder(l, tmp_path, on_count=lambda d, t: counts.append((d, t)))
    assert out["orphans"] == 5 and counts[0] == (0, 5) and len(counts) == 5
    cancel = threading.Event()
    l2 = lib()
    out = files.scan_folder(l2, tmp_path, cancel=cancel, on_count=lambda d, t: cancel.set() if d == 2 else None)
    assert out["cancelled"] is True and 0 < out["orphans"] < 5
    assert l2.stats()["tracks"] == out["orphans"]                       # what was done is kept


# --- global hotkeys --------------------------------------------------------------------
def test_hotkeys_table_matches_the_documented_keys():
    from musiclib import hotkeys

    assert {a: k for a, k, _ in hotkeys.KEYS} == {"play_pause": "Up", "next": "Right", "previous": "Left", "random": "Down"}
    assert len({vk for _, _, vk in hotkeys.KEYS}) == 4
    assert hotkeys.combo("Up") == "Ctrl+Alt+Up"


@pytest.mark.skipif(os.name != "nt", reason="RegisterHotKey is a Windows API")
def test_hotkeys_register_dispatch_and_release():
    import ctypes

    from musiclib import hotkeys

    got = []
    h = hotkeys.GlobalHotkeys(got.append)
    h.start()
    try:
        assert len(h.registered) + len(h.failed) == 4          # every key is either active or reported as taken
        ctypes.windll.user32.PostThreadMessageW(h._thread_id, hotkeys.WM_HOTKEY, 2, 0)   # what Windows posts for id 2
        if "Ctrl+Alt+Right" in h.registered:
            assert wait_for(lambda: got == ["next"])
        ctypes.windll.user32.PostThreadMessageW(h._thread_id, hotkeys.WM_HOTKEY, 99, 0)  # unknown id: ignored
    finally:
        h.stop()
    assert not h.running and h.registered == []


def test_hotkeys_do_nothing_where_unsupported(monkeypatch):
    from musiclib import hotkeys

    monkeypatch.setattr(hotkeys, "supported", lambda: False)
    h = hotkeys.GlobalHotkeys(lambda a: None)
    assert h.start() is False and not h.running
    h.stop()


# --- playlist order -----------------------------------------------------------------------
def _ordered_playlist(n=5):
    l = lib()
    ids = [l.upsert_track("A", f"s{i}") for i in range(n)]
    l.create_playlist("Mix", ids)
    return l, ids


def test_playlist_keeps_the_order_songs_were_added_in():
    l, ids = _ordered_playlist()
    assert l.playlist_order("Mix") == ids
    assert [r["title"] for r in l.tracks(playlist="Mix")] == [f"s{i}" for i in range(5)]   # not sorted by name
    assert [r["position"] for r in l.tracks(playlist="Mix")] == [1, 2, 3, 4, 5]
    late = l.upsert_track("A", "late")
    l.add_to_playlist("Mix", [late, ids[0]])                         # already there: keeps its place
    assert l.playlist_order("Mix") == ids + [late]
    l.remove_from_playlist("Mix", [ids[1]])
    assert l.playlist_order("Mix") == [ids[0]] + ids[2:] + [late]


def test_move_in_playlist():
    l, ids = _ordered_playlist()
    a, b, c, d, e = ids
    assert l.move_in_playlist("Mix", [c], a) is True and l.playlist_order("Mix") == [c, a, b, d, e]
    assert l.move_in_playlist("Mix", [b, d], None) and l.playlist_order("Mix") == [c, a, e, b, d]   # to the end
    l2, (a, b, c, d, e) = _ordered_playlist()
    assert l2.move_in_playlist("Mix", [e, c], b) and l2.playlist_order("Mix") == [a, c, e, b, d]    # block keeps its order
    assert l2.move_in_playlist("Mix", [a], a) is False             # dropped on itself: nothing to do
    assert l2.move_in_playlist("Mix", [c, e], c) is False          # in front of itself: still in place
    assert l2.move_in_playlist("Mix", [999], a) is False           # unknown track
    assert l2.playlist_order("Mix") == [a, c, e, b, d]
    assert sorted(r["position"] for r in l2.tracks(playlist="Mix")) == [1, 2, 3, 4, 5]


def test_imported_playlists_cannot_be_reordered_and_keep_their_online_order():
    l = lib()
    l.add_playlist("Mirror", [{"artist": "Z", "title": "first"}, {"artist": "A", "title": "second"}], source="Spotify")
    assert [r["title"] for r in l.tracks(playlist="Mirror")] == ["first", "second"]   # online order, not A-Z
    with pytest.raises(ValueError):
        l.move_in_playlist("Mirror", [1], None)


def test_merging_duplicates_keeps_the_place_in_the_playlist():
    l, ids = _ordered_playlist(3)                                   # Mix: s0 s1 s2
    dup = l.upsert_track("A", "dup")
    l.add_to_playlist("Mix", [dup])                                 # Mix: s0 s1 s2 dup
    l.move_in_playlist("Mix", [dup], ids[1])                        # Mix: s0 dup s1 s2
    keep = l.upsert_track("A", "keep")                              # not in Mix yet
    l.merge_tracks(keep, dup)
    assert l.playlist_order("Mix") == [ids[0], keep, ids[1], ids[2]]   # the kept track took dup's place
    twin = l.upsert_track("A", "twin")
    l.add_to_playlist("Mix", [twin])
    l.merge_tracks(ids[0], twin)                                    # already in the playlist: keeps its own place
    assert l.playlist_order("Mix") == [ids[0], keep, ids[1], ids[2]]


def test_old_database_gets_playlist_positions_in_insertion_order(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE tracks(id INTEGER PRIMARY KEY, artist TEXT NOT NULL, title TEXT NOT NULL, key TEXT NOT NULL UNIQUE,
            spotify_url TEXT, youtube_url TEXT, local_path TEXT, duration REAL);
        CREATE TABLE playlists(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, url TEXT, source TEXT, owner TEXT);
        CREATE TABLE playlist_tracks(playlist_id INTEGER NOT NULL, track_id INTEGER NOT NULL, PRIMARY KEY(playlist_id, track_id));
        INSERT INTO tracks(id,artist,title,key) VALUES (1,'a','z','a|z'),(2,'a','y','a|y'),(3,'a','x','a|x');
        INSERT INTO playlists(id,name) VALUES (1,'P'),(2,'Q');
        INSERT INTO playlist_tracks VALUES (1,3),(2,1),(1,1),(1,2);
    """)
    con.commit()
    con.close()
    l = Library(str(path))
    assert l.playlist_order("P") == [3, 1, 2] and l.playlist_order("Q") == [1]
    assert l.conn.execute("SELECT COUNT(*) FROM playlist_tracks WHERE position IS NULL").fetchone()[0] == 0
    l.close()
    assert Library(str(path)).playlist_order("P") == [3, 1, 2]       # reopening changes nothing


def test_player_insert_and_drag_move_in_up_next(tmp_path):
    p, rows, events, qe = _queue_player(tmp_path)
    p.add_last([rows["t0"], rows["t1"]])
    assert p.insert_up_next(1, [rows["t2"], rows["t3"]]) == 2
    assert [r["title"] for r in p.up_next] == ["t0", "t2", "t3", "t1"]
    assert p.insert_up_next(99, [rows["t4"]]) == 1 and p.up_next[-1]["title"] == "t4"   # clamped to the end
    assert p.move_up_next_to(0, 4) == 3                           # first entry dropped in front of the last
    assert [r["title"] for r in p.up_next] == ["t2", "t3", "t1", "t0", "t4"]
    assert p.move_up_next_to(4, 0) == 0 and p.up_next[0]["title"] == "t4"
    n = len(qe)
    assert p.move_up_next_to(2, 2) == 2 and len(qe) == n          # no move, no notification
    assert p.move_up_next_to(9, 0) == 9
    p.close()


def test_import_spotify_profile_imports_each_listed_playlist_and_survives_a_failure(tmp_path, monkeypatch):
    from musiclib import importers, spotify_scrape

    lib = Library(str(tmp_path / "p.db"))
    monkeypatch.setattr(spotify_scrape, "scrape_profile", lambda url: {
        "owner": "Dozzy", "total": 12,
        "playlists": [{"name": "A", "url": "u/a", "owner": "Dozzy"}, {"name": "B", "url": "u/b", "owner": "Dozzy"},
                      {"name": "C", "url": "u/c", "owner": "Dozzy"}]})

    def fake(lib_, url):
        if url == "u/b":
            raise RuntimeError("boom")
        return {"playlist": url, "tracks": 2, "expected": 2}

    monkeypatch.setattr(importers, "import_spotify", fake)
    seen = []
    r = importers.import_spotify_profile(lib, "https://open.spotify.com/user/x", on_count=lambda n, t: seen.append((n, t)),
                                         log=lambda m: None)
    assert (r["listed"], r["total"], r["tracks"]) == (3, 12, 4)
    assert [f["name"] for f in r["failed"]] == ["B"] and len(r["imported"]) == 2
    assert seen == [(1, 3), (2, 3), (3, 3)]

    import threading
    stop = threading.Event()
    stop.set()
    assert importers.import_spotify_profile(lib, "x", cancel=stop, log=lambda m: None)["imported"] == []
    lib.close()


def test_import_spotify_keeps_two_playlists_with_the_same_name_apart(tmp_path, monkeypatch):
    from musiclib import importers, spotify_scrape

    lib = Library(str(tmp_path / "s.db"))
    pages = {"u/1": ("Mix", [{"artist": "A", "title": "One"}]), "u/2": ("Mix", [{"artist": "B", "title": "Two"}])}
    monkeypatch.setattr(spotify_scrape, "scrape_playlist_tracks", lambda url: {
        "name": pages[url][0], "tracks": pages[url][1], "url": url, "owner": "o", "total_tracks": 1})
    assert importers.import_spotify(lib, "u/1")["playlist"] == "Mix"
    assert importers.import_spotify(lib, "u/2")["playlist"] == "Mix (1)"
    assert importers.import_spotify(lib, "u/2")["playlist"] == "Mix (1)"   # same link again: updated in place
    assert [r["title"] for r in lib.tracks(playlist="Mix")] == ["One"]
    assert [r["title"] for r in lib.tracks(playlist="Mix (1)")] == ["Two"]
    lib.close()


def test_an_import_never_merges_into_your_own_or_a_smart_playlist(tmp_path, monkeypatch):
    from musiclib import importers, spotify_scrape

    lib = Library(str(tmp_path / "s.db"))
    mine = lib.upsert_track("Me", "My song")
    lib.create_playlist("Chill", [mine])
    lib.save_smart("Fresh", "plays:0")
    monkeypatch.setattr(spotify_scrape, "scrape_playlist_tracks", lambda url: {
        "name": url.split("/")[0], "tracks": [{"artist": "Them", "title": "Their song"}], "url": url, "owner": "bob",
        "total_tracks": 1})
    assert importers.import_spotify(lib, "Chill/1")["playlist"] == "Chill (1)"
    row = lib.conn.execute("SELECT source, owner, url FROM playlists WHERE name='Chill'").fetchone()
    assert tuple(row) == (lib.MANUAL, None, None) and lib.is_manual("Chill")  # still yours, still editable
    assert [r["title"] for r in lib.tracks(playlist="Chill")] == ["My song"]
    assert importers.import_spotify(lib, "Fresh/1")["playlist"] == "Fresh (1)"
    assert importers.import_spotify(lib, "Chill/1")["playlist"] == "Chill (1)"  # the same link again: updated

    old = tmp_path / "playlists.json"                    # the old tools' JSON: same rule, and importing it twice
    old.write_text(json.dumps({"Chill": {"songs": [{"artist": "Old", "title": "Tool song"}], "source": "Spotify"},
                               "Fresh": {"songs": [{"artist": "Old", "title": "Another"}]}}), encoding="utf-8")
    importers.import_legacy_json(lib, old)
    importers.import_legacy_json(lib, old)                # adds nothing new
    names = [r["name"] for r in lib.conn.execute("SELECT name FROM playlists ORDER BY name")]
    assert names == ["Chill", "Chill (1)", "Chill (2)", "Fresh (1)", "Fresh (2)"]
    assert [r["title"] for r in lib.tracks(playlist="Chill (2)")] == ["Tool song"]
    assert [r["title"] for r in lib.tracks(playlist="Chill")] == ["My song"]
    lib.close()


def test_a_name_is_a_playlist_or_a_smart_playlist_never_both(tmp_path, capsys):
    from musiclib import cli

    db = str(tmp_path / "n.db")
    l = Library(db)
    l.create_playlist("Road trip")
    l.save_smart("Fresh", "plays:0")
    with pytest.raises(ValueError, match="smart playlist called 'Fresh'"):
        l.create_playlist("Fresh")
    with pytest.raises(ValueError, match="smart playlist called 'Fresh'"):
        l.rename_playlist("Road trip", "Fresh")
    with pytest.raises(ValueError, match="playlist called 'Road trip'"):
        l.save_smart("Road trip", "local")
    with pytest.raises(ValueError, match="smart playlist called 'Fresh'"):
        l.add_playlist("Fresh", [{"artist": "A", "title": "B"}], source="Spotify")
    with pytest.raises(ValueError, match="needs a name"):
        l.save_smart("  ", "local")
    l.save_smart("Fresh", "local")                       # a smart playlist's own query can change
    assert l.smart_query("Fresh") == "local"
    l.rename_playlist("Road trip", "Road trip")          # its own name is not a clash
    l.close()
    assert cli.main(["--db", db, "smart-save", "Road trip", "local"]) == 1
    assert "a playlist called 'Road trip' already exists" in capsys.readouterr().out
    assert Library(db).smart_query("Road trip") is None


def test_cli_builds_your_playlists_from_song_names_and_queries(tmp_path, capsys):
    from musiclib import cli

    db = str(tmp_path / "c.db")
    l = Library(db)
    l.add_playlist("Imported", [{"artist": "Daft Punk", "title": "One More Time"}, {"artist": "Björk", "title": "Jóga"},
                                {"artist": "Air", "title": "Playground Love"}], url="u", source="Spotify")
    l.create_playlist("Road trip")
    l.close()
    run = lambda *a: cli.main(["--db", db, *a])  # noqa: E731
    assert run("playlist-add", "Road trip", "Daft Punk - One More Time", "bjork - JOGA", "Nobody - Nothing") == 1
    out = capsys.readouterr().out
    assert "added 2 song(s) to 'Road trip'" in out and "not in the library: Nobody - Nothing" in out
    assert run("playlist-add", "Road trip", "Daft Punk - One More Time", "--from", "artist:air") == 0
    assert "added 1 song(s) to 'Road trip' (1 already in it)" in capsys.readouterr().out
    assert run("playlist-add", "Road trip", "--from", "bogus:1") == 1
    assert run("playlist-add", "Road trip") == 1                       # nothing named, no query
    assert run("playlist-remove", "Road trip", "Björk - Jóga") == 0
    assert run("playlist-rename", "Road trip", "  Road   trip 2026 ") == 0
    assert "renamed 'Road trip' to 'Road trip 2026'" in capsys.readouterr().out
    assert run("playlist-add", "Imported", "Björk - Jóga") == 1         # imported playlists stay read-only
    assert "only playlists you created here can be edited" in capsys.readouterr().out
    assert run("playlist-rename", "Imported", "Mine now") == 1
    l = Library(db)
    assert [r["title"] for r in l.tracks(playlist="Road trip 2026")] == ["One More Time", "Playground Love"]
    assert l.playlist_id("Imported") is not None and l.playlist_id("Mine now") is None
    l.close()


def test_the_selected_songs_details_are_under_its_cover(tmp_path, make_app):
    db = tmp_path / "t.db"
    with contextlib.closing(Library(db)) as l:
        tid, alone = l.upsert_track("A", "Song", duration=200), l.upsert_track("B", "Alone")
        l.create_playlist("Road trip", [tid])
        l.add_playlist("Mix", [{"artist": "A", "title": "Song"}], url="u", source="Spotify", owner="ana")
        l.add_playlist("Old", [{"artist": "A", "title": "Song"}])
        l.conn.execute("UPDATE tracks SET genre='Rock' WHERE id=?", (tid,))
        l.conn.commit()
        l.record_play(tid, 1_700_000_000)
    app = make_app(db)
    app.tree.selection_set(str(tid))
    app.update()
    assert (app.preview_title.get(), app.preview_artist.get()) == ("Song", "A")
    facts = app.preview_facts.get()
    assert facts.startswith("3:20 · played 1x, last 2023-11-1") and facts.endswith(" · Rock")
    assert app.preview_lists.get() == "In 3 playlists: Mix, Old, Road trip"
    assert app._preview_all_lists().split("\n") == ["Mix (owner: ana)", "Old (owner: unknown)", "Road trip (yours)"]
    app.tree.selection_set(str(alone))
    app.update()
    assert app.preview_facts.get() == "never played" and app.preview_lists.get() == "In no playlist"
    assert "No local file" in app.preview.cget("text") and app._preview_all_lists() == "" and not app.detail.get()


def test_smart_terms_in_the_search_box(tmp_path, make_app, monkeypatch):
    db = tmp_path / "t.db"
    with contextlib.closing(Library(db)) as l:
        a, b, c = (l.upsert_track(*s) for s in (("Local Hero", "Going Home"), ("Band", "Missing"), ("Band", "Other home")))
        l.add_playlist("Night drive", [{"artist": "Band", "title": "Other home"}], url="u", source="Spotify", owner="ana")
        for tid in (a, c):
            f = tmp_path / f"{tid}.mp3"
            f.write_bytes(b"")
            l.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (str(f), tid))
            l.conn.commit()
        l.record_play(c)
    app = make_app(db)

    def found(text):
        app.search.set(text)
        app._search_now()
        return {r["id"] for r in app._shown}

    assert app._search_hint.winfo_manager() and not app._save_search_btn.winfo_manager()
    assert found("missing") == {b} and found("local") == {a}  # a word by itself is a word
    assert not app._search_hint.winfo_manager() and app._save_search_btn.winfo_manager()
    assert found("local plays:0") == {a} and found("missing plays:0") == {b}
    assert found("home local plays:>0") == {c}
    assert found("night plays:1") == {c}  # the plain words look in the playlists' names, as ever
    assert found("plays:") == {a, b, c} == found("plays:>") and "bad number" in app.status.get()
    assert not app._save_search_btn.winfo_manager()  # nothing to keep while a term is wrong
    assert "bad number" not in (found("other"), app.status.get())[1]

    # keeping it: the window of the smart playlists, with the query filled in
    found("night owner:ana")
    app.show.set("local")
    app.refresh()
    asked = []
    monkeypatch.setattr(app, "smart_manager", asked.append)
    app._save_search_btn.invoke()
    assert asked == ["local owner:ana any:night"]
    assert [r["id"] for r in smart.run(app.lib, asked[0])] == [c]
    app.owner.set("(yours)")
    assert app._search_query() is None  # no term says that


def test_the_search_kept_opens_in_the_smart_playlists_window(tmp_path, make_app):
    from tkinter import ttk

    db = tmp_path / "t.db"
    with contextlib.closing(Library(db)) as l:
        l.upsert_track("Band", "Blue song")
        l.conn.commit()
    app = make_app(db)
    app.smart_manager("any:blue")
    win = [w for w in app.winfo_children() if w.winfo_class() == "Toplevel"][-1]

    def entries(w):
        return ([w] if type(w) is ttk.Entry else []) + [e for k in w.winfo_children() for e in entries(k)]

    assert [e.get() for e in entries(win)] == ["", "any:blue"]
    win.destroy()


def test_songs_without_a_file_are_quieter_and_counted(tmp_path, make_app, monkeypatch):
    from tkinter import ttk

    db = tmp_path / "t.db"
    with contextlib.closing(Library(db)) as l:
        have, b, c = (l.upsert_track("Band", f"Song {n}") for n in "abc")
        f = tmp_path / "a.mp3"
        f.write_bytes(b"")
        l.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (str(f), have))
        l.conn.commit()
    app = make_app(db)
    tags = [ttk.Treeview.item(app.tree, s, "tags") for s in app.tree._slots]
    assert [("nofile" in t) for t in tags] == [False, True, True]
    assert app.missing_btn.cget("text").endswith("2 missing")
    asked = []
    monkeypatch.setattr(app, "choose_tracks", lambda rows, pre=(): asked.append(([r["id"] for r in rows], pre)) or rows[:1])
    monkeypatch.setattr(app, "download", lambda rows: asked.append([r["id"] for r in rows]))
    app.tree.selection_set(str(have), str(c))
    app.missing_btn.invoke()
    assert asked == [([b, c], {str(c)}), [b]]
    app.search.set("song local plays:0")
    app._search_now()
    assert app.missing_btn.cget("text") == "None missing" and str(app.missing_btn.cget("state")) == "disabled"


def test_long_texts_end_in_an_ellipsis_and_can_still_be_read_whole(tmp_path, make_app):
    from tkinter import ttk

    db, title = tmp_path / "t.db", "A title much longer than any column of the list could ever show " * 4
    with contextlib.closing(Library(db)) as l:
        tid = l.upsert_track("Band", title.strip())
        l.conn.commit()
    app = make_app(db)
    app.update()
    drawn = lambda: ttk.Treeview.item(app.tree, "slot0", "values")[2]  # noqa: E731
    short = drawn()
    assert short.endswith("\u2026") and title.startswith(short[:-1]) and app.tree.set(str(tid), "title") == title.strip()
    app.tree.column("title", width=app.tree.column("title", "width") * 2)  # more room, more of it
    _wait(app, 0.2)
    assert len(drawn()) > len(short)


def test_window_tests_fail_instead_of_skipping_where_a_display_is_required(monkeypatch):
    monkeypatch.delenv("MUSICLIB_REQUIRE_DISPLAY", raising=False)
    with pytest.raises(pytest.skip.Exception, match="no display"):
        _no_display(RuntimeError("no $DISPLAY"))
    monkeypatch.setenv("MUSICLIB_REQUIRE_DISPLAY", "1")      # CI's Linux jobs
    with pytest.raises(pytest.fail.Exception, match="no display"):
        _no_display(RuntimeError("no $DISPLAY"))


def test_export_and_discord_take_the_kind_of_playlist_asked_for(tmp_path):
    from musiclib import export

    l = lib()
    plain = l.upsert_track("A", "Plain")
    l.upsert_track("A", "Never played")
    l.create_playlist("Fresh", [plain])
    l.conn.execute("UPDATE tracks SET local_path='/m/' || title || '.mp3'")
    l.record_play(plain)
    # a library from before the name rule: a smart playlist with a playlist's name
    l.conn.execute("INSERT INTO smart_playlists(name, query) VALUES('Fresh', 'plays:0')")
    l.conn.commit()
    titles = lambda rows: [r["title"] for r in rows]  # noqa: E731
    assert titles(export.playlist_rows(l, "Fresh", smart=True)) == ["Never played"]
    assert titles(export.playlist_rows(l, "Fresh", smart=False)) == ["Plain"]
    assert titles(export.playlist_rows(l, "Fresh")) == ["Plain"]          # not said: the playlist, as before
    assert export.playlist_rows(l, "Nope", smart=True) == [] and export.playlist_rows(l, "Nope") == []
    out = tmp_path / "fresh.m3u"
    assert export.export_m3u(l, "Fresh", out, smart=True) == (1, 0)
    assert "Never played.mp3" in out.read_text(encoding="utf-8")


def test_download_playlists_puts_each_playlist_in_its_own_folder(tmp_path, monkeypatch):
    l = lib()
    l.add_playlist("Rock: Best", [{"artist": "A", "title": "Shared"}, {"artist": "A", "title": "OnlyRock"}])
    l.add_playlist("rock best", [{"artist": "B", "title": "Shared2"}, {"artist": "A", "title": "Shared"}])
    seen = []

    def fake(row, dest, cookies_from_browser=None, cookies_file=None, strategy=None, embed_art=True, strict_match=True):
        seen.append((row["title"], dest.name))
        p = dest / f"{row['title']}.mp3"
        p.write_bytes(b"x")
        return str(p)

    monkeypatch.setattr(download, "download_track", fake)
    plan = download.plan_playlists(l, ["Rock: Best", "rock best"])
    assert [r["title"] for r in plan["Rock: Best"]] == ["Shared", "OnlyRock"]
    assert [r["title"] for r in plan["rock best"]] == ["Shared2"]       # Shared is taken once, by the first playlist
    ok, failed = download.download_playlists(l, tmp_path, ["Rock: Best", "rock best"], progress=lambda m: None)
    assert ok == 3 and not failed and len(seen) == 3
    assert sorted(seen) == [("OnlyRock", "Rock Best"), ("Shared", "Rock Best"), ("Shared2", "rock best (2)")]
    # a clean-up that makes two names equal gets a suffix; each folder has an .m3u of everything the playlist has
    assert (tmp_path / "Rock Best" / "Rock Best.m3u").read_text(encoding="utf-8").count(".mp3") == 2
    assert (tmp_path / "rock best (2)" / "rock best (2).m3u").read_text(encoding="utf-8").count(".mp3") == 2
    # only the chosen songs, and nothing to do the second time
    only = [r for r in l.tracks(playlist="Rock: Best") if r["title"] == "OnlyRock"]
    assert download.plan_playlists(l, ["Rock: Best"], rows=only) == {"Rock: Best": []}
    assert download.download_playlists(l, tmp_path, ["Rock: Best"], progress=lambda m: None)[0] == 0


# --- play history -------------------------------------------------------------------------
def test_play_log_records_each_listen_newest_first():
    from musiclib import history

    l = lib()
    a = l.upsert_track("X", "One")
    b = l.upsert_track("Y", "Two")
    l.record_play(a, when=1000.0)
    l.record_play(b, when=2000.0)
    l.record_play(a, when=3000.0)
    rows = l.history()
    assert [(r["title"], r["played_at"]) for r in rows] == [("One", 3000.0), ("Two", 2000.0), ("One", 1000.0)]
    assert l.tracks()[0]["play_count"] == 2 and l.history_count() == 3
    assert [r["title"] for r in l.history(limit=1)] == ["One"]
    assert [r["played_at"] for r in l.history(since=1500.0, until=2500.0)] == [2000.0]
    assert history.lines(rows[:1], now=3000.0) == [history.when_label(3000.0, 3000.0) + "  X - One"]


def test_history_survives_merge_and_clears_without_touching_counts():
    l = lib()
    a = l.upsert_track("X", "Song")
    b = l.upsert_track("X", "Songg")
    l.record_play(a, when=100.0)
    l.record_play(b, when=500.0)
    with l.tx():
        l.merge_tracks(a, b)
    assert [r["played_at"] for r in l.history()] == [500.0, 100.0]
    assert {r["id"] for r in l.history()} == {a}
    assert l.clear_history() == 2 and l.history_count() == 0
    assert l.tracks()[0]["play_count"] == 2          # per-song totals are kept


def test_deleting_a_track_drops_its_history():
    l = lib()
    a = l.upsert_track("X", "Gone")
    l.record_play(a)
    with l.tx():
        l.conn.execute("DELETE FROM tracks WHERE id=?", (a,))
    assert l.history_count() == 0


def test_old_database_gets_its_last_listens_as_history(tmp_path):
    path = tmp_path / "pre.db"
    l = Library(path)
    a = l.upsert_track("X", "Heard")
    l.upsert_track("X", "Never")
    l.record_play(a, when=1234.0)
    l.conn.execute("DROP TABLE plays")        # a database from before the play log
    l.conn.commit()
    l.close()
    l = Library(path)
    assert [(r["title"], r["played_at"]) for r in l.history()] == [("Heard", 1234.0)]
    l.close()
    l = Library(path)                          # reopening must not add the entry again
    assert l.history_count() == 1
    l.close()


def test_when_label_buckets():
    from musiclib import history

    now = time.mktime((2026, 12, 5, 15, 0, 0, 0, 0, -1))
    at = lambda d, h: time.mktime((2026, 12, d, h, 30, 0, 0, 0, -1))
    assert history.when_label(at(5, 9), now) == "today 09:30"
    assert history.when_label(at(4, 23), now) == "yesterday 23:30"
    assert history.when_label(at(1, 8), now).endswith(" 08:30") and "-" not in history.when_label(at(1, 8), now)
    assert history.when_label(at(2, 8) - 40 * DAY, now).startswith("2026-")


def test_history_top_since():
    from musiclib import history

    l = lib()
    a = l.upsert_track("X", "Old")
    b = l.upsert_track("Y", "Hot")
    now = time.time()
    l.record_play(a, when=now - 60 * DAY)
    l.record_play(b, when=now - DAY)
    l.record_play(b, when=now - 2 * DAY)
    assert history.top_since(l, 7) == [("Y - Hot", 2)]
    assert history.top_since(l, 90)[0] == ("Y - Hot", 2) and len(history.top_since(l, 90)) == 2


def test_cli_deletes_imported_playlists_and_with_files_the_files_only_they_have(tmp_path, capsys, monkeypatch):
    from musiclib import cli

    db = str(tmp_path / "c.db")
    l = Library(db)
    l.add_playlist("Mirror", [{"artist": "A", "title": "One"}, {"artist": "B", "title": "Two"}], source="YouTube",
                   url="https://www.youtube.com/playlist?list=PLx")
    l.add_playlist("Keep", [{"artist": "C", "title": "Three"}], source="Spotify")
    one, two = l.track_id("A", "One"), l.track_id("B", "Two")
    for tid, name in ((one, "one.mp3"), (two, "two.mp3")):
        (tmp_path / name).write_bytes(b"x")
        l.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (str(tmp_path / name), tid))
    l.create_playlist("Mine", [two])
    l.close()
    monkeypatch.setattr(files, "_to_bin", lambda paths: [os.remove(p) for p in paths])
    run = lambda *a: cli.main(["--db", db, *a])  # noqa: E731
    assert run("playlist-delete", "Keep") == 0 and run("playlist-delete", "Mirror", "--files") == 0
    out = capsys.readouterr().out
    assert "deleted 'Keep'" in out and "deleted 'Mirror'" in out and "moved 1 file(s)" in out
    assert not (tmp_path / "one.mp3").exists() and (tmp_path / "two.mp3").exists()  # Two is in Mine too
    l = Library(db)
    assert [r[0] for r in l.conn.execute("SELECT name FROM playlists")] == ["Mine"] and l.stats()["tracks"] == 3
    assert _row(l, one)["local_path"] is None and _row(l, two)["local_path"]
    l.close()
    assert run("playlist-delete", "Nope") == 1


def test_cli_history(tmp_path, capsys):
    from musiclib import cli

    db = str(tmp_path / "h.db")
    l = Library(db)
    a = l.upsert_track("Artist", "Tune")
    l.record_play(a)
    l.close()
    assert cli.main(["--db", db, "history"]) == 0
    assert "Artist - Tune" in capsys.readouterr().out
    assert cli.main(["--db", db, "history", "--days", "7", "--top"]) == 0
    assert "1x  Artist - Tune" in capsys.readouterr().out.replace("   ", "")
    assert cli.main(["--db", db, "history", "--clear"]) == 1       # asks for --yes
    assert Library(db).history_count() == 1
    assert cli.main(["--db", db, "history", "--clear", "--yes"]) == 0
    assert Library(db).history_count() == 0


# --- icon and tray ------------------------------------------------------------------------
def test_app_icon_is_a_multi_size_ico_and_png():
    from musiclib import tray

    data = tray.ICON_PATH.read_bytes()                       # ICONDIR: 0, 1, count; then 16 bytes per image (width first)
    count = struct.unpack_from("<HHH", data)[2]
    assert struct.unpack_from("<HH", data) == (0, 1)
    widths = {data[6 + 16 * i] or 256 for i in range(count)}   # a stored width of 0 means 256
    assert {16, 32, 256} <= widths
    assert tray.ICON_PATH.with_suffix(".png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


@pytest.mark.skipif(os.name != "nt", reason="the tray icon is Windows only")
def test_tray_icon_starts_reports_clicks_and_stops():
    import ctypes

    from musiclib import tray

    got = []
    t = tray.Tray(got.append)
    assert t.start() and t.running
    t.set_tooltip("musiclib - test")
    post = ctypes.windll.user32.PostMessageW
    post.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    post(t.hwnd, tray.WM_TRAY, 1, tray.WM_LBUTTONUP)          # a left click on the icon
    deadline = time.time() + 3
    while not got and time.time() < deadline:
        time.sleep(0.02)
    assert got == ["toggle_window"]
    t.stop()
    assert not t.running


def test_tray_menu_actions_are_player_actions():
    from musiclib import hotkeys, tray

    actions = [m[0] for m in tray.MENU if m]
    assert {"toggle_window", "quit"} <= set(actions)
    assert set(actions) - {"toggle_window", "quit"} <= set(hotkeys.ACTION_LABELS)


# --- regressions: database locking, scan matching, merges, YouTube errors, download size guard ---------
def test_scan_saves_in_batches_so_the_app_can_record_a_play_meanwhile(tmp_path):
    from musiclib import files

    db = tmp_path / "lock.db"
    scanner = Library(db)
    assert scanner.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    tid = scanner.upsert_track("Someone", "Playing now")
    scanner.conn.commit()
    music = tmp_path / "music"
    music.mkdir()
    for i in range(4):
        (music / f"Artist - Song {i}.mp3").write_bytes(b"x")
    app = Library(db)                                     # the app's own connection, as in the GUI
    app.conn.execute("PRAGMA busy_timeout=100")           # fail fast instead of the default 5 s wait
    errors, tries = [], []

    def song_passes_30_seconds(done, total):
        if done:                                          # a file has been written by then
            tries.append(done)
            try:
                app.record_play(tid)
            except sqlite3.OperationalError as exc:
                errors.append(str(exc))

    out = files.scan_folder(scanner, music, on_count=song_passes_30_seconds, commit_every=1)
    assert out["orphans"] == 4 and errors == [] and app.history_count() == len(tries) == 3
    scanner.close()
    app.close()


def test_app_keeps_a_play_the_busy_database_refused_and_saves_it_later(tmp_path):
    from types import SimpleNamespace

    from musiclib import gui

    db = tmp_path / "busy.db"
    app_lib = Library(db)
    tid = app_lib.upsert_track("A", "Song")
    app_lib.conn.commit()
    app_lib.conn.execute("PRAGMA busy_timeout=50")
    other = Library(db)
    other.conn.execute("UPDATE tracks SET duration=1")   # a background task in the middle of a write
    refreshed, page = [], []
    fake = SimpleNamespace(lib=app_lib, _unsaved_plays=[(tid, 1000.0)], _plays_retry_at=0.0,
                           tree=SimpleNamespace(exists=lambda iid: False), _refresh_history=lambda: refreshed.append(1),
                           _refresh_page=lambda: page.append(app_lib.history_count()),
                           _library_version=app_lib.version, _listened=lambda ids, before: None)
    gui.App._save_plays(fake)
    assert fake._unsaved_plays == [(tid, 1000.0)] and fake._plays_retry_at > time.monotonic()
    assert app_lib.history_count() == 0 and page == []
    other.conn.commit()                                   # the task finishes its batch
    gui.App._save_plays(fake)
    assert fake._unsaved_plays == [] and refreshed == [1]
    assert page == [1]                                    # the Playlists page, when shown, counts the listen too
    assert [r["played_at"] for r in app_lib.history()] == [1000.0]
    other.close()
    app_lib.close()


def test_scan_does_not_hand_an_exactly_matched_song_to_a_similar_file(tmp_path):
    from musiclib import files

    l = lib()
    l.add_playlist("P", [{"artist": "Daft Punk", "title": "One More Time"}])
    (tmp_path / "Daft Punk - One More Time.mp3").write_bytes(b"x")
    (tmp_path / "Daft Punk - One More Tyme.mp3").write_bytes(b"x")   # scanned second: a near miss
    out = files.scan_folder(l, tmp_path)
    assert (out["matched"], out["fuzzy"], out["orphans"]) == (1, 0, 1)
    song = l.tracks(playlist="P")[0]
    assert song["local_path"].endswith("One More Time.mp3")


def test_scan_links_exact_names_first_whatever_order_the_folder_lists_them(tmp_path):
    from musiclib import files

    l = lib()
    l.add_playlist("P", [{"artist": "Daft Punk", "title": "One More Time"}])
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "Daft Punk - One More Tyme.mp3").write_bytes(b"x")  # the near miss comes first
    (tmp_path / "b" / "Daft Punk - One More Time.mp3").write_bytes(b"x")
    out = files.scan_folder(l, tmp_path)
    assert (out["matched"], out["fuzzy"], out["orphans"]) == (1, 0, 1)
    assert l.tracks(playlist="P")[0]["local_path"].endswith("One More Time.mp3")


def test_merged_duplicates_stay_merged_when_imported_updated_or_retried_again(tmp_path, monkeypatch):
    from musiclib import sync

    l = lib()
    l.add_playlist("A", [{"artist": "Daft Punk", "title": "One More Time"}])
    l.add_playlist("B", [{"artist": "Daft Punk", "title": "One More Tyme"}])
    assert dedupe.merge_duplicates(l, dedupe.find_duplicates(l)) == 1
    kept = l.tracks()[0]
    l.add_playlist("B", [{"artist": "Daft Punk", "title": "One More Tyme"}])          # importing B again
    assert l.stats()["tracks"] == 1 and [r["id"] for r in l.tracks(playlist="B")] == [kept["id"]]
    d = sync.diff_playlist(l, "B", [{"artist": "Daft Punk", "title": "One More Tyme"}])
    assert d["new"] == [] and d["gone"] == [] and d["remote_total"] == 1
    sync.apply_diff(l, "B", d, remove_gone=True)
    assert [r["id"] for r in l.tracks(playlist="B")] == [kept["id"]]
    # a merge of a merge: the oldest spelling follows the song to wherever it ends up
    other = l.upsert_track("Daft Punk", "One More Time (Radio Edit)")
    with l.tx():
        l.merge_tracks(other, kept["id"])
    assert l.track_id("Daft Punk", "One More Tyme") == other
    # a failed download logged under the merged-away spelling is retried for the kept song
    log = tmp_path / "failed.json"
    log.write_text(json.dumps([{"artist": "Daft Punk", "title": "One More Tyme", "error": "x"}]))
    monkeypatch.setattr(download, "download_track", lambda row, dest, **kw: str(dest / "f.mp3"))
    ok, failed, skipped = download.retry_failed(l, tmp_path, str(log), progress=lambda m: None)
    assert (ok, failed, skipped) == (1, [], 0)
    assert l.conn.execute("SELECT local_path FROM tracks WHERE id=?", (other,)).fetchone()[0].endswith("f.mp3")


def _fake_youtube(monkeypatch, pages):
    """Replace yt_dlp.YoutubeDL: `pages` maps url -> info dict, or an error text (reported, then None, as
    yt-dlp does with ignoreerrors)."""
    import yt_dlp

    class FakeYDL:
        def __init__(self, params):
            self.params = params

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=False):
            page = pages[url]
            if isinstance(page, str):
                self.params["logger"].error(f"\x1b[0;31mERROR:\x1b[0m {page}")
                return None
            return page

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)


def test_youtube_import_explains_unreadable_links_and_keeps_same_name_playlists_apart(tmp_path, monkeypatch, capsys):
    from musiclib import cli, importers, sync

    entry = lambda t: {"title": t, "id": t.replace(" ", "")[:11], "url": "https://www.youtube.com/watch?v=" + t[:3]}
    _fake_youtube(monkeypatch, {
        "gone": "[youtube:tab] PLx: The playlist does not exist.",
        "video": {"title": "Just a video", "id": "abc"},
        "https://www.youtube.com/playlist?list=PL1": {"title": "Mix", "entries": [entry("A - One")]},
        "https://www.youtube.com/watch?v=zz&list=PL1": {"title": "Mix", "entries": [entry("A - One")]},
        "https://www.youtube.com/playlist?list=PL2": {"title": "Mix", "entries": [entry("B - Two")]},
    })
    l = lib()
    with pytest.raises(ValueError, match="The playlist does not exist"):
        importers.import_youtube(l, "gone")
    with pytest.raises(ValueError, match="does not exist"):
        sync.fetch_remote("gone", "YouTube")
    with pytest.raises(ValueError, match="single video"):
        importers.import_youtube(l, "video")
    assert l.stats()["playlists"] == 0
    assert cli.main(["--db", str(tmp_path / "y.db"), "import-youtube", "gone", "video"]) == 1   # no traceback
    out = capsys.readouterr().out
    assert "The playlist does not exist" in out and "single video" in out
    assert importers.import_youtube(l, "https://www.youtube.com/playlist?list=PL1")["playlist"] == "Mix"
    assert importers.import_youtube(l, "https://www.youtube.com/playlist?list=PL2")["playlist"] == "Mix (1)"
    # the first playlist again, through a link of another shape: updated in place
    assert importers.import_youtube(l, "https://www.youtube.com/watch?v=zz&list=PL1")["playlist"] == "Mix"
    assert [r["title"] for r in l.tracks(playlist="Mix")] == ["One"]
    assert [r["title"] for r in l.tracks(playlist="Mix (1)")] == ["Two"]


def test_cli_download_asks_for_yes_above_the_limit_on_every_path(tmp_path, monkeypatch, capsys):
    from musiclib import cli

    db = str(tmp_path / "d.db")
    l = Library(db)
    l.add_playlist("P", [{"artist": "A", "title": f"Song {i}"} for i in range(3)])
    l.close()
    monkeypatch.setattr(download, "LARGE_DOWNLOAD", 2)
    got = []

    def fake_download(row, dest, **kw):  # writes the file: a song whose file is not there counts as missing
        got.append(row["title"])
        (dest / f"{row['title']}.mp3").write_bytes(b"x")
        return str(dest / f"{row['title']}.mp3")

    monkeypatch.setattr(download, "download_track", fake_download)
    base = ["--db", db, "download", str(tmp_path / "out"), "--failed-log", str(tmp_path / "f.json")]
    assert cli.main(base) == 1                                    # everything missing: 3 > 2
    assert cli.main(base + ["--playlist", "P"]) == 1              # one playlist
    assert cli.main(base + ["--playlist", "P", "--folders"]) == 1
    assert got == [] and "add --yes" in capsys.readouterr().out
    assert cli.main(base + ["--limit", "2"]) == 0 and len(got) == 2  # under the limit: no question
    assert cli.main(base + ["--playlist", "P", "--yes"]) == 0 and len(got) == 3


@pytest.mark.skipif(os.name != "nt", reason="the tray icon is Windows only")
def test_tray_double_click_toggles_the_window_once():
    import ctypes

    from musiclib import tray

    got = []
    t = tray.Tray(got.append)
    assert t.start()
    user32 = ctypes.WinDLL("user32")                          # private copy: argtypes must not leak
    send = user32.SendMessageW                               # synchronous: handled before it returns
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    send.restype = ctypes.c_ssize_t

    def mouse(*events):
        got.clear()
        for ev in events:
            send(t.hwnd, tray.WM_TRAY, 1, ev)
        return list(got)

    down, up, dbl = 0x0201, 0x0202, 0x0203                   # WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK
    try:
        assert mouse(down, up) == ["toggle_window"]
        assert mouse(down, up, dbl, up) == ["toggle_window"]  # what Windows sends for a double click
        assert mouse(down, up) == ["toggle_window"]            # and a click after it still works
    finally:
        t.stop()


def test_fpcalc_runs_without_a_console_window_and_its_output_is_read(monkeypatch):
    import subprocess

    calls = []
    answers = iter([(0, "DURATION=215.4\nFINGERPRINT=1,-2,3\n", ""), (1, "", "Error opening the input file"),
                    (0, "DURATION=3\n", "")])

    def fake_run(args, **kw):
        calls.append((args, kw))
        code, out, err = next(answers)
        return subprocess.CompletedProcess(args, code, out, err)

    monkeypatch.setattr(fingerprint.subprocess, "run", fake_run)
    assert fingerprint.compute("song.mp3", exe="fpcalc") == (215.4, [1, 0xFFFFFFFE, 3])
    args, kw = calls[0]
    assert args == ["fpcalc", "-raw", "-length", "120", "song.mp3"]
    assert kw["creationflags"] == fingerprint.NO_WINDOW       # no console window per file from the app
    if os.name == "nt":
        assert fingerprint.NO_WINDOW == subprocess.CREATE_NO_WINDOW
    with pytest.raises(RuntimeError, match="Error opening the input file"):
        fingerprint.compute("broken.mp3", exe="fpcalc")
    with pytest.raises(RuntimeError, match="no fingerprint"):
        fingerprint.compute("silent.mp3", exe="fpcalc")


def test_alt_and_a_menu_letter_opens_that_menu_but_altgr_still_types():
    from types import SimpleNamespace

    from musiclib import gui

    class Button:
        def __init__(self):
            self.underline = -1

        def configure(self, underline):
            self.underline = underline

    class Bar:
        def __init__(self):
            self.opened, self.close = [], None

        def open(self, button, keyboard=False, on_close=None):
            self.opened.append((button, keyboard, button.underline))
            self.close = on_close

    file_btn, player_btn = Button(), Button()
    app = SimpleNamespace(_menu_keys={"f": (file_btn, 0), "y": (player_btn, 3)}, _mnemonics_shown=False,
                          menubar=Bar(), mini=None)
    app._show_mnemonics = lambda on: gui.App._show_mnemonics(app, on)
    key = lambda keysym, state=0: gui.App._menu_key(app, SimpleNamespace(keysym=keysym, state=state))  # noqa: E731

    assert key("F") == "break"                            # Alt+Shift+F too
    assert app.menubar.opened == [(file_btn, True, 0)]    # opened as from the keyboard, letters underlined...
    assert file_btn.underline == 0 and player_btn.underline == 3
    app.menubar.close()                                   # ...until the menu closes
    assert file_btn.underline == player_btn.underline == -1 and not app._mnemonics_shown
    assert key("y") == "break" and app.menubar.opened[-1] == (player_btn, True, 3)
    assert key("q") is None and key("F4") is None         # other Alt keys go on to Windows (Alt+F4 closes)
    app.mini, opened = object(), len(app.menubar.opened)  # the menus are in the big window, hidden by the mini player
    assert key("f") is None and len(app.menubar.opened) == opened
    assert key("f", state=0x4) is None                    # Ctrl+Alt = AltGr: types a character
    assert len(app.menubar.opened) == 2


def _no_display(error):
    """Skip a window test where there is no display. CI's Linux jobs run under Xvfb and set MUSICLIB_REQUIRE_DISPLAY,
    so there a missing display fails instead of quietly skipping the menu and Playlists page tests."""
    message = f"no display ({str(error).splitlines()[0]})"
    if os.environ.get("MUSICLIB_REQUIRE_DISPLAY"):
        pytest.fail(message)
    pytest.skip(message)


@pytest.fixture
def tk_root(monkeypatch):
    """A Tk window for the menu tests, or a skip where there is no display. Tries a few times: under pytest's output
    capture, Tcl on Windows now and then fails to read its own startup files ("Can't find a usable init.tcl").
    An open menu closes when the app loses the keyboard; whether a test window gets it at all depends on the desktop,
    so here it does not (test_a_menu_closes_when_another_program_takes_the_keyboard checks that on its own). Nor does it
    take the mouse of the whole screen: a click of someone using this PC would close the menu in the middle of a test."""
    import tkinter as tk

    from musiclib import menus

    real_check = menus.OpenMenu._focus_check
    monkeypatch.setattr(menus.OpenMenu, "_focus_check", lambda self: None)
    monkeypatch.setattr(menus.OpenMenu, "real_focus_check", real_check, raising=False)
    monkeypatch.setattr(tk.Misc, "grab_set_global", lambda self: None)
    for attempt in range(3):
        try:
            root = tk.Tk()
            break
        except tk.TclError as e:
            error = e
    else:
        _no_display(error)
    root.geometry("320x200+60+60")
    root.update()
    yield root
    root.destroy()


def _menu(root, p, log, **kw):
    import tkinter as tk

    from musiclib import menus

    shown, pick = tk.BooleanVar(root, value=True), tk.StringVar(root, value="dark")
    sub = menus.Menu(root, lambda: p)
    sub.add_command("Road trip", command=lambda: log.append("road trip"))
    m = menus.Menu(root, lambda: p, postcommand=lambda: log.append("filled"), **kw)
    m.add_command("Open", command=lambda: log.append("open"), accelerator="Ctrl+O")
    m.add_separator()
    m.add_command("(select songs first)", state="disabled")
    m.add_checkbutton("Show on Discord", variable=shown)
    m.add_radiobutton("Dark", variable=pick, value="dark")
    m.add_cascade("Add to playlist", menu=sub)
    return m, shown, pick


def test_menus_are_drawn_in_the_theme_colours(tk_root):
    from musiclib import theme

    log = []
    for name in ("dark", "light"):
        p = theme.apply(tk_root, name)
        m, shown, pick = _menu(tk_root, p, log)
        s = m.post(80, 80)
        tk_root.update()
        level = s.levels[0]
        assert level.win.overrideredirect()               # no window frame of Windows' own: the app draws it all
        assert level.win.cget("bg") == p["border"] and level.canvas.cget("bg") == p["surface"]
        mark, text = level.rows[0][1], level.rows[0][2]
        assert text.cget("text") == "Open" and text.cget("fg") == p["fg"] and text.cget("bg") == p["surface"]
        assert level.rows[1] is None                       # the separator
        assert level.rows[2][2].cget("fg") == p["fg2"]    # a disabled entry is dimmed
        assert level.rows[3][1].cget("text") == "✓" and level.rows[4][1].cget("text") == "•"
        assert level.rows[5][3].cget("text") == "›"       # a submenu
        accel = level.rows[0][4]
        assert accel.cget("text") == "Ctrl+O" and accel.cget("fg") == p["fg2"]  # its key, dimmed at the right
        s.hover(level, 0)
        assert text.cget("bg") == p["select"] and mark.cget("bg") == p["select"]
        s.close()
        assert not level.win.winfo_exists()
    assert log == ["filled", "filled"]                    # postcommand fills the menu on every opening


def test_menus_work_from_the_keyboard(tk_root):
    from types import SimpleNamespace

    from musiclib import theme

    p, log = theme.apply(tk_root, "dark"), []
    m, shown, pick = _menu(tk_root, p, log)
    s = m.post(80, 80, keyboard=True)
    tk_root.update()
    level = s.levels[0]
    assert level.active == 0                              # opened from a key: the first entry is lit
    s._move(1)
    assert level.active == 3                              # over the separator and the disabled entry
    s._move(-1)
    s._move(-1)
    assert level.active == 5                              # round to the last
    s._right()
    assert len(s.levels) == 2 and s.levels[1].active == 0  # Right opens the submenu
    s._left()
    assert len(s.levels) == 1 and level.active == 5        # Left closes only the submenu
    assert s._letter(SimpleNamespace(char="d", state=0)) == "break" and level.active == 4  # a letter jumps
    assert s._letter(SimpleNamespace(char="d", state=0x20000)) is None  # Alt + letter is for the menu bar
    s._move(1, start=True)
    assert level.active == 0                              # Home
    s._move(1)
    s._choose_active()
    assert s.closed and shown.get() is False              # choosing the check entry flips it
    s = m.post(80, 80, keyboard=True)
    tk_root.update()
    s._move(-1, start=True)
    s._right()
    s._choose_active()
    assert s.closed and log[-1] == "road trip"            # an entry of the submenu runs its command
    s = m.post(80, 80)
    tk_root.update()
    s._escape()
    assert s.closed


def test_closing_a_menu_gives_the_keyboard_back(tk_root):
    """The menu takes Tk's keyboard focus while open. Destroying it while it still had the focus left Tk sure that the
    whole app had lost it: every key after the first menu was dropped, typing included."""
    import tkinter as tk

    from musiclib import theme

    entry = tk.Entry(tk_root)
    entry.pack()
    tk_root.focus_force()
    entry.focus_set()
    tk_root.update()
    m, _, _ = _menu(tk_root, theme.apply(tk_root, "dark"), [])
    s = m.post(80, 80)
    tk_root.update()
    if tk_root.focus_get() is not s.keys:
        pytest.skip("this desktop gives the test window no keyboard focus")
    s.close()
    tk_root.update()
    assert tk_root.focus_get() is entry


def test_a_menu_closes_when_another_program_takes_the_keyboard(tk_root):
    import tkinter as tk

    from musiclib import theme

    closed = []
    m, _, _ = _menu(tk_root, theme.apply(tk_root, "dark"), [])
    s = m.post(80, 80)
    s.on_close = lambda: closed.append(True)
    tk_root.update()
    menu_win = s.levels[0].win
    menu_win.focus_get = lambda: s.keys                 # the keyboard on the menu: it stays open
    s.real_focus_check()
    assert not s.closed
    sub_entry = tk.Entry(menu_win)
    menu_win.focus_get = lambda: sub_entry              # on another part of the menu (a submenu): still open
    s.real_focus_check()
    assert not s.closed
    menu_win.focus_get = lambda: None                   # another program has it: the menu goes
    s.real_focus_check()
    assert s.closed and closed == [True]


def test_a_resting_pointer_does_not_pick_an_entry(tk_root):
    from musiclib import theme

    m, _, _ = _menu(tk_root, theme.apply(tk_root, "dark"), [])
    s = m.post(80, 80, keyboard=True)
    tk_root.update()
    level = s.levels[0]
    row = level.rows[3][2]
    s._still = (500, 500)                                 # where the pointer was when the menu opened
    level.win.winfo_pointerxy = lambda: (500, 500)
    level.win.winfo_containing = lambda x, y: row
    s.entered(level, 3)                                   # the menu opened under it: not a choice
    assert level.active == 0
    level.win.winfo_pointerxy = lambda: (501, 500)
    s.entered(level, 3)                                   # it moved: now it picks
    assert level.active == 3
    level.win.winfo_containing = lambda x, y: None
    s.entered(level, 5)                                   # <Enter> from a grab, pointer not on the entry
    assert level.active == 3
    s.close()


def test_menu_bar_opens_switches_and_closes_menus(tk_root):
    from tkinter import ttk
    from types import SimpleNamespace

    from musiclib import menus, theme

    p, log = theme.apply(tk_root, "dark"), []
    bar = menus.MenuBar()
    buttons = []
    for name in ("File", "View"):
        b = ttk.Menubutton(tk_root, text=name, style="Menubar.TMenubutton")
        b.pack(side="left")
        m = menus.Menu(tk_root, lambda: p)
        m.add_command(name + " entry", command=lambda n=name: log.append(n))
        bar.add(b, m)
        buttons.append(b)
    file_btn, view_btn = buttons
    tk_root.update()
    s = bar.open(file_btn)
    tk_root.update()
    assert bar.is_open() and file_btn.instate(["pressed"])
    assert s.levels[0].win.winfo_rooty() >= file_btn.winfo_rooty() + file_btn.winfo_height() - 1  # under its button
    s._right()                                            # Right on a plain entry: the next menu of the bar
    assert bar.current.button is view_btn and s.closed and not file_btn.instate(["pressed"])
    assert view_btn.instate(["pressed"]) and bar.current.levels[0].active == 0
    x, y = file_btn.winfo_rootx() + 3, file_btn.winfo_rooty() + 3
    assert bar.button_at(x, y) is file_btn
    root_win = bar.current.levels[0].win
    bar.current._press_outside(SimpleNamespace(widget=root_win, x_root=x, y_root=y))
    assert bar.current.button is file_btn                 # a click on another menu's name opens that one
    root_win = bar.current.levels[0].win
    bar.current._press_outside(SimpleNamespace(widget=root_win, x_root=5000, y_root=5000))
    assert not bar.is_open() and not file_btn.instate(["pressed"])  # a click anywhere else just closes
    bar.toggle(view_btn)
    bar.toggle(view_btn)
    assert not bar.is_open()                              # a click on the open menu's own name closes it
    assert log == []


def test_title_bar_and_menu_bar_take_the_theme_colours():
    import tkinter as tk
    from tkinter import ttk

    from musiclib import theme

    assert theme.colorref("#1c2b3a") == 0x3A2B1C          # Windows wants 0x00bbggrr
    assert theme.is_dark(theme.PALETTES["dark"]) and not theme.is_dark(theme.PALETTES["light"])
    try:
        root = tk.Tk()
    except tk.TclError as error:
        _no_display(error)
    try:
        root.withdraw()
        p = theme.apply(root, "dark")
        layout = str(ttk.Style(root).layout("Menubar.TMenubutton"))
        assert "label" in layout and "indicator" not in layout  # no drop-down arrow on every menu name
        took = theme.title_bar(root, p)
        assert root.state() == "withdrawn"                # colouring the bar does not show the window early
        if os.name != "nt":
            assert took is False
        elif sys.getwindowsversion().build >= 22000:      # Windows 11 takes caption colours; 10 only dark/light
            assert took is True
            assert theme.title_bar(root, theme.apply(root, "light")) is True
    finally:
        root.destroy()


def test_library_is_found_the_same_way_from_any_folder(tmp_path, monkeypatch):
    from musiclib import cli, db

    proj = tmp_path / "project"
    proj.mkdir()
    (proj / "pyproject.toml").write_text("")
    monkeypatch.setattr(db, "PROJECT_DIR", proj)
    monkeypatch.delenv("MUSICLIB_DB", raising=False)
    elsewhere = tmp_path / "elsewhere"                   # where a taskbar pin starts, say
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    assert db.default_path() == str(proj / "library.db")
    args = cli.parse_args(["download", str(tmp_path / "out")])
    assert args.db == str(proj / "library.db")
    assert args.failed_log == str((proj / "failed_downloads.json").resolve())  # kept with its library
    assert cli.parse_args(["download", "out", "--failed-log", "mine.json"]).failed_log == "mine.json"
    assert cli.main(["history"]) == 0
    assert (proj / "library.db").exists() and not (elsewhere / "library.db").exists()  # no new, empty library

    Library(elsewhere / "library.db").close()            # a folder with a library of its own keeps it
    assert db.default_path() == str((elsewhere / "library.db").resolve())
    monkeypatch.setenv("MUSICLIB_DB", "chosen.db")
    assert db.default_path() == "chosen.db"

    monkeypatch.setattr(db, "PROJECT_DIR", tmp_path / "site-packages")  # installed without the project folder
    monkeypatch.setenv("APPDATA", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert db.home_dir() == tmp_path / "data" / "musiclib"


def test_starting_musiclib_again_brings_up_the_open_window_instead_of_a_second_one(tmp_path, monkeypatch):
    from musiclib import gui, tray

    opened, asked, told = [], [], []

    class FakeApp:
        def __init__(self, db_path):
            opened.append(db_path)

        def _thread_failed(self, args):
            pass

        def mainloop(self):
            pass

    monkeypatch.setattr(threading, "excepthook", threading.excepthook)  # put back at the end: main() sets it
    monkeypatch.setattr(gui, "App", FakeApp)
    claims, answers = iter([True, False, False]), iter([True, False])
    monkeypatch.setattr(tray, "first_instance", lambda path: next(claims))
    monkeypatch.setattr(tray, "show_running", lambda path: asked.append(path) or next(answers))
    monkeypatch.setattr(tray, "message_box", lambda text, title="musiclib": told.append(text))
    db = str(tmp_path / "library.db")
    gui.main(["--db", db])                               # first start: the window opens
    gui.main(["--db", db])                               # again: the open one is asked to show itself
    gui.main(["--db", db])                               # it does not answer: say so, still no second window
    assert opened == [db] and asked == [db, db]
    assert len(told) == 1 and db in told[0]


@pytest.mark.skipif(os.name != "nt", reason="single instance through a Windows mutex and the tray window")
def test_one_window_per_library_and_a_second_launch_shows_it(tmp_path):
    from musiclib import tray

    lib_a, lib_b = tmp_path / "a" / "library.db", tmp_path / "b" / "library.db"
    assert tray.first_instance(lib_a)
    assert not tray.first_instance(str(lib_a).upper())   # the same library, however the path is spelled
    assert tray.first_instance(lib_b)                     # another library may have a window of its own
    assert not tray.show_running(lib_a, wait=0.2)         # nobody answering yet
    got = []
    t = tray.Tray(got.append, key=tray.instance_key(lib_a))
    assert t.start()
    try:
        assert tray.show_running(lib_a, wait=1)
        deadline = time.time() + 3
        while not got and time.time() < deadline:
            time.sleep(0.02)
        assert got == ["show_window"]
    finally:
        t.stop()


@pytest.mark.window
@pytest.mark.skipif(os.name != "nt", reason="taskbar pinning is Windows only")
def test_window_tells_windows_how_to_pin_and_restart_musiclib(tmp_path):
    import tkinter as tk
    from pathlib import Path

    from musiclib import tray

    try:
        root = tk.Tk()
    except tk.TclError as error:
        _no_display(error)
    try:
        root.withdraw()
        db = tmp_path / "library.db"
        assert tray.enable_pinning(root, db)
        with tray.WindowProperties(int(root.wm_frame(), 16)) as props:
            command = props[tray.PID_RELAUNCH_COMMAND]
            assert props[tray.PID_ID] == tray.APP_ID
            assert props[tray.PID_RELAUNCH_NAME] == "Music Library"
            assert props[tray.PID_RELAUNCH_ICON] == f"{tray.ICON_PATH},0" and tray.ICON_PATH.is_file()
        assert f'"{tray.LAUNCHER}" --db "{db}"' in command   # the pin reopens this library, from any folder
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if pythonw.is_file():
            assert command.startswith(f'"{pythonw}"')         # no console window behind the app
    finally:
        root.destroy()


def test_launcher_starts_the_app_from_any_folder(tmp_path):
    import subprocess

    from musiclib import tray

    out = subprocess.run([sys.executable, str(tray.LAUNCHER), "--help"], cwd=tmp_path, capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert "musiclib-gui" in out.stdout and "--db" in out.stdout


def _page_library(tmp_path):
    """Three playlists of each kind, with files, lengths and listens, for the Playlists page tests."""
    lib = Library(tmp_path / "page.db")
    day = 86400
    songs = [{"artist": "A", "title": f"Song {i}"} for i in range(6)]
    lib.add_playlist("Brazil Rock", songs[:4], url="https://open.spotify.com/playlist/x", source="Spotify", owner="ana")
    lib.add_playlist("Mix", songs[3:], url="https://www.youtube.com/playlist?list=y", source="YouTube", owner="bob")
    ids = [lib.track_id("A", f"Song {i}") for i in range(6)]
    lib.create_playlist("Road trip", ids[:2])
    lib.create_playlist("Empty")
    for i, tid in enumerate(ids):
        lib.conn.execute("UPDATE tracks SET duration=?, local_path=? WHERE id=?",
                         (200 + i, f"/music/{i}.mp3" if i % 2 == 0 else None, tid))
    lib.conn.commit()
    lib.record_play(ids[0], when=1_000_000)
    lib.record_play(ids[0], when=1_000_000 + 3 * day)
    lib.record_play(ids[4], when=1_000_000 + 9 * day)
    lib.save_smart("Unheard", "plays:0")
    lib.save_smart("Broken", "bogus:1")              # a query that no longer works
    return lib, ids


def test_each_playlist_is_summed_up_for_the_playlists_page(tmp_path):
    lib, ids = _page_library(tmp_path)
    rows = {r["name"]: r for r in lib.playlist_summaries()}
    assert list(rows) == ["Brazil Rock", "Empty", "Mix", "Road trip"]  # by name, any case
    br = rows["Brazil Rock"]
    assert (br["songs"], br["local"], br["seconds"], br["plays"]) == (4, 2, 200 + 201 + 202 + 203, 2)
    assert br["last_played"] == 1_000_000 + 3 * 86400 and br["owner"] == "ana" and br["source"] == "Spotify"
    empty = rows["Empty"]
    assert (empty["songs"], empty["local"], empty["seconds"], empty["plays"], empty["last_played"]) == (0, 0, 0, 0, None)
    assert rows["Mix"]["last_played"] == 1_000_000 + 9 * 86400  # Song 4 is in Mix, not in Brazil Rock


def test_playlists_page_data_filters_sorts_and_formats(tmp_path):
    from musiclib import playlist_page as pp

    lib, ids = _page_library(tmp_path)
    rows = pp.summaries(lib)
    by = {(r["kind"], r["name"]): r for r in rows}
    assert {k for k, _ in by} == {"mine", "imported", "smart"}
    assert by[("imported", "Mix")]["source"] == "YouTube" and by[("mine", "Road trip")]["source"] == "Mine"
    assert by[("mine", "Road trip")]["missing"] == 1             # Song 1 has no file
    unheard = by[("smart", "Unheard")]
    assert unheard["songs"] == 4 and unheard["plays"] == 0 and unheard["last_played"] is None  # Songs 1, 2, 3, 5
    assert by[("smart", "Broken")]["songs"] is None             # shown as "?", not an error dialog
    assert pp.key(unheard) == "smart:Unheard" and pp.key(by[("mine", "Road trip")]) == "list:Road trip"

    names = lambda **kw: sorted(r["name"] for r in rows if pp.matches(r, **kw))  # noqa: E731
    assert names(kind="mine") == ["Empty", "Road trip"]
    assert names(text="ana") == ["Brazil Rock"]                 # the owner counts
    assert names(text="youtube") == ["Mix"]                     # and the source
    assert names(text="ROAD tr", kind="all") == ["Road trip"]  # every word, any case
    assert names(text="road", kind="imported") == []

    order = lambda col, rev=False: [r["name"] for r in pp.sort_rows(rows, col, rev)]  # noqa: E731
    assert order("songs", rev=True)[:3] == ["Brazil Rock", "Unheard", "Mix"]  # 4, 4 (A to Z between them), 3
    assert order("songs")[:2] == ["Broken", "Empty"]          # no songs: also A to Z
    assert order("last", rev=True)[0] == "Mix" and order("name")[0] == "Brazil Rock"

    assert pp.fmt_length(0) == "" and pp.fmt_length(125) == "2:05" and pp.fmt_length(3 * 3600 + 7) == "3:00:07"
    now = time.mktime((2026, 12, 9, 15, 0, 0, 0, 0, -1))
    assert pp.fmt_last(None) == "never"
    assert pp.fmt_last(now - 3600, now) == "today" and pp.fmt_last(now - 86400, now) == "yesterday"
    assert pp.fmt_last(now - 10 * 86400, now) == "2026-11-29"
    br = by[("imported", "Brazil Rock")]
    assert pp.values(br, now)[:5] == ("Brazil Rock", 4, 2, "13:26", 2)
    line = pp.describe(br)
    assert line.startswith("Spotify playlist by ana") and "2 without a file" in line and br["url"] in line
    assert "query no longer works" in pp.describe(by[("smart", "Broken")])


def test_playlists_page_table(tk_root, tmp_path):
    import tkinter as tk
    from types import SimpleNamespace

    from musiclib import playlist_page as pp
    from musiclib import theme

    lib, ids = _page_library(tmp_path)
    done = []

    def rename(name):
        lib.rename_playlist(name, name + " 2")
        return name + " 2"

    def delete(name):
        lib.delete_playlist(name)
        return True

    app = SimpleNamespace(lib=lib, p=theme.apply(tk_root, "dark"), status=tk.StringVar(tk_root),
                          detail=tk.StringVar(tk_root), rename_playlist=rename, delete_playlist=delete,
                          open_playlist_page_item=lambda r: done.append(("open", r["name"])),
                          new_playlist=lambda: lib.create_playlist("Fresh") and "Fresh", _library_version=lib.version)
    bar, body = tk.Frame(tk_root), tk.Frame(tk_root)
    bar.pack()
    body.pack()
    page = pp.PlaylistsPage(app, bar, body)
    page.bar.pack()
    page.frame.pack()
    page.refresh()
    tree = page.tree
    assert list(tree.get_children()) == ["list:Brazil Rock", "smart:Broken", "list:Empty", "list:Mix",
                                         "list:Road trip", "smart:Unheard"]
    assert app.status.get() == "6 playlist(s) shown | 2 yours, 2 imported, 2 smart"
    assert tree.heading("name", "text").endswith("▲")
    assert tree.item("smart:Broken", "values")[1] == "?" and "broken" in tree.item("smart:Broken", "tags")
    page.sort_by("songs")                                  # numbers: biggest first on the first click
    assert tree.get_children()[0] == "list:Brazil Rock" and tree.heading("songs", "text").endswith("▼")
    assert tree.heading("name", "text") == "Playlist"
    page.sort_by("songs")
    assert tree.get_children()[0] == "smart:Broken"        # then smallest first: "?" counts as none
    page.kind.set("mine")
    page.refresh()
    assert list(tree.get_children()) == ["list:Empty", "list:Road trip"]
    assert app.status.get().startswith("2 playlist(s) shown")
    page.kind.set("all")
    page.filter.set("brazil")                              # typing filters at once
    assert list(tree.get_children()) == ["list:Brazil Rock"]
    tree.selection_set("list:Brazil Rock")
    tree.update()
    assert app.detail.get().startswith("Spotify playlist by ana")
    page.open_selected()
    assert done == [("open", "Brazil Rock")]

    page.filter.set("")
    page.sort_by("name")
    tree.selection_set("list:Road trip")
    page.rename_selected()                                 # F2
    assert tree.selection() == ("list:Road trip 2",)       # the renamed one stays highlighted
    tree.selection_set("list:Empty")
    page.delete_selected()                                 # Del
    assert "list:Empty" not in tree.get_children()
    assert tree.selection() == ("list:Mix",)               # the next one takes its place, ready for the next key
    page.rename_selected()                                 # imported: F2 does nothing
    assert "list:Mix" in tree.get_children()
    tree.selection_set("smart:Broken")
    page.delete_selected()                                 # smart ones are deleted in their own window
    assert "smart:Broken" in tree.get_children()
    tree.selection_set("list:Mix")
    page.delete_selected()                                 # but Del deletes an imported one
    assert "list:Mix" not in tree.get_children()
    page.new_playlist()
    assert tree.selection() == ("list:Fresh",)


def test_playlists_page_reads_the_library_once_per_refresh_not_per_key(tk_root, tmp_path, monkeypatch):
    import tkinter as tk
    from types import SimpleNamespace

    from musiclib import playlist_page as pp
    from musiclib import theme

    lib, ids = _page_library(tmp_path)
    reads, real_tracks = [], lib.tracks
    monkeypatch.setattr(lib, "tracks", lambda *a, **kw: reads.append(1) or real_tracks(*a, **kw))
    rows = {r["name"]: r for r in pp.summaries(lib)}
    assert len(reads) == 1                                # one read for both smart playlists
    assert rows["Unheard"]["songs"] == 4 and rows["Broken"]["songs"] is None

    app = SimpleNamespace(lib=lib, p=theme.apply(tk_root, "dark"), status=tk.StringVar(tk_root),
                          detail=tk.StringVar(tk_root), _library_version=lib.version)
    page = pp.PlaylistsPage(app, tk.Frame(tk_root), tk.Frame(tk_root))
    page.refresh()
    reads.clear()
    for text in ("r", "ro", "roa", "road"):              # typing in the filter
        page.filter.set(text)
    page.kind.set("mine")
    page.redraw()                                         # what the Show buttons do
    page.sort_by("songs")
    assert reads == [] and list(page.tree.get_children()) == ["list:Road trip"]
    lib.create_playlist("Road works")
    page.refresh()                                        # the app's refresh reads it again
    assert len(reads) == 1 and set(page.tree.get_children()) == {"list:Road trip", "list:Road works"}


# ---- the real desktop app ----------------------------------------------------------------------------------------
def _long_mp3(path, seconds=31):
    """Silent MPEG frames lasting `seconds`: long enough that a song is still playing when a test looks."""
    path.write_bytes((bytes([0xFF, 0xFB, 0x90, 0x00]) + bytes(413)) * int(seconds * 44100 / 1152 + 1))


class _NoTray:
    running = False

    def __init__(self, *a, **kw):
        pass

    def start(self, timeout=3.0):
        pass

    stop = set_tooltip = notify = lambda self, *a: None


@pytest.fixture
def make_app(monkeypatch):
    """Start the real desktop app on a library: make_app(db_path). No tray icon, taskbar buttons, global hotkeys or
    Discord; sound goes to SDL's silent driver; the screen is 1920x1080. Every app made is closed at the end."""
    import tkinter as tk

    from musiclib import gui, taskbar, tray, updates
    from musiclib.ui import placement

    monkeypatch.setattr(updates, "update", lambda: pytest.fail("a test asked pip to update yt-dlp"))
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    monkeypatch.setattr(tray, "Tray", _NoTray)
    monkeypatch.setattr(taskbar, "supported", lambda: False)
    # one 1920x1080 screen, whatever this machine has (CI's virtual display is 640x480)
    monkeypatch.setattr(placement, "work_area_at", lambda root, x, y: (0, 0, 1920, 1040))
    apps = []
    show = tk.Wm.wm_deiconify

    def show_disabled(win):
        """Keys and clicks meant for another window (someone using this PC during the tests) must not reach the app: a
        Space would play a song, an Esc close a dialog. Tk takes the keyboard for a window it shows, so on Windows it
        goes straight back to the window that had it."""
        if os.name != "nt":
            return show(win)  # no one types on CI's Linux display
        import ctypes

        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        before = user32.GetForegroundWindow()
        win.attributes("-disabled", True)
        show(win)
        win.update_idletasks()
        if before:
            user32.SetForegroundWindow(before)

    monkeypatch.setattr(tk.Wm, "deiconify", show_disabled)

    def make(db):
        lib = Library(db)
        lib.set_settings({"global_hotkeys": "0", "close_to_tray": "0", "media_keys": "0", "backup_dir": str(db) + "-backups",
                          "ytdlp_asked": str(time.time())})  # no pip run, whatever yt-dlp this machine has
        lib.close()
        for attempt in range(3):  # see tk_root: Tcl on Windows sometimes fails to start under pytest's capture
            try:
                app = gui.App(str(db))
                break
            except tk.TclError as e:
                error = e
        else:
            _no_display(error)
        apps.append(app)
        app.update()
        return app

    yield make
    for app in apps:
        try:
            app._close()
        except tk.TclError:
            pass  # closed by the test
    for app in apps:  # errors in clicks, timers and messages do not stop the app, so they would go unnoticed
        assert not app.errors.count or getattr(app, "errors_expected", False), app.errors.path.read_text(encoding="utf-8")


def _wait(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.update()
        time.sleep(0.01)


def test_search_ignores_accents_and_word_order_everywhere(tmp_path, make_app):
    from musiclib import playlist_page
    from musiclib.normalize import fold, has_words, search_words

    assert fold("Legião Urbana – Índios") == "legiao urbana – indios" and fold("ABC") == "abc"
    assert has_words(fold("Legião Urbana - Tempo Perdido"), search_words("  TEMPO legiao "))
    assert not has_words(fold("Legião Urbana - Tempo Perdido"), search_words("legiao faroeste"))
    db = tmp_path / "lib.db"
    lib = Library(db)
    tempo = lib.upsert_track("Legião Urbana", "Tempo Perdido")
    lib.upsert_track("Legião Urbana", "Índios")
    epitafio = lib.upsert_track("Titãs", "Epitáfio")
    rock = lib.upsert_playlist("Rock Brasil", source="Spotify", owner="Caetano")
    lib.link(rock, tempo)
    lib.link(rock, epitafio)
    lib.conn.commit()
    lib.close()
    app = make_app(db)
    titles = lambda: sorted(r["title"] for r in app._shown)  # noqa: E731
    assert titles() == ["Epitáfio", "Tempo Perdido", "Índios"]

    calls = []
    real_refresh = app.refresh
    app.refresh = lambda typed=False: (calls.append(typed), real_refresh(typed=typed))
    for text in ("t", "ti", "tit", "titas"):  # typing: the list waits for a pause
        app.search.set(text)
        app._search_soon()
    assert calls == [] and len(app._shown) == 3
    _wait(app, 0.5)
    assert calls == [True] and titles() == ["Epitáfio"]
    app._search_soon()  # a key that changes nothing (an arrow) searches nothing
    _wait(app, 0.3)
    assert calls == [True]

    for text, want in (("tempo legiao", ["Tempo Perdido"]),           # any order, no accents
                       ("INDIOS", ["Índios"]),
                       ("brasil caetano", ["Epitáfio", "Tempo Perdido"]),  # the playlist and its owner count too
                       ("legiao epitafio", [])):
        app.search.set(text)
        app._search_now()  # Enter: at once
        assert titles() == want, text
    app.pl_filter.set("brasil ROCK")  # the Playlists tab's filter
    assert app._pl_names == ["Rock Brasil"]
    app.pl_filter.set("caetano")
    assert app._pl_names == ["Rock Brasil"]
    summary = {"name": "Rock Brasil", "owner": "Caetano", "source": "Spotify", "kind": "imported"}
    assert playlist_page.matches(summary, "brasil rock") and not playlist_page.matches(summary, "rock pop")


def test_your_own_playlists_are_yours_in_the_owner_filter_dashboard_and_cli(tmp_path, make_app, capsys):
    from musiclib import cli
    from musiclib.ui.common import YOURS

    db = tmp_path / "lib.db"
    lib = Library(db)
    a, b, c = (lib.upsert_track("A", t) for t in ("One", "Two", "Three"))
    lib.create_playlist("Mine", [a])
    lib.link(lib.upsert_playlist("Theirs", source="Spotify", owner="Ana"), b)
    lib.link(lib.upsert_playlist("Old", source="Spotify"), c)  # imported before owners were read: no owner
    lib.conn.commit()
    owners = {o: (pl, tr) for o, pl, tr in stats.compute(lib)["owners"]}
    assert owners == {"(yours)": (1, 1), "Ana": (1, 1), "(unknown)": (1, 1)}
    lib.close()
    assert cli.main(["--db", str(db), "playlists"]) in (None, 0)
    out = capsys.readouterr().out
    assert "Mine  [yours]" in out and "Theirs  [Spotify]" in out
    app = make_app(db)
    assert list(app.owner_box["values"]) == ["(all)", YOURS, "(unknown)", "Ana"]
    app.owner.set(YOURS)
    app._owner_changed()
    assert list(app.pl_box["values"]) == ["(all)", "Mine"] and [r["title"] for r in app._shown] == ["One"]
    online = next(m for btn, m in app.menubar.entries if btn.cget("text") == "Online")
    assert {"Open song in Spotify / YouTube", "Open playlist in Spotify / YouTube"} <= set(online.labels())


def test_a_restored_queue_leaves_out_songs_that_are_gone_and_waits_for_play(monkeypatch):
    from musiclib import player as audio

    rows = {i: {"id": i, "local_path": f"/music/{i}.mp3", "duration": 100, "title": str(i), "artist": ""}
            for i in (1, 2, 4, 5)}  # song 3 was deleted since
    p = audio.Player()
    row = p.restore({"queue": [1, 2, 3, 4], "order": [3, 1, 0, 2], "index": 1, "extra": None, "up_next": [5, 3],
                     "pos": 42.5, "counted": True}, rows)
    assert row["id"] == 2 and p.current is row and p.paused and p.position() == 42.5
    assert [r["id"] for r in p.queue] == [1, 2, 4] and p._order == [2, 1, 0]  # same shuffled order, without song 3
    assert [r["id"] for r in p.up_next] == [5]
    assert p.seek(10) and p.position() == 10 and not p._ready  # moves the cue; nothing is loaded yet
    started = []
    monkeypatch.setattr(p, "_start", lambda r, start=0.0: started.append((r["id"], start)) or True)
    p.toggle()
    assert started == [(2, 10.0)]
    assert p._counted  # the listen counted last time is not counted again
    snap = audio.Player()
    assert snap.restore({"queue": "garbage", "index": 7}, rows) is None and snap.queue == []


def test_the_app_carries_on_where_it_left_off(tmp_path, make_app):
    db = tmp_path / "lib.db"
    lib = Library(db)
    ids = []
    for n in range(4):
        f = tmp_path / f"song{n}.mp3"
        _long_mp3(f)
        ids.append(lib.upsert_track(f"Artist {n}", f"Song {n}", local_path=str(f), duration=31))
    lib.create_playlist("Mix", ids)
    lib.close()

    app = make_app(db)
    assert app.player.current is None and app.shuffle_var.get() is False and app.player.repeat == "off"
    app.playlist.set("Mix")
    app.refresh()
    app.shuffle_var.set(True)
    app.player.set_shuffle(True)
    app._cycle_repeat()
    app.player.set_queue(app._shown, 1)
    app.player.seek(12.0)
    app.player.add_last([app._shown[3]])
    app.geometry("1010x660+60+40")  # fits CI's 1024x768 screens: Windows keeps a window no wider than the screen
    app.update()
    geometry = app.geometry()
    order = list(app.player._order)

    app.busy = True  # a background task is writing to the library: the half-minute save waits
    app._save_session()
    assert Library(db).get_setting("session") is None
    app.busy = False
    app._save_session()
    saved = json.loads(Library(db).get_setting("session"))  # saved while playing: a power cut loses little
    assert saved["index"] == 1 and saved["up_next"] == [ids[3]] and 12 <= saved["pos"] < 16
    app.player.pause()  # so the spot it is closed at stays put for the checks below
    pos = app.player.position()
    app._close()

    app = make_app(db)
    p = app.player
    assert p.current["title"] == "Song 1" and p.paused and abs(p.position() - pos) < 0.2
    assert [r["title"] for r in p.up_next] == ["Song 3"] and p._order == order
    assert app.shuffle_var.get() is True and p.repeat == "all" and app.repeat_text.get() == "Repeat: all"
    assert app.playlist.get() == "Mix" and app.geometry() == geometry == "1010x660+60+40"
    assert app.now_title.get() == "Song 1" and app.play_btn.cget("text") == "▶"
    app.toggle_play()  # Play carries on from where it was
    assert not p.paused and p._ready and pos - 0.2 < p.position() < pos + 3 and app.play_btn.cget("text") == "⏸"
    app._close()

    lib = Library(db)
    lib.conn.execute("UPDATE tracks SET local_path=NULL WHERE title='Song 3'")  # its file went away
    lib.conn.commit()
    lib.close()
    app = make_app(db)
    assert app.player.current["title"] == "Song 1" and app.player.up_next == []
    app._close()
    lib = Library(db)
    lib.set_setting("session", "{not json")
    lib.close()
    app = make_app(db)
    assert app.player.current is None and "Could not put back the last queue" in app.status.get()


def test_the_window_opens_where_it_was_but_never_off_screen():
    from musiclib.ui.placement import fit_geometry

    def screen(x, y):  # one 1920x1080 monitor with a 40 px taskbar
        return (0, 0, 1920, 1040) if 0 <= x < 1920 and 0 <= y < 1080 else None

    assert fit_geometry("1100x700+60+40", screen) == "1100x700+60+40"
    assert fit_geometry("1100x700+3000+40", screen) == "1100x700"            # its monitor is gone: size only
    assert fit_geometry("1100x700+1000+500", screen) == "1100x700+804+300"   # partly off: moved back in
    assert fit_geometry("2500x1400+0+0", screen) == "1904x1000+0+0"          # bigger than this screen: shrunk
    assert fit_geometry("400x300+10+10", screen) == "1000x640+10+10"         # never under the minimum size
    assert fit_geometry("1100x700+-8+-8", screen) == "1100x700+0+0"
    assert fit_geometry(None, screen) is None and fit_geometry("zoomed", screen) is None


def test_each_part_of_the_window_has_its_own_method_names():
    """gui.App is put together from mixins (musiclib/ui/); a method defined in two of them, or one that hides a Tk
    method, would silently replace the other."""
    import tkinter as tk

    from musiclib import gui

    parts = [c for c in gui.App.__mro__ if c.__module__.startswith("musiclib.")]
    assert len(parts) == 20
    seen = {}
    for cls in parts:
        for name in vars(cls):
            if name.startswith("__"):
                continue
            assert name not in seen, f"{name} is in both {seen[name]} and {cls.__name__}"
            assert not hasattr(tk.Tk, name) or name == "report_callback_exception", f"{cls.__name__}.{name} hides Tk's"
            seen[name] = cls.__name__


# ---- files deleted outside musiclib, and retrying failed downloads ------------------------------------------------
def _on_a_missing_drive():
    """A path on a drive (or disk) that is not connected here."""
    if os.name == "nt":
        letter = next(c for c in "ZYXWVUTSRQPONMLKJIHG" if not os.path.exists(f"{c}:\\"))
        return f"{letter}:\\Music\\A - Away.mp3"
    return "/mnt/musiclib-no-such-disk/A - Away.mp3"


def _writing_download(got):
    """A stand-in for download_track that writes the file, as the real one does."""
    def fake(row, dest, **kw):
        got.append(row["title"])
        (dest / f"{row['title']}.mp3").write_bytes(b"x")
        return str(dest / f"{row['title']}.mp3")
    return fake


def test_a_deleted_file_makes_its_song_missing_but_an_unplugged_drive_does_not(tmp_path, monkeypatch):
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": t} for t in ("Kept", "Deleted", "Away", "Never")])
    (tmp_path / "kept.mp3").write_bytes(b"x")
    set_cols(l, "Kept", local_path=str(tmp_path / "kept.mp3"))
    set_cols(l, "Deleted", local_path=str(tmp_path / "deleted.mp3"))  # downloaded, then deleted in Explorer
    set_cols(l, "Away", local_path=_on_a_missing_drive())              # on an external disk that is unplugged
    assert sorted(r["title"] for r in l.tracks() if download.is_missing(r)) == ["Deleted", "Never"]
    assert sorted(r["title"] for r in download.plan_playlists(l, ["P"])["P"]) == ["Deleted", "Never"]
    got = []
    monkeypatch.setattr(download, "download_track", _writing_download(got))
    download.download_missing(l, tmp_path / "out", playlist="P", progress=lambda m: None)
    assert sorted(got) == ["Deleted", "Never"]                         # downloaded again, into its new file
    local = {r["title"]: r["local_path"] for r in l.tracks()}
    assert local["Deleted"] == str(tmp_path / "out" / "Deleted.mp3")

    (tmp_path / "out" / "Deleted.mp3").unlink()
    assert files.gone_files(files.local_paths(l)) == {l.track_id("A", "Deleted"): local["Deleted"]}
    assert files.prune_missing_files(l) == 1                           # Library > Forget deleted files
    local = {r["title"]: r["local_path"] for r in l.tracks()}
    assert local["Deleted"] is None and local["Away"] == _on_a_missing_drive() and local["Kept"]


def _with_leftovers():
    """A library with an album that was deleted and then downloaded, under other artist names."""
    l = lib()
    l.add_playlist("2025", [{"artist": "Band", "title": t} for t in ("Intro", "Never")])
    set_cols(l, "Intro", local_path="/m/Band - Intro.mp3", play_count=4)
    old = {}
    for artist, title in (("Band/Guest", "Intro"), ("Band", "Whole album"), ("Band", "Loved"), ("Band", "Linked"),
                          ("Band", "On an unplugged disk")):
        old[title] = l.upsert_track(artist, title)
        l.record_play(old[title], when=1000)
    l.conn.execute("UPDATE tracks SET favourite=1 WHERE id=?", (old["Loved"],))
    l.conn.execute("UPDATE tracks SET youtube_url='https://youtu.be/x' WHERE id=?", (old["Linked"],))
    l.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (_on_a_missing_drive(), old["On an unplugged disk"]))
    for n, tid in enumerate(old.values()):
        l.conn.execute("INSERT INTO seen_files VALUES(?,?,?,?)", (f"/m/old{n}.mp3", 5, 5, tid))
    l.conn.commit()
    return l, old


def test_songs_with_nothing_left_leave_the_library_and_their_plays_go_to_the_same_song():
    l, old = _with_leftovers()
    intro = l.track_id("Band", "Intro")
    found = files.find_leftovers(l)
    # one in a playlist, with a link, with a file on a disk that is away, or a favourite is no leftover
    assert [(r["id"], same and same["id"]) for r, same in found] == [(old["Intro"], intro), (old["Whole album"], None)]
    assert len(l.tracks()) == 7                                            # only looked so far

    assert files.clear_leftovers(l, found) == (1, 1) and files.find_leftovers(l) == []
    assert sorted(r["title"] for r in l.tracks()) == ["Intro", "Linked", "Loved", "Never", "On an unplugged disk"]
    song = l.conn.execute("SELECT * FROM tracks WHERE id=?", (intro,)).fetchone()
    assert song["play_count"] == 5 and song["local_path"] == "/m/Band - Intro.mp3"
    assert l.track_id("Band/Guest", "Intro") == intro                      # a file with the old names is this song now
    assert not l.conn.execute("SELECT 1 FROM seen_files WHERE track_id=?", (old["Whole album"],)).fetchone()
    assert not l.conn.execute("SELECT 1 FROM plays WHERE track_id=?", (old["Whole album"],)).fetchone()

    # what changed between the question and the answer is left alone
    l, old = _with_leftovers()
    found = files.find_leftovers(l)
    l.conn.execute("UPDATE tracks SET local_path='/m/back.mp3' WHERE id=?", (old["Whole album"],))
    l.conn.execute("DELETE FROM tracks WHERE id=?", (l.track_id("Band", "Intro"),))
    assert files.clear_leftovers(l, found) == (0, 0) and len(l.tracks()) == 6


def test_the_prune_command_shows_leftovers_and_clears_them_only_with_apply(tmp_path, capsys):
    from musiclib import cli

    db = str(tmp_path / "l.db")
    l = Library(db)
    l.add_playlist("P", [{"artist": "Band", "title": "Intro"}])
    l.upsert_track("Band/Guest", "Intro")
    l.conn.commit()
    cli.main(["--db", db, "prune"])
    out = capsys.readouterr().out
    assert "-> Band - Intro" in out and "1 with no file, link or playlist; add --apply" in out and len(l.tracks()) == 2
    cli.main(["--db", db, "prune", "--apply"])
    assert "merged 1, removed 0" in capsys.readouterr().out and len(l.tracks()) == 1
    l.close()


def test_forget_deleted_files_offers_to_take_out_songs_with_nothing_left(tmp_path, make_app, monkeypatch):
    from tkinter import messagebox

    db = tmp_path / "l.db"
    l = Library(db)
    l.add_playlist("P", [{"artist": "Band", "title": "Intro"}])
    l.upsert_track("Band/Guest", "Intro")
    l.upsert_track("Band", "Whole album", local_path=str(tmp_path / "deleted.mp3"))
    l.conn.commit()
    l.close()
    asked, told, answers = [], [], [False, True]
    monkeypatch.setattr(messagebox, "askyesno", lambda title, text, **kw: asked.append(text) or answers.pop(0))
    monkeypatch.setattr(messagebox, "showinfo", lambda title, text, **kw: told.append(text))
    app = make_app(db)
    app.prune()
    assert _wait_until(app, lambda: asked)
    assert "2 song(s) have nothing left" in asked[0] and "Band/Guest - Intro   ->   Band - Intro" in asked[0]
    assert "1 are removed, with their 0 play(s):\nBand - Whole album" in asked[0] and len(app.lib.tracks()) == 3  # no
    app.prune()
    assert _wait_until(app, lambda: len(asked) == 2 and not app.busy)
    assert [r["title"] for r in app._shown] == ["Intro"] and app.status.get() == "1 song(s) merged, 1 removed."
    app.prune()
    assert _wait_until(app, lambda: told) and told == ["Forgot 0 deleted file(s)."]


def test_retry_failed_retries_only_the_songs_chosen_and_drops_entries_no_longer_needed(tmp_path, monkeypatch):
    l = lib()
    l.add_playlist("Mine", [{"artist": "A", "title": "Here"}])
    l.add_playlist("Other", [{"artist": "B", "title": "There"}, {"artist": "C", "title": "Done"}])
    (tmp_path / "done.mp3").write_bytes(b"x")
    set_cols(l, "Done", local_path=str(tmp_path / "done.mp3"))
    log = tmp_path / "failed.json"
    log.write_text(json.dumps([
        {"artist": "A", "title": "Here", "error": "ERROR: unable to download video data: HTTP Error 403: Forbidden"},
        {"artist": "B", "title": "There", "error": "no convincing YouTube match (use --loose to take the first ...)"},
        {"artist": "B", "title": "There", "error": "logged twice"},
        {"artist": "C", "title": "Done", "error": "it has a file now"},
        {"artist": "Z", "title": "No longer in the library", "error": "x"}]), encoding="utf-8")
    todo, stale = download.failed_rows(l, log)
    assert [r["title"] for r, _ in todo] == ["Here", "There"] and len(stale) == 2
    assert download.failure_reason(todo[0][1]["error"]).startswith("YouTube refused the download (403)")
    assert download.failure_reason(todo[1][1]["error"]) == "no YouTube video matched well enough"
    assert download.failure_reason("something new") == "something new" and download.failure_reason(None) == "unknown"
    got = []
    monkeypatch.setattr(download, "download_track", _writing_download(got))
    here = todo[0][0]["id"]
    assert download.retry_failed(l, tmp_path / "out", log, progress=lambda m: None, only={here}) == (1, [], 2)
    assert got == ["Here"]
    assert [e["title"] for e in download.load_failed(log)] == ["There", "There"]  # not chosen: still listed


def _wait_until(app, ok, seconds=3.0):
    """Let the app run until ok() holds (True), or `seconds` pass (False)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.update()
        if ok():
            return True
        time.sleep(0.01)
    return False


def test_the_app_notices_files_deleted_while_it_runs(tmp_path, make_app):
    db = tmp_path / "lib.db"
    lib = Library(db)
    for n in range(2):
        _mp3(tmp_path / f"s{n}.mp3")
        lib.upsert_track("A", f"S{n}", local_path=str(tmp_path / f"s{n}.mp3"))
    lib.conn.commit()
    lib.close()
    app = make_app(db)
    local = lambda: {r["title"]: r["local_path"] for r in app.lib.tracks()}  # noqa: E731

    app._files_checked_at = 0.0
    app._check_files_soon()                    # a look is under way (at start the app looks too)...
    assert app._files_checking
    (tmp_path / "s1.mp3").unlink()             # ...when a file is deleted in Explorer
    app._files_checked_at = 0.0
    app._check_files_soon()                    # coming back to the window asks again: done after the first look
    assert _wait_until(app, lambda: local()["S1"] is None) and local()["S0"]
    _wait_until(app, lambda: not app._files_checking)
    assert "1 song(s) lost their file" in app.status.get()
    app.show.set("missing")
    app.refresh()
    assert [r["title"] for r in app._shown] == ["S1"]

    (tmp_path / "s0.mp3").unlink()
    app._check_files_soon()                    # looked a moment ago: not again yet
    _wait(app, 0.3)
    assert local()["S0"]
    app._unplayable(app.lib.tracks()[0], "file not found")  # but a song that can't be played looks at once
    assert _wait_until(app, lambda: local()["S0"] is None)


def test_retry_failed_in_the_app_starts_with_the_shown_playlists_songs(tmp_path, make_app):
    db = tmp_path / "lib.db"
    lib = Library(db)
    lib.add_playlist("Mine", [{"artist": "A", "title": "Here"}])
    lib.add_playlist("Other", [{"artist": "B", "title": "There"}])
    lib.close()
    (tmp_path / "failed_downloads.json").write_text(json.dumps([
        {"artist": "A", "title": "Here", "error": "HTTP Error 403: Forbidden"},
        {"artist": "B", "title": "There", "error": "Private video"}]), encoding="utf-8")
    app = make_app(db)
    asked = {}
    real_choose = app.choose_tracks
    app.choose_tracks = lambda rows, pre, **kw: asked.update(rows=rows, pre=list(pre), **kw)  # cancel
    app.playlist.set("Other")
    app.refresh()
    app.retry_failed()
    there = app.lib.track_id("B", "There")
    assert [r["title"] for r in asked["rows"]] == ["Here", "There"] and asked["pre"] == [there] and asked["exact"]
    assert "1 of them are in 'Other'" in asked["header"]
    (_, where, _), (_, why, _) = asked["extra"]
    assert where[there] == "Other" and why[there] == "private video"

    lib = Library(db)
    lib.create_playlist("Empty")
    lib.close()
    app.refresh_playlists()
    app.playlist.set("Empty")
    app.retry_failed()
    assert asked["pre"] == [] and "None of them is in 'Empty'" in asked["header"]

    seen = {}

    def press_ok():  # the real dialog: only the preselected song is ticked, with its playlist and reason shown
        tree = app._last_chooser.choose["tree"]
        seen["values"] = [list(tree.item(i, "values")) for i in tree.get_children()]
        seen["selected"] = tree.selection()
        app._last_chooser.choose["ok"]()

    app.after(300, press_ok)
    chosen = real_choose(asked["rows"], [there], exact=True, extra=asked["extra"])
    assert [r["title"] for r in chosen] == ["There"] and seen["selected"] == (str(there),)
    assert seen["values"][1] == ["B", "There", "Other", "private video"]


def _row(lib, tid):
    return lib.conn.execute("SELECT * FROM tracks WHERE id=?", (tid,)).fetchone()


def _texts(widget):
    """The text of every label and button in a window."""
    out = []
    for w in widget.winfo_children():
        try:
            out.append(str(w.cget("text")))
        except Exception:
            pass
        out += _texts(w)
    return out


def test_the_app_deletes_imported_playlists_and_songs_files_to_the_bin(tmp_path, make_app, monkeypatch):
    from tkinter import messagebox

    db = tmp_path / "lib.db"
    lib = Library(db)
    lib.add_playlist("Mirror", [{"artist": "A", "title": t} for t in ("One", "Two", "Three", "Four")],
                     source="Spotify", url="https://open.spotify.com/playlist/x")
    ids = {t: lib.track_id("A", t) for t in ("One", "Two", "Three", "Four")}
    for t in ("One", "Two", "Four"):                       # Three has no file
        _long_mp3(tmp_path / f"{t}.mp3")
        lib.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (str(tmp_path / f"{t}.mp3"), ids[t]))
    lib.create_playlist("Mine", [ids["Two"]])
    lib.conn.commit()
    lib.close()
    app = make_app(db)

    def to_bin(paths):  # a stand-in for the Recycle Bin that, like it, cannot take a file some program has open
        for p in paths:
            try:
                os.remove(p)
            except OSError:
                pass

    monkeypatch.setattr(files, "_to_bin", to_bin)
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **kw: True)
    warned = []
    monkeypatch.setattr(messagebox, "showwarning", lambda *a, **kw: warned.append(a))
    local = lambda t: _row(app.lib, ids[t])["local_path"]  # noqa: E731

    one = _row(app.lib, ids["One"])
    app.player.set_queue([one], 0)                         # it is playing: the player lets go of it first
    app.delete_song_files([one, _row(app.lib, ids["Three"])])
    assert _wait_until(app, lambda: not app.busy) and app.player.current is None
    assert not (tmp_path / "One.mp3").exists() and local("One") is None and not warned
    assert "moved 1 file(s) to the" in app.status.get()

    seen = {}

    def answer():  # the real dialog: an imported playlist; the box for the files only it has
        win = app._last_ask
        seen["texts"] = " ".join(_texts(win))
        win.ask["files"].set(True)
        win.ask["delete"]()

    app.after(300, answer)
    assert app.delete_playlist("Mirror") is True
    assert "It was imported" in seen["texts"] and "files of the 1 song(s) no other" in seen["texts"]  # Four
    assert "1 song(s) are in another playlist too" in seen["texts"]                        # Two, in Mine
    assert _wait_until(app, lambda: not app.busy)
    assert app.lib.playlist_id("Mirror") is None and app.lib.stats()["tracks"] == 4
    assert not (tmp_path / "Four.mp3").exists() and local("Four") is None
    assert (tmp_path / "Two.mp3").exists() and local("Two")
    assert app.status.get().startswith("Deleted the playlist 'Mirror'; moved 1 file(s)")

    app.after(300, lambda: app._last_ask.destroy())        # closing the dialog keeps the playlist
    assert app.delete_playlist("Mine") is False and app.lib.playlist_id("Mine")
    app.busy = True                                        # a task may be using it: wait for it
    monkeypatch.setattr(messagebox, "showinfo", lambda *a, **kw: warned.append(a))
    assert app.delete_playlist("Mine") is False and "Wait for the task" in warned[-1][1]
    app.busy = False


# --- the song list draws only the rows on screen ------------------------------------------------------------------
def test_the_song_table_holds_any_number_of_rows_but_draws_only_those_on_screen(tk_root):
    from types import SimpleNamespace
    from tkinter import ttk

    from musiclib.ui.song_table import SongTable

    tk_root.geometry("420x320")
    table = SongTable(tk_root, columns=("n", "name"), show="headings")
    table.pack(fill="both", expand=True)
    scrolled = []
    table.set_scroll_command(lambda *f: scrolled.append(tuple(float(x) for x in f)))
    selects = []
    table.bind("<<TreeviewSelect>>", lambda e: selects.append(table.selection()))
    made = []

    def values_of(i):
        made.append(i)
        return (i, f"song {i}")

    ids = [str(i) for i in range(100_000)]
    table.set_rows(ids, values_of)
    _wait_for(tk_root, lambda: table._row_h)              # the real row height, once it is on screen
    assert ttk.Treeview.identify_region(table, 5, table._head_h - 2) == "heading"  # measured below the headings
    assert table._head_h + table._fit * table._row_h <= table.winfo_height()     # every row it counts is whole
    slots = ttk.Treeview.get_children(table)
    assert len(table.get_children()) == 100_000 and 3 <= len(slots) <= table._fit + 1 < 40
    assert len(set(made)) <= 21                           # only rows on screen were made (20 before it knew)
    assert table.identify_row(table.bbox("0")[1] + 2) == "0" and table.bbox("500") == ""
    assert scrolled[-1][0] == 0.0 and scrolled[-1][1] < 0.001

    table.yview_moveto(0.5)                               # the scrollbar dragged halfway
    top = table.yview()[0]
    assert abs(top - 0.5) < 0.001 and table.identify_row(table.bbox(str(table._top))[1] + 2) == str(table._top)
    table.see("99999")
    assert table.yview()[1] == 1.0 and table.bbox("99999")
    table._wheel(SimpleNamespace(delta=120))              # one notch up: three rows
    assert table._top == 100_000 - table._fit - 3

    def click(iid, how="one"):
        table.see(iid)
        x, y, w, h = table.bbox(iid)
        return table._click(SimpleNamespace(x=x + 5, y=y + h // 2), how)

    assert click("10") == "break" and table.selection() == ("10",)
    click("14", "range")                                  # Shift+click
    assert table.selection() == ("10", "11", "12", "13", "14")
    click("12", "toggle")                                 # Ctrl+click
    assert table.selection() == ("10", "11", "13", "14")
    table._key(1)                                         # Down from the last click
    assert table.selection() == ("13",) and table.focus() == "13"
    table._key("last", extend=True)                       # Shift+End: from 13 to the end
    assert len(table.selection()) == 100_000 - 13 and table.yview()[1] == 1.0
    table._key("first")
    assert table.selection() == ("0",) and table.yview()[0] == 0.0
    table._select_all()                                   # Ctrl+A
    assert table.selection() == tuple(ids)
    tk_root.update()
    assert selects and selects[-1] == tuple(ids)          # <<TreeviewSelect>> as the Treeview's own selection sends

    table.selection_set("3")
    table.mark("3")                                       # the song playing: its own colours, also when selected
    tk_root.update()
    tag_of = {table.identify_row(ttk.Treeview.bbox(table, s)[1] + 2): ttk.Treeview.item(table, s, "tags")[0]
              for s in ttk.Treeview.get_children(table) if ttk.Treeview.bbox(table, s)}  # the extra one may be hidden
    assert tag_of["3"] == "sel_playing" and tag_of["4"] == "even" and tag_of["5"] == "odd"
    table.set("4", "name", "renamed")
    assert table.set("4", "name") == "renamed" and table.set("4") == {"n": 4, "name": "renamed"}
    table.set_rows(["3", "x", "4"], lambda i: (i, "again"))  # rows still there stay selected
    assert table.selection() == ("3",) and table.get_children() == ("3", "x", "4") and table.index("x") == 1
    assert table.next("x") == "4" and table.next("4") == "" and not table.exists("5")
    assert len(ttk.Treeview.get_children(table)) == 3 and table.yview() == (0.0, 1.0)


def _wait_for(root, ok, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not ok():
        root.update()
        time.sleep(0.01)
    assert ok()


def test_the_song_list_shows_every_song_of_a_big_library(tmp_path, make_app, monkeypatch):
    from tkinter import ttk

    db = tmp_path / "lib.db"
    lib = Library(db)
    for n in range(5000):                                 # more than the 3000 the list used to stop at
        lib.upsert_track(f"Artist {n % 97:02d}", f"Song {n:04d}")
    lib.conn.commit()
    lib.close()
    app = make_app(db)
    assert len(app._shown) == 5000 and len(app.tree.get_children()) == 5000
    assert app.status.get().startswith("5000 shown | 5000 tracks")
    assert len(ttk.Treeview.get_children(app.tree)) < 60  # the Treeview itself holds only what is on screen
    middle = str(app._shown[2500]["id"])
    app.tree.see(middle)                                  # asked before the table knows how many rows fit
    assert _wait_until(app, lambda: app.tree._row_h)
    box = app.tree.bbox(middle)
    assert box and box[1] + box[3] <= app.tree.winfo_height()  # all of the row, not cut off under the edge

    reads = []
    real_tracks = app.lib.tracks
    monkeypatch.setattr(app.lib, "tracks", lambda *a, **kw: (reads.append(1), real_tracks(*a, **kw))[1])
    app._sort_by("title")                                 # another order: the songs are not read again
    assert reads == [] and [r["title"] for r in app._shown[:2]] == ["Song 0000", "Song 0001"]
    app._sort_by("title")
    assert app._shown[0]["title"] == "Song 4999" and app.tree.get_children()[0] == str(app._shown[0]["id"])
    app.search.set("song 4321")
    app.refresh(typed=True)
    assert reads == [] and [r["title"] for r in app._shown] == ["Song 4321"]
    app.search.set("")
    app.refresh(typed=True)

    app.tree.selection_set(app.tree.get_children())       # all 5000 selected: read in list order
    rows = app._selected_rows()
    assert len(rows) == 5000 and [r["id"] for r in rows] == [r["id"] for r in app._shown]
    last = app._shown[-1]
    app._mark_playing(last)                               # the playing song comes into view, marked
    assert app._playing_iid == str(last["id"]) and app.tree.bbox(str(last["id"]))
    assert _wait_until(app, lambda: len(app._hay) == 5000)  # the search texts are made while the app is idle


def test_the_side_scrollbar_keeps_a_handle_to_grab_and_goes_where_it_is_clicked(tk_root):
    import tkinter as tk

    from musiclib import theme
    from musiclib.ui import side_scroll
    from musiclib.ui.song_table import SongTable

    for n in (30, 41692):  # whatever the list's length, the two ends are reachable and places convert back
        for first in (0, 0.25, 1 - 20 / n):
            top, length = side_scroll.handle(500, first, first + 20 / n)
            assert length >= side_scroll.MIN_HANDLE and 0 <= top <= 500 - length
            assert abs(side_scroll.fraction(500, top, first, first + 20 / n) - first) < 0.005
    assert side_scroll.handle(500, 0, 1) == (0, 500)

    p = theme.PALETTES["dark"]
    tk_root.geometry("300x500")
    tree = SongTable(tk_root, columns=("a",), show="headings")
    tree.column("a", width=900)  # wider than the window: the bar must stay on screen
    bar = side_scroll.SideScroll(tk_root, tree.yview, lambda: p,
                                 lambda: side_scroll.place_text(tree.yview(), 10000, lambda i: f"song {i}"))
    tree.set_scroll_command(bar.set)
    bar.pack(side="right", fill="y")
    tree.pack(side="left", fill="both", expand=True)
    tree.set_rows([str(i) for i in range(10000)], lambda i: (i,))
    tk_root.deiconify()
    tk_root.update()
    h = bar.winfo_height()
    assert bar.winfo_x() + bar.winfo_width() <= tk_root.winfo_width() and len(bar.find_all()) == 1
    bar.event_generate("<ButtonPress-1>", x=8, y=h // 2)
    tk_root.update()
    assert abs(tree.yview()[0] - 0.5) < 0.02
    assert bar._bubble.cget("text").startswith("song ") and bar._bubble.cget("text").endswith("of 10,000")
    bar.event_generate("<B1-Motion>", x=8, y=h + 50, rootx=1, rooty=1)
    tk_root.update()
    assert tree.yview()[1] == 1.0
    bar.event_generate("<ButtonRelease-1>", x=8, y=h + 50)
    tk_root.update()
    assert bar._bubble is None and not [w for w in tk_root.winfo_children() if isinstance(w, tk.Label)]
    tree.set_rows(["1"], lambda i: (i,))
    tk_root.update()
    assert not bar.find_all()  # everything is on screen: no handle


def _drag_divider(app, by):
    """Drag the divider `by` pixels to the right and let go."""
    d = app._divider
    x = d.winfo_rootx() + 6
    d.event_generate("<ButtonPress-1>", x=6, y=50, rootx=x, rooty=200)
    d.event_generate("<B1-Motion>", x=6 + by, y=50, rootx=x + by, rooty=200)
    d.event_generate("<ButtonRelease-1>", x=6 + by, y=50, rootx=x + by, rooty=200)
    app.update()


def test_the_divider_shares_the_width_between_the_list_and_the_side_panel(tmp_path, make_app):
    from musiclib.ui import divider

    db = tmp_path / "t.db"
    Library(db).close()
    app = make_app(db)
    app.geometry("1010x660+0+0")
    app.update()
    side = lambda: app._divider._side.winfo_width()  # noqa: E731
    own, body = side(), app._divider.master
    _drag_divider(app, 0)
    assert side() == own and not app.lib.get_setting("side_width")  # a click is not a drag
    _drag_divider(app, -40)
    assert side() == own + 40 and app._divider._line is None
    _drag_divider(app, 2000)  # neither side disappears
    assert side() == divider.LEAST_SIDE
    _drag_divider(app, -2000)
    assert side() == body.winfo_width() - divider.WIDTH - divider.LEAST_MAIN
    _drag_divider(app, 50)
    chosen = side()
    app._close()

    app = make_app(db)  # as it was left
    app.geometry("1010x660+0+0")
    assert _wait_until(app, lambda: side() == chosen)
    for _ in range(2):
        app._divider.event_generate("<ButtonPress-1>", x=5, y=50)
        app._divider.event_generate("<ButtonRelease-1>", x=5, y=50)
    assert _wait_until(app, lambda: side() == own) and app.lib.get_setting("side_width") == ""


def test_columns_made_wider_than_the_list_stay_so_and_scroll_sideways(tmp_path, make_app):
    db = tmp_path / "t.db"
    with contextlib.closing(Library(db)) as l:
        l.upsert_track("Band", "Song")
        l.conn.commit()
    app = make_app(db)
    app.geometry("1010x660+0+0")
    _wait(app, 0.2)
    title = lambda: app.tree.column("title", "width")  # noqa: E731
    bar, before = app._songs_across, title()
    assert not bar.winfo_ismapped()
    edge = int(app._column_edges()[3]) - 1  # the title's right one
    assert app.tree.identify_region(edge, 8) == "separator"
    app.tree.event_generate("<ButtonPress-1>", x=edge, y=8)
    app.tree.event_generate("<B1-Motion>", x=edge + 200, y=8)
    app.tree.event_generate("<ButtonRelease-1>", x=edge + 200, y=8)
    assert _wait_until(app, bar.winfo_ismapped)
    wide = title()
    assert wide > before + 150 and app.tree.xview()[0] == 0
    app.tree.event_generate("<Shift-MouseWheel>", delta=-120, x=20, y=60)
    app.update()
    moved = app.tree.xview()[0]
    assert moved > 0 and app.tree.yview() == (0.0, 1.0)
    bar.event_generate("<ButtonPress-1>", x=bar.winfo_width() - 3, y=8)
    bar.event_generate("<ButtonRelease-1>", x=bar.winfo_width() - 3, y=8)
    app.update()
    assert app.tree.xview()[0] > moved and app.tree.xview()[1] == 1.0
    _drag_divider(app, -30)  # another width of the list does not take it back
    assert title() == wide
    app._close()

    app = make_app(db)
    app.geometry("1010x660+0+0")
    assert _wait_until(app, lambda: app._songs_across.winfo_ismapped() and title() == wide)
    app._unwiden_columns()
    assert _wait_until(app, lambda: not app._songs_across.winfo_ismapped()) and title() < wide
    assert sum(app._widths_shown()) <= app.tree.winfo_width()
    fitted = app._widths_shown()
    _drag_divider(app, -60)  # less room and then the same again: the columns are as they were
    _drag_divider(app, 60)
    assert app._widths_shown() == fitted
    app._close()
    with contextlib.closing(Library(db)) as l:
        l.set_setting("column_widths", '{"widths": 3')  # damaged: the usual ones
    assert make_app(db)._own_widths["title"] == 250


def test_show_in_explorer_selects_the_songs_file(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(files.subprocess, "Popen", ran.append)
    song = tmp_path / "Ação, é & co.mp3"
    assert not files.reveal(str(song)) and not ran
    song.write_bytes(b"x")
    assert files.reveal(str(song)) and len(ran) == 1
    if os.name == "nt":
        assert ran == [f'explorer.exe /select,"{song}"']


def test_the_song_list_has_columns_to_choose_and_reads_album_and_year_from_the_files(tmp_path, make_app):
    from mutagen.easyid3 import EasyID3

    db, song = tmp_path / "l.db", tmp_path / "a.mp3"
    lib_ = Library(db)
    a = lib_.upsert_track("A", "Has a file", local_path=str(song), duration=61)
    b = lib_.upsert_track("B", "No file")
    lib_.conn.commit()
    lib_.close()
    song.write_bytes((b"\xff\xfb\x90\x00" + b"\0" * 413) * 20)
    tag = EasyID3()
    tag["album"], tag["date"] = "Transa", "1972-01-01"
    tag.save(str(song))

    app = make_app(db)
    cell = lambda tid, col: str(app.tree.set(str(tid), col))  # noqa: E731
    assert _wait_until(app, lambda: cell(a, "album") == "Transa", 5)
    assert cell(a, "year") == "1972" and cell(a, "duration") == "1:01" and cell(a, "path") == str(song)
    assert cell(a, "added") == time.strftime("%Y-%m-%d") and cell(b, "album") == "" == cell(b, "path")
    assert not files.unread_details(app.lib)
    for _ in range(2):  # both ways, the song without an album is last
        app._sort_by("album")
        assert app.tree.get_children() == (str(a), str(b))

    shown = lambda: [str(c) for c in app.tree["displaycolumns"]]  # noqa: E731
    assert "album" in shown() and "path" not in shown()
    app._column_on["path"].set(True)
    app._column_on["owner"].set(False)
    app._columns_changed()
    app.update()
    assert "path" in shown() and "owner" not in shown()
    app._column_on["owner"].set(True)
    app._column_on["year"].set(True)
    for size in ("1000x640", "1400x700"):  # every column fits, in the narrowest window too
        app.geometry(size)
        _wait(app, 0.2)
        app._apply_columns()
        widths = [app.tree.column(c, "width") for c in shown()]
        assert len(widths) == 13 and sum(widths) <= app.tree.winfo_width() and min(widths) >= 20
    real_width = app.tree.winfo_width
    for room in (580, 626, 692, 950, 1900):  # the room differs between systems: the side panel's fonts do
        app.tree.winfo_width = lambda room=room: room
        app._apply_columns()
        assert sum(app.tree.column(c, "width") for c in shown()) <= room
    app.tree.winfo_width = real_width
    app._column_on["owner"].set(False)
    app._column_on["year"].set(False)
    app._columns_changed()
    from types import SimpleNamespace

    from musiclib import menus
    opened = []
    real, menus.Menu.post = menus.Menu.post, lambda self, *a, **kw: opened.append(self)
    try:  # a right click on a heading lists the columns instead of a song's actions
        app._tree_menu(SimpleNamespace(x=80, y=15, x_root=0, y_root=0))
    finally:
        menus.Menu.post = real
    item = next(i for i in opened[0].items if i.label == "Year")
    assert "Title" not in opened[0].labels() and not item.variable.get()
    item.variable.set(True)
    item.command()
    assert "year" in shown()
    app.show.set("local")
    app._show_changed()
    app._close()
    again = make_app(db)
    columns = [str(c) for c in again.tree["displaycolumns"]]
    assert "path" in columns and "owner" not in columns and again.show.get() == "local"
    assert again.tree.get_children() == (str(a),)


def test_album_and_year_survive_a_file_without_tags_and_an_older_library_gets_the_columns(tmp_path):
    db = tmp_path / "old.db"
    Library(db).close()
    c = sqlite3.connect(db)
    for col in ("album", "year", "tags_path", "track_no", "genre", "favourite"):
        c.execute(f"ALTER TABLE tracks DROP COLUMN {col}")
    c.close()
    lib_ = Library(db)
    t = lib_.upsert_track("A", "S", local_path="x.mp3")
    # read by an older version after the column was there, so without the genre: read once more, and only once
    lib_.conn.execute("UPDATE tracks SET tags_path=local_path")
    lib_.conn.execute("DELETE FROM settings WHERE key='details_read'")
    lib_.conn.commit()
    lib_.close()
    lib_ = Library(db)
    assert files.unread_details(lib_) == [(t, "x.mp3")]
    lib_.conn.execute("UPDATE tracks SET tags_path=local_path")
    lib_.conn.commit()
    lib_.close()
    lib_ = Library(db)
    assert not files.unread_details(lib_)
    files.save_details(lib_, [(t, "x.mp3", "Late", "1990", 1, "Pop", 4.0)])  # read before, and maybe edited since
    assert _row(lib_, t)["album"] is None
    lib_.conn.execute("UPDATE tracks SET tags_path=NULL")
    files.save_details(lib_, [(t, "x.mp3", "Album", "1999", 3, "Rock", 5.0), (t, "other.mp3", "Wrong", "1", 1, "Pop", 1.0)])
    lib_.conn.execute("UPDATE tracks SET local_path='y.mp3'")
    assert files.unread_details(lib_) == [(t, "y.mp3")]
    files.save_details(lib_, [(t, "y.mp3", None, None, None, None, None)])
    r = _row(lib_, t)
    assert (r["album"], r["year"], r["genre"], r["duration"]) == ("Album", "1999", "Rock", 5.0) and not files.unread_details(lib_)
    lib_.close()


def test_dragging_a_heading_moves_its_column_and_a_click_still_sorts(tmp_path, make_app):
    db = tmp_path / "l.db"
    app = make_app(db)
    app.set_view("songs")
    tree = app.tree
    assert _wait_until(app, lambda: tree.identify_region(60, 15) == "heading")
    shown = lambda: [str(c) for c in tree["displaycolumns"]]  # noqa: E731

    def middle(col):
        i = shown().index(col)
        return int(sum(app._column_edges()[i:i + 2]) / 2)

    def mouse(x0, x1):
        tree.event_generate("<ButtonPress-1>", x=x0, y=15)
        for x in (x0, (x0 + x1) // 2, x1):
            tree.event_generate("<B1-Motion>", x=x, y=15, rootx=x, rooty=15)
        app.update()
        assert bool(app._column_line.winfo_ismapped()) == (abs(x1 - x0) >= 8)  # the line where it would go
        tree.event_generate("<ButtonRelease-1>", x=x1, y=15)
        _wait(app, 0.05)

    errors = []
    app.report_callback_exception = lambda *a: errors.append(a)
    before, sort = shown(), app._sort
    mouse(middle("duration"), int(app._column_edges()[shown().index("artist")]) + 2)
    assert shown() == ["order", "duration", "artist"] + [c for c in before if c not in ("order", "duration", "artist")]
    assert app._sort == sort and not app._column_line.winfo_ismapped()
    mouse(middle("artist"), int(app._column_edges()[-1]))
    assert shown()[-1] == "artist" and app._sort == sort
    mouse(middle("title"), middle("title") + 2)  # a click with a shaky hand
    assert app._sort[0] == "title" and shown()[-1] == "artist" and not errors

    app._column_on["duration"].set(False)  # hidden and shown again, it is where it was put
    app._columns_changed()
    app._column_on["duration"].set(True)
    app._columns_changed()
    order = shown()
    assert order[1] == "duration"
    app._close()
    again = make_app(db)
    assert [str(c) for c in again.tree["displaycolumns"]] == order
    again._reset_columns()
    assert [str(c) for c in again.tree["displaycolumns"]] == before


def _album_library(db, root):
    """Two artists' "Greatest Hits", a soundtrack, and files in nested folders. {title: id}"""
    lib_ = Library(db)
    ids = {}
    for n, (artist, title, album, number, where) in enumerate([
            ("Queen", "Second", "Greatest Hits", 2, "rock/queen"), ("Queen, Bowie", "First", "Greatest Hits", 1, "rock/queen"),
            ("Cartola", "Alvorada", "Greatest Hits", 1, "samba"),
            ("X", "s1", "The Film", 1, "2024"), ("Y", "s2", "The Film", 2, "2024"), ("Z", "s3", "The Film", 3, "2024"),
            ("W", "Loose", None, None, "")]):
        path = root / where / f"{n}.mp3"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        ids[title] = lib_.upsert_track(artist, title, local_path=str(path), duration=60)
        lib_.conn.execute("UPDATE tracks SET album=?, track_no=?, tags_path=local_path WHERE id=?",
                          (album, number, ids[title]))
    lib_.conn.commit()
    return lib_, ids


def test_albums_and_folders_group_the_songs(tmp_path):
    from musiclib import browse

    root = tmp_path / "Songs"
    lib_, ids = _album_library(tmp_path / "l.db", root)
    titles = {k: [r["title"] for r in rows] for k, rows in browse.album_songs(lib_).items()}
    assert titles == {("greatest hits", "queen"): ["First", "Second"], ("greatest hits", "cartola"): ["Alvorada"],
                      ("the film", browse.VARIOUS): ["s1", "s2", "s3"]}
    rows = {r["name"]: r for r in browse.summaries(lib_, "folder")}
    assert {n: r["songs"] for n, r in rows.items()} == {  # "rock" holds only "queen": it would say the same
        str(root): 7, os.path.join("rock", "queen"): 2, "samba": 1, "2024": 3}
    film = next(r for r in browse.summaries(lib_, "album") if r["name"] == "The Film")
    assert film["artist"] == browse.VARIOUS and film["seconds"] == 180
    row = _row(lib_, ids["First"])
    assert browse.key_of(lib_, "album", row) == ("greatest hits", "queen")
    assert browse.key_of(lib_, "folder", row) == str(root / "rock" / "queen")
    assert browse.key_of(lib_, "album", _row(lib_, ids["Loose"])) is None
    lib_.close()


def test_browsing_by_album_and_folder_in_the_app(tmp_path, make_app, monkeypatch):
    db, root = tmp_path / "l.db", tmp_path / "Songs"
    lib_, ids = _album_library(db, root)
    lib_.create_playlist("Mine", [ids["Loose"]])
    lib_.close()
    app = make_app(db)
    errors = []
    app.report_callback_exception = lambda *a: errors.append(a)
    shown = lambda: [r["title"] for r in app._shown]  # noqa: E731
    heading = lambda c: app.tree.heading(c, "text")  # noqa: E731
    assert heading("artist") == "Artist▲" and heading("title") == "Title"
    app._sort_by("title")
    app._sort_by("title")
    assert heading("title") == "Title▼" and heading("artist") == "Artist"

    app.search.set("film")  # only in the album's name
    app._search_now()
    assert sorted(shown()) == ["s1", "s2", "s3"]

    app.set_view("albums")
    page = app.pages["albums"]
    assert len(page.rows) == 2 and "1 with one song" in app.status.get()
    page.filter.set("cartola")  # a filter looks in those too
    assert [r["artist"] for r in page.rows.values()] == ["Cartola"]
    page.filter.set("")
    page.ones.set(True)
    page._ones_changed()
    assert len(page.rows) == 3 and not app._songs_view.winfo_ismapped()
    page.tree.selection_set(next(i for i, r in page.rows.items() if r["artist"].startswith("Queen")))
    page.open_selected()
    app.update()
    assert app.view.get() == "songs" and shown() == ["First", "Second"] and heading("order") == "#▲"
    assert app._group_bar.winfo_ismapped() and "Greatest Hits" in app._group_text.get()
    app._close_group()
    app.update()
    assert len(shown()) == 7 and not app._group_bar.winfo_ismapped()

    app.open_group("folder", str(root / "2024"))
    assert shown() == ["s1", "s2", "s3"]
    app.playlist.set("Mine")  # choosing a playlist leaves the folder
    app.refresh()
    app.update()
    assert shown() == ["Loose"] and not app._group_bar.winfo_ismapped()

    app.set_view("folders")
    page = app.pages["folders"]
    page.filter.set("SAMBA")
    assert [r["name"] for r in page.rows.values()] == ["samba"]
    page.sort_by("songs")
    queued = []
    monkeypatch.setattr(app, "_queue_add", lambda rows, where: queued.append(([r["title"] for r in rows], where)))
    app.play_groups("folder", [str(root / "samba"), str(root / "rock" / "queen")], "last")
    assert queued == [(["Alvorada", "Second", "First"], "last")] and not errors
    app._close()
    assert make_app(db).view.get() == "folders"  # the page is kept


def test_the_app_starts_without_what_it_may_not_need():
    import subprocess

    code = "import sys, musiclib.gui; print([m for m in ('requests', 'pygame', 'yt_dlp') if m in sys.modules])"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip() == "[]"


def test_an_unfinished_download_that_does_not_say_its_length_can_be_moved_in(tmp_path, make_app, monkeypatch):
    from mutagen.id3 import APIC, ID3

    from musiclib import player

    song = tmp_path / "a.mp3"
    frame = bytes([0xFF, 0xFB, 0x90, 0x00]) + bytes(413)  # 128 kbps: 0.026 s
    empty = bytearray(frame)
    empty[36:52] = b"Xing" + (3).to_bytes(4, "big") + bytes(8)  # what is filled in at the end of a download: 0 frames, 0 bytes
    song.write_bytes(bytes(empty) + frame * 1540)
    assert files.read_details(str(song))[4] is None
    assert player._length(song) == pytest.approx(40, abs=.5)
    t = ID3()
    t.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=bytes(400_000)))
    t.save(str(song))
    assert player._length(song) == pytest.approx(40, abs=.5)  # the cover is not sound
    db = tmp_path / "l.db"
    with contextlib.closing(Library(db)) as l:
        l.upsert_track("A", "One", local_path=str(song), duration=0.0)
        l.conn.commit()
    app = make_app(db)
    app._start_queue(list(app._shown), 0)
    assert app.dur_text.get() == "0:40" and 39 < float(app.seek.cget("to")) < 41
    app.seek_var.set(20)
    app._seek_release(None)
    assert 20 <= app.player.position() < 23
    app.player.duration, sought = None, []  # nothing tells it: the slider stays at the start and does nothing
    monkeypatch.setattr(app.player, "seek", sought.append)
    app._tick()
    assert app.seek_var.get() == 0
    app.seek_var.set(1)
    app._seek_release(None)
    assert sought == []


def test_the_queue_comes_back_once_the_sound_is_loaded(tmp_path, make_app, monkeypatch):
    from musiclib import player

    db = tmp_path / "l.db"
    lib_ = Library(db)
    ids = [lib_.upsert_track("A", t, local_path=str(_mp3(tmp_path / f"{t}.mp3")), duration=30) for t in ("One", "Two")]
    lib_.set_settings({"shuffle": "1", "session": json.dumps({"queue": ids, "order": [0, 1], "index": 1, "pos": 4.0})})
    lib_.close()
    loaded, real = threading.Event(), player.available
    monkeypatch.setattr(player, "available", lambda: loaded.wait(10) and real())
    monkeypatch.setattr(player, "loaded", loaded.is_set)  # as in a program just started
    saved = lambda: json.loads(app.lib.get_setting("session"))["queue"]  # noqa: E731
    app = make_app(db)
    app.update()
    assert app.player.current is None and app.shuffle_var.get()  # the window is there, the song not yet
    app._save_session(final=True)
    assert saved() == ids  # closed now, nothing is lost
    loaded.set()
    assert _wait_until(app, lambda: app.player.current is not None)
    assert app.player.current["title"] == "Two" and app.player.paused and app.now_title.get() == "Two"
    app._restoring = True
    app.player.set_queue(app._shown[:1], 0)  # you were quicker
    app._sound_loaded()
    assert app.player.current["title"] == "One" and len(app.player.queue) == 1
    app._save_session()
    assert saved() == ids[:1]


def test_the_playlists_tab_is_filled_when_it_is_opened(tmp_path, make_app):
    db = tmp_path / "l.db"
    with contextlib.closing(Library(db)) as l:
        for n in ("Aa", "Bb"):
            l.create_playlist(n)
    app = make_app(db)
    app.update()
    assert app._pl_names == ["Aa", "Bb"] and app.pl_list.size() == 0
    app.nb.select(1)
    assert _wait_until(app, lambda: app.pl_list.size() == 2)
    app.nb.select(0)
    app.update()
    app.lib.create_playlist("Cc")
    app.refresh_playlists()
    assert app.pl_list.size() == 0  # no old rows that would stand for other playlists
    app._show_in_playlists_tab("Cc")
    assert app.pl_list.size() == 3 and app._pl_tab_selected() == "Cc"
    app.update()
    assert app.pl_list.size() == 3 and app._pl_tab_selected() == "Cc"


def test_a_slow_disk_does_not_hold_the_window_for_a_cover(tmp_path, make_app, monkeypatch):
    image = pytest.importorskip("PIL.Image")
    db = tmp_path / "l.db"
    with contextlib.closing(Library(db)) as l:
        ids = [l.upsert_track("A", t, local_path=str(tmp_path / f"{t}.mp3")) for t in ("One", "Two", "Three")]
        l.conn.commit()
    for t in ("One", "Two", "Three"):
        (tmp_path / f"{t}.mp3").write_bytes(b"x")
    buf = io.BytesIO()
    image.new("RGB", (900, 900), (200, 30, 30)).save(buf, "JPEG")
    disk, read = threading.Event(), []

    def cover(path):
        read.append(os.path.basename(path))
        disk.wait(10)
        return None if "Three" in path else buf.getvalue()

    monkeypatch.setattr(tags, "read_cover", cover)
    app = make_app(db)

    def choose(tid):
        app.tree.selection_set(str(tid))
        app.update()

    began = time.monotonic()
    for tid in ids:
        choose(tid)
    assert time.monotonic() - began < 5 and app.preview_title.get() == "Three"
    assert _wait_until(app, lambda: read)
    _wait(app, 0.3)
    assert app._preview_img is app._preview_blank and not app.preview.cget("text")  # still being read
    choose(ids[1])
    disk.set()
    assert _wait_until(app, lambda: app._preview_img is not app._preview_blank)
    assert app.preview_title.get() == "Two" and app._preview_img.width() == app._preview_blank.width()
    assert _wait_until(app, lambda: not app._covers_busy) and read == ["One.mp3", "Two.mp3"]  # not those passed by
    choose(ids[2])
    assert _wait_until(app, lambda: "No cover art" in app.preview.cget("text"))
    n = len(read)
    choose(ids[1])  # known by now: at once
    assert app._preview_img is not app._preview_blank and len(read) == n


def test_the_songs_are_read_again_only_when_the_library_changed(tmp_path, make_app, monkeypatch):
    db = tmp_path / "l.db"
    with contextlib.closing(Library(db)) as l:
        a, b = l.upsert_track("A", "One"), l.upsert_track("B", "Two")
        l.save_smart("Not played", "plays:0")
        l.conn.commit()
    app = make_app(db)
    reads, real = [], app._base_rows
    monkeypatch.setattr(app, "_base_rows", lambda: reads.append(1) or real())
    again = lambda: (reads.clear(), app.refresh(), len(reads))[-1]  # noqa: E731
    plays = lambda tid: str(app.tree.set(str(tid), "plays"))  # noqa: E731
    app.refresh()
    assert again() == 0
    app.set_view("albums")
    app.set_view("songs")
    assert again() == 0 and not reads  # another page and back; the page is remembered in the settings
    app.lib.edit_track(a, {"title": "Uno"})
    assert again() == 1 and "Uno" in [r["title"] for r in app._shown]
    with contextlib.closing(Library(db)) as other:  # a background task
        other.upsert_track("C", "Three")
        other.conn.commit()
    assert again() == 1 and len(app._shown) == 3

    app._sort_by("plays")
    app._sort_by("plays")
    reads.clear()
    app._play_counted(_row(app.lib, b))  # a listen: only its own row
    assert plays(b) == "1"
    app.search.set("two")
    app._search_now()
    assert not reads and app._shown[0]["play_count"] == 1
    app.search.set("")
    app._search_now()
    app.refresh()
    assert not reads and app._shown[0]["id"] == b and plays(b) == "1"
    with contextlib.closing(Library(db)) as other:
        other.upsert_track("D", "Four")
        other.conn.commit()
    app._play_counted(_row(app.lib, b))  # but not when more has changed
    assert again() == 1 and len(app._shown) == 4 and plays(b) == "2"
    app.playlist.set("★ Not played")
    app.refresh()
    assert a in [r["id"] for r in app._shown]
    app._play_counted(_row(app.lib, a))
    app.refresh()
    assert a not in [r["id"] for r in app._shown]


def test_the_albums_page_shows_a_grid_of_covers(tmp_path, make_app, monkeypatch):
    image = pytest.importorskip("PIL.Image")
    from pathlib import Path
    from types import SimpleNamespace

    from musiclib.ui import cover_grid

    db = tmp_path / "l.db"
    lib_ = Library(db)
    for n in range(300):
        tid = lib_.upsert_track(f"Artist {n:03}", "Song", local_path=str(tmp_path / f"{n:03}.mp3"), duration=60)
        lib_.conn.execute("UPDATE tracks SET album=?, year=?, tags_path=local_path WHERE id=?",
                          (f"Album {n:03}" + " with a very long name" * (n == 1), str(1700 + n), tid))
    lib_.conn.commit()
    lib_.close()
    buf = io.BytesIO()
    image.new("RGB", (400, 300), (200, 30, 30)).save(buf, "PNG")
    read = []

    def cover(path):
        read.append(path)
        return {"000": None, "002": b"not a picture"}.get(Path(path).stem, buf.getvalue())

    monkeypatch.setattr(tags, "read_cover", cover)
    monkeypatch.setattr("musiclib.ui.library_tools.LibraryTools._check_files_soon", lambda *a, **k: None)
    app = make_app(db)
    errors = []
    app.report_callback_exception = lambda *a: errors.append(a)
    app.set_view("albums")
    page = app.pages["albums"]
    page.ones.set(True)
    page._ones_changed()
    grid = page.grid
    assert not grid.winfo_ismapped() and read == []  # the table, until you choose
    page.look.set("covers")
    page._look_changed()
    app.update()
    assert grid.winfo_ismapped() and not page.tree.winfo_ismapped()
    ids = list(page.rows)
    assert _wait_until(app, lambda: all(grid._items[n][3] in grid._images for n in grid._cells))
    assert len(read) < 60  # only those on screen
    files = [grid._items[n][3] for n in range(3)]
    assert grid._images[files[0]] is None and grid._images[files[2]] is None  # no cover, a damaged one
    assert grid._images[files[1]].width() == cover_grid.SIZE
    texts = [grid.itemcget(i, "text") for i in grid.find_withtag("c1") if grid.type(i) == "text"]
    assert texts[0].endswith("…") and texts[1] == "Artist 001 · 1701"

    def click(n, state=0):
        x, y = grid._place(n)
        grid._press(SimpleNamespace(x=x + 20, y=y + 20 - int(grid.canvasy(0)), state=state))

    click(1)
    assert [r["artist"] for r in page.selected()] == ["Artist 001"] and "Artist 001" in app.detail.get()
    click(3, state=0x1)
    assert len(page.selected()) == 3
    click(2, state=0x4)
    assert page.tree.selection() == (ids[1], ids[3]) and grid._selected == {ids[1], ids[3]}

    grid._key(len(ids), False)  # End
    app.update()
    assert page.tree.selection() == (ids[-1],) and 299 in grid._cells and len(grid._cells) < 60
    assert _wait_until(app, lambda: grid._images.get(grid._items[299][3]))
    page._sort_chosen("year")
    page.sort_by("year")
    assert page._sort_box.get() == "Year" and page._sort_way.cget("text") == "▼"
    assert grid._items[0][2] == "Artist 299 · 1999" and [r["year"] for r in page.selected()] == ["1999"]
    assert grid.canvasy(0) == 0  # sorted: from the top again
    page.filter.set("artist 299")
    app.update()
    assert len(grid._items) == 1 and grid._cells == {0}
    page.filter.set("")
    app.update()
    grid.yview_moveto(0.5)
    first = grid.first_shown()
    assert first > 50
    for across in (2, 7):  # narrower, wider: the same albums stay on screen
        grid.winfo_width = lambda across=across: across * cover_grid.CELL_W + 5
        grid._layout()
        assert grid._across == across and first in grid._cells and first - grid.first_shown() < across
        first = grid.first_shown()
    for start in range(0, 130, 7):  # wherever it was: no row higher, or it would creep up with each new width
        grid.winfo_width = lambda: 2 * cover_grid.CELL_W + 5
        grid._layout()
        grid.yview_moveto(start / 150)
        first = grid.first_shown()
        grid.winfo_width = lambda: 3 * cover_grid.CELL_W + 5
        grid._layout()
        assert 0 <= first - grid.first_shown() < 3, start
    grid.yview_moveto(0.5)
    del grid.winfo_width
    grid._layout()
    app.toggle_theme()
    app.update()
    assert grid.cget("bg") == app.p["surface"]
    grid._key(-len(ids), False)  # Home
    page.open_selected()
    assert app.view.get() == "songs" and [r["artist"] for r in app._shown] == ["Artist 299"] and not errors
    app.set_view("albums")
    app._close()
    again = make_app(db).pages["albums"]  # the choice is kept
    assert again.look.get() == "covers" and again.grid.winfo_manager() and not again.tree.winfo_manager()


# ---- repeated scans, errors, backups, favourites, Check files, yt-dlp ---------------------------------------------
def _mp3(path, kbps=128, seconds=30, **tag):
    """A silent mp3 of this bitrate and length, with these tags."""
    from mutagen.easyid3 import EasyID3

    size = 144 * kbps * 1000 // 44100
    frame = b"\xff\xfb" + bytes([{64: 0x50, 96: 0x70, 128: 0x90, 192: 0xB0, 320: 0xE0}[kbps]]) + b"\0" * (size - 3)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(frame * int(seconds * 44100 / 1152 + 1))
    if tag:
        easy = EasyID3()
        easy.update(tag)
        easy.save(str(path))
    return str(path)


def test_a_second_scan_adds_nothing_and_merges_what_an_earlier_one_added_twice(tmp_path):
    lib_, music = _lib(), tmp_path / "music"
    real = lib_.upsert_track("Misfits", "Die, Die My Darling", url="https://open.spotify.com/track/1")
    path = _mp3(music / "a.mp3", artist="Misfits", title="Die Die My Darlin")
    assert files.scan_folder(lib_, music)["fuzzy"] == 1
    again = files.scan_folder(lib_, music)
    assert (again["known"], again["orphans"], again["merged"]) == (1, 0, 0)  # nothing to read in it any more
    again = files.scan_folder(lib_, music, again=True)  # unless asked for
    assert (again["known"], again["matched"], again["orphans"], again["merged"]) == (0, 1, 0, 0)

    extra = lib_.upsert_track("Misfits", "Die Die My Darlin", local_path=path)  # what a second scan used to add
    lib_.record_play(extra)
    assert files.scan_folder(lib_, music)["merged"] == 1
    r = lib_.conn.execute("SELECT * FROM tracks").fetchall()
    assert len(r) == 1 and (r[0]["id"], r[0]["local_path"], r[0]["play_count"]) == (real, path, 1)
    assert files.scan_folder(lib_, music)["merged"] == 0

    os.rename(path, music / "b.mp3")  # renamed outside musiclib: found again, not added again
    assert files.scan_folder(lib_, music)["orphans"] == 0
    assert _row(lib_, real)["local_path"] == str(music / "b.mp3")

    mine = lib_.upsert_track("X", "In a playlist", local_path=str(music / "b.mp3"))  # not only a file: never merged away
    lib_.create_playlist("P", [mine])
    files.scan_folder(lib_, music)
    assert _row(lib_, mine) is not None and _row(lib_, real) is not None


def test_a_scan_reads_only_new_and_changed_files(tmp_path, monkeypatch):
    lib_, music = _lib(), tmp_path / "music"
    for n in (1, 2, 3):
        _mp3(music / "in" / f"{n}.mp3", artist="Band", title=f"Song {n}", album="Old")
    read = []
    tags_of = files.read_tags
    monkeypatch.setattr(files, "read_tags", lambda p: read.append(p.name) or tags_of(p))
    scan = lambda **kw: files.scan_folder(lib_, music, **kw)  # noqa: E731
    song = lambda n: lib_.conn.execute("SELECT * FROM tracks WHERE title=?", (f"Song {n}",)).fetchone()  # noqa: E731
    first = scan()
    assert (first["new"], first["known"], len(read)) == (3, 0, 3)
    files.save_details(lib_, [(t, p, *files.read_details(p)) for t, p in files.unread_details(lib_)])
    read.clear()
    assert scan()["known"] == 3 and not read

    _mp3(music / "4.mp3", artist="Band", title="Song 4")
    _mp3(music / "in" / "2.mp3", artist="Band", title="Song 2", album="New", genre="Rock")  # tagged by another program
    res = scan()
    assert sorted(read) == ["2.mp3", "4.mp3"] and (res["new"], res["known"]) == (1, 2)
    assert (song(2)["id"], song(2)["local_path"]) in files.unread_details(lib_)  # its album is read again too
    read.clear()

    tid = song(1)["id"]  # moved and renamed, and its name was edited: told by its size and time, without reading it
    lib_.edit_track(tid, {"title": "Another name"})
    os.makedirs(music / "other")
    os.rename(music / "in" / "1.mp3", music / "other" / "x.mp3")
    res = scan()
    assert (res["moved"], res["new"], res["orphans"], read) == (1, 0, 0, [])
    assert _row(lib_, tid)["local_path"] == str(music / "other" / "x.mp3")

    os.remove(music / "other" / "x.mp3")
    shutil.copy(music / "4.mp3", music / "4 again.mp3")
    res = scan()
    assert (res["replaced"], res["copies"]) == (1, 0) and scan()["known"] == 4  # as good: the song plays the new one
    assert song(4)["local_path"] == str(music / "4 again.mp3")
    os.remove(music / "4 again.mp3")  # ...and the other one again when that goes
    read.clear()
    assert scan()["moved"] == 1 and song(4)["local_path"] == str(music / "4.mp3") and not read
    _mp3(music / "4 bad.mp3", kbps=64, artist="Band", title="Song 4")
    assert scan()["copies"] == 1 and song(4)["local_path"] == str(music / "4.mp3")  # never a worse one
    read.clear()
    assert scan(again=True)["known"] == 0 and len(read) == 4
    assert song(4)["local_path"] == str(music / "4.mp3")
    assert files.scan_folder(lib_, tmp_path / "not there")["files"] == 0


def test_editing_details_gives_the_folder_watch_nothing_to_read(tmp_path):
    from musiclib import details

    lib_, music = _lib(), tmp_path / "music"
    _mp3(music / "1.mp3", artist="Band", title="Song")
    files.scan_folder(lib_, music)
    tid = lib_.conn.execute("SELECT id FROM tracks").fetchone()[0]
    done = details.edit(lib_, tid, {"title": "Other", "album": "Disc"})
    assert files.news(lib_, files.listing(music)) == ([], {})
    details.undo(lib_, done)
    assert files.news(lib_, files.listing(music)) == ([], {})
    tags.write_tags(music / "1.mp3", "Band", "Not by musiclib's window", overwrite=True)
    os.utime(music / "1.mp3", (time.time() + 5,) * 2)  # some file systems tell times only roughly
    assert files.news(lib_, files.listing(music))[0] == [str(music / "1.mp3")]


def test_the_first_scan_of_a_folder_leaves_songs_the_file_they_have(tmp_path):
    lib_, music = _lib(), tmp_path / "music"
    mine = _mp3(music / "Album" / "1.mp3", kbps=192, artist="Band", title="Mine")
    _mp3(music / "Z" / "1.mp3", kbps=320, artist="Band", title="Mine")
    tid = lib_.upsert_track("Band", "Mine", local_path=mine)
    _mp3(music / "Album" / "2.mp3", kbps=96, artist="Band", title="New")
    good = _mp3(music / "Z" / "2.mp3", kbps=320, artist="Band", title="New")
    res = files.scan_folder(lib_, music)
    assert (res["new"], res["copies"], res["replaced"]) == (1, 1, 0)
    assert _row(lib_, tid)["local_path"] == mine  # chosen before, whatever else there is
    assert lib_.conn.execute("SELECT local_path FROM tracks WHERE title='New'").fetchone()[0] == good


def test_a_watched_folder_leaves_files_that_are_not_finished(tmp_path):
    lib_, music = _lib(), tmp_path / "music"
    good, part = _mp3(music / "a.mp3", artist="Band", title="Whole"), music / "b.mp3"
    part.write_bytes(b"\0" * 5000)  # room made for a download
    found = files.listing(music)
    assert files.news(lib_, found) == ([good, str(part)], {})
    res = files.scan_folder(lib_, music, found=found)
    assert res["new"] == 1 and [r["title"] for r in lib_.conn.execute("SELECT title FROM tracks")] == ["Whole"]
    assert files.news(lib_, files.listing(music)) == ([], {})  # not tried again until it changes
    _mp3(part, artist="Band", title="Came later")
    assert files.scan_folder(lib_, music, found=found)["new"] == 0  # no longer as listed: still being written
    assert files.scan_folder(lib_, music, found=files.listing(music))["new"] == 1
    os.remove(good)
    todo, gone = files.news(lib_, files.listing(music))
    assert todo == [] and list(gone.values()) == [good]


def _until(true, seconds=5.0, app=None):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "it did not happen"
        if app is not None:
            app.update()
        time.sleep(0.02)


def test_songs_added_to_a_watched_folder_show_up_by_themselves(tmp_path, make_app, monkeypatch):
    from tkinter import messagebox

    from musiclib import watch
    from musiclib.ui import music_folders

    monkeypatch.setattr(watch, "SETTLE", 0.2)
    monkeypatch.setattr(watch, "POLL", 0.2)
    monkeypatch.setattr(watch, "BREATH", 0.05)
    monkeypatch.setattr(music_folders, "START_AFTER", 1)
    asked, answers = [], [False, True]
    monkeypatch.setattr(messagebox, "askyesno", lambda title, text, **kw: asked.append(text) or answers.pop(0))
    monkeypatch.setattr(messagebox, "showinfo", lambda title, text, **kw: asked.append(text))
    music = tmp_path / "music"
    for n in (1, 2):
        _mp3(music / f"{n}.mp3", artist="Band", title=f"Song {n}")
    app = make_app(tmp_path / "l.db")
    titles = lambda: sorted(r["title"] for r in app._shown)  # noqa: E731

    app.scan(str(music))  # a scan by hand offers to watch the folder, until the answer is no
    _until(lambda: asked, app=app)
    assert "2 new songs" in asked[0] and "Watch this folder" in asked[0] and not app.music_folders()
    app.scan(str(music))
    _until(lambda: len(asked) == 2, app=app)
    assert "Nothing new" in asked[1] and "Watch" not in asked[1]
    app.lib.set_setting("folders_not_watched", None)
    app.scan(str(music))
    _until(lambda: app.music_folders() == [str(music)], app=app)
    asked.clear()

    app.busy = True  # another task is writing: the new songs wait for it
    _mp3(music / "new album" / "3.mp3", artist="Band", title="Song 3")
    _until(lambda: app._folder_news, app=app)
    assert titles() == ["Song 1", "Song 2"]
    app.busy = False
    _until(lambda: "Song 3" in titles(), app=app)
    _until(lambda: "1 new song" in app.status.get(), app=app)
    os.remove(music / "1.mp3")
    _until(lambda: app.lib.conn.execute("SELECT local_path FROM tracks WHERE title='Song 1'").fetchone()[0] is None, app=app)

    app.music_folders_window()
    tree = app._folders_window["tree"]
    _until(lambda: tree.item(str(music), "values")[1:3] == ("2", "watching"), app=app)
    assert "1 new song" in tree.item(str(music), "values")[3]
    app.watch_folder(music / "new album")  # inside it: watched already
    assert app.music_folders() == [str(music)]
    app.watch_folder(tmp_path)  # takes the place of the one inside it
    assert app.music_folders() == [str(tmp_path)] == list(app._watches)
    answers.append(True)
    app._folders_window["remove"]()
    assert not app.music_folders() and not app._watches and not tree.get_children()
    app._folders_window["win"].destroy()
    assert app._folders_window is None and not app.errors.count


def test_a_folder_watch_tells_what_changed(tmp_path, monkeypatch):
    import queue

    from musiclib import watch

    monkeypatch.setattr(watch, "SETTLE", 0.3)
    monkeypatch.setattr(watch, "POLL", 0.2)
    monkeypatch.setattr(watch, "BREATH", 0.05)
    music = tmp_path / "music"
    one = _mp3(music / "in" / "1.mp3")
    for tells in (watch.open_notice, lambda folder: None):  # Windows' notices (where there are any), then looking
        monkeypatch.setattr(watch, "open_notice", tells)
        told, wrong = queue.Queue(), []
        w = watch.FolderWatch(music, lambda folder, found: told.put(set(found)), wrong.append).start()
        try:
            assert told.get(timeout=5) == {one}
            (music / "notes.txt").write_text("no music")
            two = _mp3(music / "new" / "2.mp3")
            assert told.get(timeout=5) == {one, two}  # once, when it is whole
            os.remove(two)
            assert told.get(timeout=5) == {one}
            w.look_now()
            assert told.get(timeout=5) == {one} and told.empty() and not wrong
        finally:
            w.stop()
        w._thread.join(3)
        assert not w._thread.is_alive()

    w = watch.FolderWatch(music, lambda folder, found: told.put(set(found)), wrong.append).start()
    try:  # a disk that is unplugged and comes back with more on it
        assert told.get(timeout=5) == {one} and w.connected
        os.rename(music, tmp_path / "away")
        _until(lambda: w.connected is False)
        two = _mp3(tmp_path / "away" / "new" / "2.mp3")
        assert told.empty()  # nothing is said of files that cannot be seen
        os.rename(tmp_path / "away", music)
        assert told.get(timeout=5) == {one, str(music / "new" / "2.mp3")}
    finally:
        w.stop()


def test_an_error_does_not_stop_the_app_and_goes_to_the_log(tmp_path, make_app, monkeypatch):
    db = tmp_path / "l.db"
    Library(db).close()
    monkeypatch.setattr("musiclib.ui.library_tools.LibraryTools._check_files_soon", lambda *a, **k: None)
    app = make_app(db)
    app.errors_expected = True
    assert not app.errors.path.exists()

    def broken(gone):
        raise RuntimeError("the check broke")

    monkeypatch.setattr(app, "_files_gone", broken)
    app.q.put(("gone", {}))
    app.q.put(("log", "still listening"))
    assert _wait_until(app, lambda: app.status.get() == "still listening")  # the next message, after the error
    log = app.errors.path.read_text(encoding="utf-8")
    assert "RuntimeError: the check broke" in log and "in broken" in log
    app.q.put(("gone", {}))
    assert _wait_until(app, lambda: "the check broke" in app.status.get())
    assert app.errors.path.read_text(encoding="utf-8") == log and app.errors.count == 2  # the same one, not said twice

    app.after(1, lambda: 1 / 0)
    assert _wait_until(app, lambda: "ZeroDivisionError" in app.status.get())
    monkeypatch.setattr(threading, "excepthook", app._thread_failed)
    threading.Thread(target=lambda: {}["missing"]).start()
    assert _wait_until(app, lambda: "KeyError" in app.status.get())
    monkeypatch.setattr(app.player, "tick", broken)
    assert _wait_until(app, lambda: "TypeError" in app.status.get())  # broken() wants an argument
    assert "ZeroDivisionError" in app.errors.path.read_text(encoding="utf-8")


def test_the_error_log_stays_small_and_never_fails(tmp_path):
    from musiclib import errors

    log = errors.ErrorLog(tmp_path / "musiclib.log")
    for n in range(8):
        log.write("test", ValueError(f"{n} " + "x" * 60_000))
    text = log.path.read_text(encoding="utf-8")
    assert len(text) < errors.MAX_BYTES + 70_000 and "7 xxx" in text and "0 xxx" not in text
    assert errors.ErrorLog(tmp_path / "no" / "folder.log").write("test", ValueError("a\nb")) == "ValueError: a b"


def test_what_the_app_says_when_it_cannot_start(tmp_path, monkeypatch):
    from musiclib import backup, gui, tray

    db = tmp_path / "library.db"
    Library(db).close()
    made = backup.make(db, backup.default_folder(db))
    for f in tmp_path.glob("library.db*"):
        f.unlink()
    db.write_bytes(b"this is no database, " * 500)
    told = []
    monkeypatch.setattr(tray, "first_instance", lambda path: True)
    monkeypatch.setattr(tray, "supported", lambda: True)
    monkeypatch.setattr(tray, "message_box", lambda text, title="musiclib": told.append(text))

    class FakeApp:
        def __init__(self, path):
            Library(path)

    monkeypatch.setattr(gui, "App", FakeApp)
    gui.main(["--db", str(db)])
    assert "not a database" in told[0] and str(made) in told[0]
    assert "not a database" in (tmp_path / "musiclib.log").read_text(encoding="utf-8")


def test_a_backup_a_day_and_the_last_seven_kept(tmp_path, monkeypatch):
    from musiclib import backup

    db, folder = tmp_path / "my [lib].db", tmp_path / "copies"
    lib_ = Library(db)
    lib_.create_playlist("P", [lib_.upsert_track("A", "S")])  # the library is open, as it is in the app
    day = [0]
    strftime = time.strftime
    monkeypatch.setattr(backup.time, "strftime", lambda f, *a: strftime(f, *a) if a or f != "%Y-%m-%d" else f"2026-01-{day[0]:02}")
    for day[0] in range(1, 11):
        made = backup.make(db, folder)
        assert made.name == f"my [lib]-2026-01-{day[0]:02}.db" and backup.make(db, folder) is None  # once a day
    assert [backup.name_of(p) for p in backup.existing(db, folder)] == [f"2026-01-{n:02}" for n in range(10, 3, -1)]
    assert sorted(p.name for p in folder.iterdir()) == sorted(p.name for p in backup.existing(db, folder))  # no leftovers
    assert backup.describe(made) == (1, 1, 0)
    lib_.upsert_track("B", "T")
    lib_.conn.commit()
    assert backup.describe(backup.make(db, folder, again=True)) == (2, 1, 0)
    lib_.close()

    day[0] = 11
    (tmp_path / "bad.db").write_bytes(b"no library " * 500)
    with pytest.raises(sqlite3.DatabaseError):
        backup.make(tmp_path / "bad.db", folder)
    assert len(backup.existing(db, folder)) == 7 and not backup.existing(tmp_path / "bad.db", folder)
    assert backup.describe(tmp_path / "bad.db") is None


def test_a_damaged_library_can_be_restored(tmp_path):
    from musiclib import backup

    db, folder = tmp_path / "l.db", tmp_path / "copies"
    lib_ = Library(db)
    for n in range(2000):
        lib_.upsert_track(f"Artist {n}", f"Song {n}")
    lib_.conn.commit()
    lib_.close()
    good = backup.make(db, folder)
    with open(db, "r+b") as f:  # the last pages: songs, not the settings (without those it does not open at all)
        size = os.path.getsize(db)
        f.seek(size - size // 3)
        f.write(b"\xff" * (size // 3))
    with pytest.raises(sqlite3.DatabaseError):
        backup.make(db, folder, again=True)
    assert backup.describe(good) == (2000, 0, 0)  # the damaged one did not replace it
    lib_ = Library(db)
    backup.restore(lib_, good, folder)
    lib_.close()
    lib_ = Library(db)
    assert lib_.conn.execute("PRAGMA quick_check").fetchone()[0] == "ok" and len(lib_.tracks()) == 2000
    lib_.close()


def test_restoring_a_backup_in_the_app_and_undoing_it(tmp_path, make_app, monkeypatch):
    from tkinter import messagebox

    from musiclib import backup

    db = tmp_path / "l.db"
    lib_ = Library(db)
    a = lib_.upsert_track("A", "Old song", local_path=_mp3(tmp_path / "a.mp3"), duration=30)
    lib_.create_playlist("Precious", [a])
    lib_.close()
    app = make_app(db)
    app._daily_backup()
    folder = backup.folder_for(app.lib)
    assert _wait_until(app, lambda: len(backup.existing(db, folder)) == 1)
    copy = backup.existing(db, folder)[0]
    c = sqlite3.connect(copy)  # as an older musiclib left it
    c.execute("ALTER TABLE tracks DROP COLUMN favourite")
    c.commit()
    c.close()

    app.lib.delete_playlist("Precious")
    app.lib.upsert_track("B", "New song")
    app.lib.conn.commit()
    app.refresh_playlists()
    app.refresh()
    assert [r["title"] for r in app._shown] == ["Old song", "New song"] and "Precious" not in app.pl_info
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **kw: True)
    win = app.backups_window()
    tv, paths = win.backups["tree"], win.backups["paths"]
    tv.selection_set(next(i for i, p in paths.items() if p == copy))
    win.backups["restore"]()
    assert [r["title"] for r in app._shown] == ["Old song"] and "Precious" in app.pl_info
    app.lib.set_favourite([a])  # the restored library was brought up to date
    before = backup.before_restores(db, folder)
    assert len(before) == 1 and len(tv.get_children()) == 2 and "just before the restore" in tv.item(tv.get_children()[1], "values")[0]

    tv.selection_set(tv.get_children()[1])  # and back again
    win.backups["restore"]()  # in the same second: the copy made first must not replace the one to restore
    assert len(app._shown) == 2 and "Precious" not in app.pl_info and len(backup.before_restores(db, folder)) == 2

    told = []
    monkeypatch.setattr(messagebox, "showerror", lambda *a, **kw: told.append(a[1]))
    (folder / "l-2020-01-01.db").write_bytes(b"damaged " * 900)
    assert not app._restore_backup(folder / "l-2020-01-01.db") and "damaged" in told[0] and len(app._shown) == 2
    app.errors_expected = True


def test_smart_terms_for_album_year_genre_and_favourites():
    l = _lib()
    ids = {t: l.upsert_track("Caetano", t) for t in ("a", "b", "c", "d")}
    for t, album, year, genre in (("a", "Transa", "1972", "MPB"), ("b", "Qualquer Coisa", "1975", "Rock/Pop"),
                                  ("c", "Livro", "1997", None)):
        set_cols(l, t, album=album, year=year, genre=genre)
    l.set_favourite([ids["a"], ids["d"]])
    run = lambda q: sorted(r["title"] for r in smart.run(l, q))  # noqa: E731
    assert run("album:TRANSA") == ["a"] and run('album:"qualquer coisa"') == ["b"] and run("genre:rock") == ["b"]
    assert run("year:1972") == ["a"] and run("year:1970..1979") == ["a", "b"] and run("year:>=1975") == ["b", "c"]
    assert run("-year:<1990") == ["c", "d"]  # no year is not before 1990
    assert run("favourite") == run("favorites") == ["a", "d"] and run("-favourite genre:rock") == ["b"]
    assert run("has:genre") == ["a", "b"] and run("-has:album") == ["d"]
    with pytest.raises(ValueError):
        smart.run(l, "year:old")
    keep = l.upsert_track("Caetano", "e")
    l.merge_tracks(keep, ids["a"])  # a merge loses neither
    assert _row(l, keep)["favourite"] == 1 and _row(l, keep)["genre"] == "MPB"


def test_favourites_in_the_app(tmp_path, make_app):
    from types import SimpleNamespace

    db = tmp_path / "l.db"
    lib_ = Library(db)
    a, b = (lib_.upsert_track("A", t, local_path=_mp3(tmp_path / f"{t}.mp3"), duration=30) for t in ("One", "Two"))
    lib_.conn.commit()
    lib_.close()
    app = make_app(db)
    title = lambda t: app.tree.set(str(t), "title")  # noqa: E731
    assert app.heart_btn.instate(["disabled"])
    app.tree.selection_set(str(a))
    app._favourite_key(SimpleNamespace(widget=app.tree))
    assert title(a) == "♥ One" and title(b) == "Two" and "the Favourites page has them all" in app.status.get()
    app.playlist.set("★ Favourites")
    app.refresh()
    assert [r["id"] for r in app._shown] == [a]
    app.toggle_favourite(app._shown)  # unmarked, it leaves the list on screen too
    assert not app._shown and app.lib.favourites() == set()

    app.playlist.set("(all)")
    app.refresh()
    app.tree.selection_set(())
    app._start_queue(list(app._shown), 1)
    app._favourite_key(SimpleNamespace(widget=app.tree))  # nothing selected: the song playing
    assert app.lib.favourites() == {b} and app.heart_btn.cget("text") == "♥"
    app.player.previous()
    assert app.heart_btn.cget("text") == "♡"
    app.lib.delete_smart("Favourites")
    app.toggle_favourite(app._shown)
    assert app.lib.favourites() == {a, b} and app.lib.smart_query("Favourites") is None  # deleted: not made again


def test_ctrl_f_goes_to_the_search_of_the_page_on_screen(tmp_path, make_app):
    from types import SimpleNamespace

    db = tmp_path / "l.db"
    Library(db).close()
    app = make_app(db)
    app.search.set("old")
    for view, box in (("songs", app.search_entry), *((v, p.filter_entry) for v, p in app.pages.items())):
        app.set_view(view)
        app.update()
        assert box.winfo_ismapped()
        focused = []
        box.focus_set = lambda: focused.append(view)  # noqa: B023  (the test window never gets the keyboard itself)
        assert app._find_key(SimpleNamespace(widget=app.tree)) == "break" and focused == [view]
    assert app.search_entry.index("insert") == 3 and app.search_entry.selection_present()
    other = app._toplevel("Other", "200x100")
    assert app._find_key(SimpleNamespace(widget=other)) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_the_media_player_key_opens_musiclib_and_is_given_back(tmp_path, make_app, monkeypatch):
    import winreg

    from musiclib import player_key, tray
    from musiclib.ui import desktop

    user, key = winreg.HKEY_CURRENT_USER, rf"Software\musiclib-test-{os.getpid()}"  # not the real one
    monkeypatch.setattr(player_key, "KEY", key)
    db, other = str(tmp_path / "l.db"), str(tmp_path / "other.db")
    read = lambda: player_key._read(player_key.VALUE)  # noqa: E731

    def put(text):
        with winreg.CreateKey(user, key) as k:
            winreg.SetValueEx(k, player_key.VALUE, 0, winreg.REG_SZ, text)

    try:
        app = make_app(db)
        assert not app.player_key_on.get()
        app.player_key_on.set(True)
        app._toggle_player_key()
        assert read() == tray.relaunch_command(db) and player_key.is_on(db) and not player_key.is_on(other)
        player_key.turn_off(other)  # not this library's to give back
        assert player_key.is_on(db)
        put(read().replace(str(tray.LAUNCHER.parent), r"C:\old place"))  # the folder of musiclib was moved
        assert player_key.is_on(db) and read() == tray.relaunch_command(db)
        app.player_key_on.set(False)
        app._toggle_player_key()
        with pytest.raises(FileNotFoundError):  # nothing was there before, and nothing is left
            winreg.OpenKey(user, key)

        put(r"C:\foobar\foobar2000.exe")  # another program had the key
        player_key.turn_on(other)
        player_key.turn_on(db)  # from one library to the other: what is given back is still the program's
        assert player_key.is_on(db)
        player_key.turn_off(db)
        assert read() == r"C:\foobar\foobar2000.exe" and not player_key._read(player_key.BEFORE)

        # it says whose key it takes, and only takes it with a yes
        asked, answer = [], [False, True]
        monkeypatch.setattr(desktop.messagebox, "askyesno", lambda title, text, **kw: asked.append(text) or answer.pop(0))
        app.player_key_on.set(True)
        app._toggle_player_key()
        assert "opens foobar2000 now" in asked[0] and r"C:\foobar\foobar2000.exe" in asked[0]
        assert not app.player_key_on.get() and "still opens foobar2000" in app.status.get()
        assert read() == r"C:\foobar\foobar2000.exe" and not player_key._read(player_key.BEFORE)
        app.player_key_on.set(True)
        app._toggle_player_key()
        assert player_key.is_on(db) and player_key._read(player_key.BEFORE) == r"C:\foobar\foobar2000.exe"
        assert player_key.other_program() is None and len(asked) == 2
        app.player_key_on.set(False)
        app._toggle_player_key()  # giving it back needs no question
        assert read() == r"C:\foobar\foobar2000.exe" and len(asked) == 2
        for command, name in ((r'"C:\Program Files\My Player\play.exe" /open', "play"), ("wmplayer.exe", "wmplayer"),
                              (r"C:\Program Files\My Player\play.exe /open", "play"), ("start spotify:", "start")):
            put(command)
            assert player_key.other_program() == (name, command)
        put("")
        assert player_key.other_program() is None

        def refuse(*a):
            raise PermissionError("no")

        monkeypatch.setattr(player_key, "turn_on", refuse)
        app.player_key_on.set(True)
        app._toggle_player_key()
        assert not app.player_key_on.get() and "did not let" in app.status.get()
    finally:
        with contextlib.suppress(FileNotFoundError):
            winreg.DeleteKey(user, key)


def test_media_keys_are_held_only_while_musiclib_plays(tmp_path, make_app, monkeypatch):
    from musiclib import hotkeys

    log = []

    class Keys:
        def __init__(self, on_action):
            self.running, self.failed = False, []

        def start(self, arrows=True, media=False):
            self.running = True
            log.append(("start", arrows, media))

        def stop(self):
            if self.running:
                log.append("stop")
            self.running = False

    monkeypatch.setattr(hotkeys, "GlobalHotkeys", Keys)
    db = tmp_path / "l.db"
    lib_ = Library(db)
    lib_.upsert_track("A", "One", local_path=_mp3(tmp_path / "1.mp3"), duration=30)
    lib_.conn.commit()
    lib_.close()
    app = make_app(db)
    app._start_queue(list(app._shown), 0)
    assert log == []  # switched off in these tests, until now
    app.media_keys_on.set(True)
    app._toggle_media_keys()
    assert log == [("start", False, True)]
    app._hotkey("stop")  # pauses, so that play goes on from there
    assert app.player.paused and app.player.current is not None and len(log) == 1
    app.player.stop()
    assert log[1:] == ["stop"]
    app.toggle_play()
    assert len(log) == 3
    app.media_keys_on.set(False)
    app._toggle_media_keys()
    assert log[3:] == ["stop"] and app.lib.get_setting("media_keys") == "0"


def test_check_finds_second_copies_low_quality_and_damaged_files(tmp_path, monkeypatch):
    from musiclib import checkup

    l, music = _lib(), tmp_path / "music"
    add = lambda t, f: l.upsert_track("A", t, local_path=f)  # noqa: E731
    good = add("Good", _mp3(music / "good.mp3", 320, artist="A", title="Good"))
    worse = _mp3(music / "good (2).mp3", 128, artist="A", title="Good")
    low = add("Better elsewhere", _mp3(music / "low.mp3", 64, artist="A", title="Better elsewhere"))
    better = _mp3(music / "low 192.mp3", 192, artist="A", title="Better elsewhere")
    _mp3(music / "live.mp3", 192, seconds=90, artist="A", title="Good")  # another recording: no copy
    _mp3(music / "stray.mp3", 192, artist="Z", title="Unknown")
    (music / "empty.mp3").write_bytes(b"")
    empty = add("Empty", str(music / "empty.mp3"))
    l.conn.commit()

    found = checkup.check(l)
    assert found["checked"] == 7 and found["loose"] == 1
    copies = {e["info"]["path"]: e["keep"]["path"] for e in found["copies"]}
    assert copies == {worse: _row(l, good)["local_path"], _row(l, low)["local_path"]: better}
    assert [(e["row"]["id"], checkup.quality(e["info"])) for e in found["low"]] == [(low, "mp3 64 kbps")]
    assert [(e["row"]["id"], e["info"]["why"]) for e in found["damaged"]] == [(empty, "empty file")]

    xing = _mp3(tmp_path / "cut.mp3", 128)  # a download cut short: its header was never filled in, and says 0 frames
    with open(xing, "r+b") as f:
        f.seek(36)
        f.write(b"Xing" + struct.pack(">II", 1, 0))
    assert checkup.inspect(xing)["why"].startswith("looks unfinished")

    binned = []
    monkeypatch.setattr(files, "trash", lambda paths: [os.remove(p) for p in paths if not binned.append(p)] and [])
    gone = found["copies"][0]["keep"]["path"]
    os.rename(gone, gone + "x")  # the one that should stay went away meanwhile: its copy stays
    checkup.drop_copies(l, found["copies"])
    assert len(binned) == 1 and os.path.exists(found["copies"][0]["info"]["path"])
    os.rename(gone + "x", gone)
    checkup.drop_copies(l, checkup.check(l)["copies"])
    assert sorted(binned) == sorted(copies) and _row(l, low)["local_path"] == better and os.path.exists(better)
    assert not checkup.check(l)["copies"] and not checkup.check(l)["low"]


def test_downloading_again_never_loses_a_file(tmp_path, monkeypatch):
    from mutagen.easyid3 import EasyID3

    l, music = _lib(), tmp_path / "music"
    ids = {}
    for t, kbps in (("better", 64), ("same name", 64), ("no better", 192), ("other version", 64), ("fails", 64), ("damaged", 64)):
        name = f"A - {t}.mp3" if t == "same name" else f"{t}.mp3"  # as a download of it is called
        path = _mp3(music / name, kbps, artist="A", title=t, album="The album", date="1999")
        if t == "damaged":
            (music / "damaged.mp3").write_bytes(b"")
        ids[t] = l.upsert_track("A", t, local_path=path, duration=25)
    l.conn.execute("UPDATE tracks SET tags_path=local_path")
    l.conn.commit()

    def fetch(row, dest, stem, *a):
        if row["title"] == "fails":
            raise RuntimeError("Video unavailable")
        _mp3(dest / f"{stem}.mp3", 192, 90 if row["title"] == "other version" else 30)

    monkeypatch.setattr(download, "_fetch", fetch)
    binned = []
    monkeypatch.setattr(files, "trash", lambda paths: [os.remove(p) for p in paths if not binned.append(p)] and [])
    done, failed, left = download.replace_files(l, l.conn.execute("SELECT * FROM tracks").fetchall(), progress=lambda m: None,
                                              auto_cookies=False)
    assert sorted(done) == [ids["better"], ids["same name"], ids["damaged"]] and left == []
    assert sorted(os.path.basename(p) for p in binned) == ["A - same name.mp3", "better.mp3", "damaged.mp3"]
    same = _row(l, ids["same name"])["local_path"]
    assert same == str(music / "A - same name.mp3") and os.path.getsize(same) > 600_000  # the new one, with no "(2)"
    assert {t for t, _ in files.unread_details(l)} == set(done)  # their length and tags are read again
    assert _row(l, ids["same name"])["duration"] is None and _row(l, ids["fails"])["duration"] == 25
    why = {f["title"]: f["error"] for f in failed}
    assert set(why) == {"no better", "other version", "fails"} and "length" in why["other version"]
    for t in ("no better", "other version", "fails"):
        assert _row(l, ids[t])["local_path"] == str(music / f"{t}.mp3") and (music / f"{t}.mp3").exists()
    new = _row(l, ids["better"])["local_path"]
    assert new == str(music / "A - better.mp3") and EasyID3(new)["album"] == ["The album"]
    assert os.path.exists(_row(l, ids["damaged"])["local_path"])
    assert sorted(p.name for p in music.iterdir()) == ["A - better.mp3", "A - damaged.mp3", "A - same name.mp3",
                                                       "fails.mp3", "no better.mp3", "other version.mp3"]


def test_the_check_files_window(tmp_path, make_app, monkeypatch):
    from tkinter import messagebox

    db, music = tmp_path / "l.db", tmp_path / "music"
    lib_ = Library(db)
    song = lib_.upsert_track("A", "Good", local_path=_mp3(music / "good.mp3", 320, artist="A", title="Good"), duration=30)
    lib_.upsert_track("A", "Low", local_path=_mp3(music / "low.mp3", 96, artist="A", title="Low"), duration=30)
    empty = lib_.upsert_track("A", "Empty", local_path=str(music / "empty.mp3"), duration=30)
    (music / "empty.mp3").write_bytes(b"")
    copy = _mp3(music / "good 2.mp3", 128, artist="A", title="Good")
    lib_.conn.commit()
    lib_.close()
    app = make_app(db)
    asked, told = [], []
    monkeypatch.setattr(messagebox, "askyesno", lambda title, text, **kw: asked.append(text) or True)
    monkeypatch.setattr(messagebox, "showinfo", lambda title, text, **kw: told.append(text))
    monkeypatch.setattr(files, "trash", lambda paths: [os.remove(p) for p in paths] and [])
    app.check_files()
    assert _wait_until(app, lambda: getattr(app, "_check_window", None))
    w = app._check_window
    app.update()
    assert [w._tabs[k].cget("text") for k in ("copies", "low", "damaged")] == ["Second copies (1)", "Low quality (1)", "Damaged (1)"]
    assert w.bin_btn.winfo_ismapped() and not w.again_btn.winfo_ismapped() and w.bin_btn.instate(["disabled"])
    w.tree.selection_set(w.tree.get_children())
    app.update()
    w.to_bin()
    assert _wait_until(app, lambda: not w.found["copies"])
    assert not os.path.exists(copy) and _row(app.lib, song)["local_path"] == str(music / "good.mp3") and "1 file(s)" in asked[0]

    w.kind.set("damaged")
    w.fill()
    w.tree.selection_set(w.tree.get_children())
    w.to_bin()
    assert _wait_until(app, lambda: not w.found["damaged"]) and _row(app.lib, empty)["local_path"] is None

    monkeypatch.setattr(download, "_fetch", lambda row, dest, stem, *a: _mp3(dest / f"{stem}.mp3", 192))
    monkeypatch.setattr(download.CookieStrategy, "snapshot", lambda self: [(None, None)])
    w.kind.set("low")
    w.fill()
    app.update()
    assert w.again_btn.winfo_ismapped() and not w.bin_btn.winfo_ismapped()
    w.tree.selection_set(w.tree.get_children())
    w.again()
    assert _wait_until(app, lambda: told) and told == ["1 song(s) have a new file."] and not w.found["low"]
    assert (music / "A - Low.mp3").exists() and not (music / "low.mp3").exists()


def test_how_old_yt_dlp_is_and_updating_it(monkeypatch):
    import datetime
    import subprocess
    from types import SimpleNamespace

    from musiclib import updates

    today = datetime.date(2026, 12, 15)
    assert updates.age_days("2026.8.19", today) == 118 and updates.age_days("2026.12.12.232923", today) == 3
    assert updates.age_days(None) is None and updates.age_days("1.2") is None and updates.age_days("2026.13.1") is None
    ran, versions = [], {"yt-dlp": "2026.8.19"}
    monkeypatch.setattr(updates, "version", lambda package="yt-dlp": versions.get(package))

    def pip(cmd, **kw):
        ran.append(cmd)
        versions["yt-dlp"] = "2026.12.12"
        return SimpleNamespace(returncode=len(ran) - 1, stdout="", stderr="no internet")

    monkeypatch.setattr(subprocess, "run", pip)
    monkeypatch.setattr(sys, "executable", os.path.join("py", "pythonw.exe"))
    assert updates.update() == ("2026.8.19", "2026.12.12")
    assert ran[0][0] == os.path.join("py", "python.exe") and ran[0][1:4] == ["-m", "pip", "install"] and ran[0][-1] == "yt-dlp"
    with pytest.raises(RuntimeError, match="no internet"):
        updates.update()


def test_a_download_offers_to_update_an_old_yt_dlp_first(tmp_path, make_app, monkeypatch):
    from tkinter import messagebox

    from musiclib import updates

    db = tmp_path / "l.db"
    Library(db).close()
    app = make_app(db)
    done, asked, told = [], [], []
    monkeypatch.setattr(messagebox, "askyesno", lambda title, text, **kw: asked.append(text) or True)
    monkeypatch.setattr(messagebox, "showinfo", lambda title, text, **kw: told.append(text))
    monkeypatch.setattr(updates, "update", lambda: done.append("update"))
    monkeypatch.setattr(updates, "loaded", lambda: False)
    monkeypatch.setattr(updates, "age_days", lambda *a: 118)

    def fake(lib, job):
        done.append("download")
        return 1, [{"artist": "A", "title": "T", "error": "HTTP Error 403: Forbidden"}]

    def go():
        app._failed_window = None
        app._run_download("Downloading", [], lambda rows: fake)
        assert _wait_until(app, lambda: app._failed_window)
        told.append(" ".join(_texts(app._failed_window["win"])))
        app._failed_window["win"].destroy()

    go()
    assert done == ["download"] and not asked  # asked not long ago
    app.lib.set_setting("ytdlp_asked", "0")
    go()
    assert done == ["download", "update", "download"] and "118 days old" in asked[0]
    assert "1 song downloaded, 1 not" in told[1] and "Update yt-dlp" in told[1] and "sign-in" not in told[1]
    go()
    assert len(asked) == 1  # not at every download


def test_every_import_inside_the_package_leads_somewhere():
    """Imports inside functions only fail when that function runs: "Find duplicates (by audio)" was broken that way."""
    import ast
    import importlib
    from pathlib import Path

    import musiclib

    root = Path(musiclib.__file__).parent
    for p in root.rglob("*.py"):
        package = ["musiclib", *p.relative_to(root).parts[:-1]]
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level:
                name = ".".join(package[:len(package) - node.level + 1] + ([node.module] if node.module else []))
                module = importlib.import_module(name)
                for a in node.names:
                    assert hasattr(module, a.name) or importlib.import_module(f"{name}.{a.name}"), (p.name, a.name)


def test_mute_keeps_the_volume_and_the_taskbar_buttons_follow_the_player(tmp_path, make_app):
    import pygame

    from musiclib.ui.playing import MUTED, SOUND

    db = tmp_path / "l.db"
    lib_ = Library(db)
    for n in (1, 2):
        _long_mp3(tmp_path / f"{n}.mp3", 30)
        lib_.upsert_track("A", f"Song {n}", local_path=str(tmp_path / f"{n}.mp3"), duration=30)
    lib_.conn.commit()
    lib_.close()
    app = make_app(db)

    def shown():
        return [name for name, tip in app.taskbar._faces]

    def click(action):  # as the taskbar's message arrives
        app.q.put(("tray", action))
        _wait(app, .25)

    assert shown() == ["previous", "play", "next", "dice", "sound"]
    app._start_queue(list(app._shown), 0)
    app.player.set_volume(.5)
    assert shown()[1] == "pause"
    click("play_pause")
    assert app.player.paused and shown()[1] == "play"
    click("play_pause")
    click("next")
    assert app.player.current["title"] == "Song 2" and shown()[1] == "pause"
    click("mute")
    assert app.player.muted and shown()[4] == "muted" and str(app.mute_btn.cget("text")) == MUTED
    assert pygame.mixer.music.get_volume() == 0 and app.player.volume == .5
    click("previous")
    assert app.player.current["title"] == "Song 1" and pygame.mixer.music.get_volume() == 0  # the next songs too
    app.mute_btn.invoke()
    assert not app.player.muted and shown()[4] == "sound" and str(app.mute_btn.cget("text")) == SOUND
    assert pygame.mixer.music.get_volume() == pytest.approx(.5, abs=.01)
    app.toggle_mute()
    app._volume_moved(.7)  # dragging the slider brings the sound back
    assert not app.player.muted and app.player.volume == .7 and shown()[4] == "sound"
    picked = []
    app.random_pick = lambda: picked.append(1)
    click("random")
    assert picked == [1]
    app.player.stop()
    assert shown()[1] == "play"


def test_the_taskbar_icons_are_all_different_and_drawn_at_any_size():
    from musiclib import taskbar

    for size in (16, 20, 32):
        icons = {name: taskbar.draw(name, size) for name in taskbar.SHAPES}
        assert len(set(icons.values())) == 7 and {len(i) for i in icons.values()} == {size * size * 4}
        for name, pixels in icons.items():
            assert max(pixels[3::4]) == 255 and pixels[3] == 0, name  # solid somewhere, clear in the corner
    assert taskbar.draw("play", 16)[:3] == b"\xff" * 3 and taskbar.draw("play", 16, light=True)[:3] == b"\x20" * 3
    for playing in (False, True):
        for muted in (False, True):
            faces = taskbar.faces(playing, muted)
            assert len(faces) == len(taskbar.ACTIONS) and all(name in taskbar.SHAPES for name, tip in faces)


@pytest.mark.skipif(os.name != "nt", reason="the taskbar buttons are Windows only")
def test_clicks_on_the_taskbar_buttons_reach_the_app(tk_root, monkeypatch):
    import ctypes
    from ctypes import wintypes

    from musiclib import taskbar

    jobs, clicks = [], []
    monkeypatch.setattr(taskbar.Buttons, "_run", lambda self: jobs.extend(iter(self._jobs.get, None)))
    user32 = ctypes.WinDLL("user32")
    user32.PostMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    buttons = taskbar.Buttons(tk_root, clicks.append)
    assert buttons.start() and buttons.start()  # a second start changes nothing
    hwnd = int(tk_root.wm_frame(), 16)

    def post(msg, wparam=0):
        user32.PostMessageW(hwnd, msg, wparam, 0)
        _wait(tk_root, .1)

    for i in range(len(taskbar.ACTIONS)):
        post(taskbar.WM_COMMAND, taskbar.THBN_CLICKED << 16 | taskbar.FIRST_ID + i)
    assert clicks == list(taskbar.ACTIONS)
    post(taskbar.WM_COMMAND, taskbar.THBN_CLICKED << 16 | 7)  # not one of ours
    post(taskbar.WM_COMMAND, taskbar.FIRST_ID)                # a menu's
    assert len(clicks) == len(taskbar.ACTIONS)
    post(buttons._created)  # the window is back from the tray: its new taskbar button has none of ours
    assert (taskbar.ADD_BUTTONS, hwnd) in jobs
    del jobs[:]
    buttons.show(True, False)
    buttons.show(True, False)  # nothing new to show
    _wait(tk_root, .1)
    assert jobs == [(taskbar.UPDATE_BUTTONS, hwnd)]
    buttons.stop()
    post(taskbar.WM_COMMAND, taskbar.THBN_CLICKED << 16 | taskbar.FIRST_ID)
    assert len(clicks) == len(taskbar.ACTIONS) and not buttons._windows
    assert tk_root.winfo_exists()


def test_find_in_the_filter_lists_ranks_names_before_owners():
    from musiclib.ui.pick_box import find

    items = [("(all)", "All playlists", "", ""), ("s", "★ Rock 90s", "smart playlist", ""), ("a", "Classic Rock", "Ana", 3),
             ("b", "Forró", "Rockefeller", 2), ("c", "Rock", "Bia", 9), ("d", "Samba", "Ana", 4)]
    assert find(items, "  ") == items
    assert [i[0] for i in find(items, "ROCK")] == ["s", "c", "a", "b"]  # starts with it, has it, its owner has it
    assert [i[0] for i in find(items, "forro")] == ["b"]
    assert [i[0] for i in find(items, "ana rock")] == ["a"] and find(items, "zzz") == []


def _filters_library(db):
    lib_ = Library(db)
    for name, owner, songs in (("Rock", "Ana", ("One", "Two")), ("Road trip", "Bia", ("Two", "Three")),
                               ("Samba", "Bia", ("Four",))):
        lib_.add_playlist(name, [{"artist": "A", "title": t, "url": f"https://open.spotify.com/track/{t}"} for t in songs],
                          url=f"https://open.spotify.com/playlist/{name}", source="spotify", owner=owner)
    lib_.conn.commit()
    ids = {r["title"]: r["id"] for r in lib_.tracks()}
    lib_.set_favourite([ids["Two"], ids["Four"]], True)
    lib_.save_smart("Hearts", "favourite")
    lib_.close()


def test_the_playlist_and_owner_filters_open_a_list_to_type_in(tmp_path, make_app, monkeypatch):
    from types import SimpleNamespace

    from musiclib.ui import pick_box

    monkeypatch.setattr(pick_box.PickList, "_focus_check", lambda self: None)  # test windows do not get the keyboard
    db = tmp_path / "l.db"
    _filters_library(db)
    app = make_app(db)

    def listed():
        return [app.pl_box.open_list.tree.item(i, "values") for i in app.pl_box.open_list.tree.get_children()]

    app.pl_box.show()
    lst = app.pl_box.open_list
    assert [v[0] for v in listed()] == ["All playlists", "★ Hearts", "Road trip", "Rock", "Samba"]
    assert listed()[2] == ("Road trip", "Bia", "2") and lst.tree.selection() == ("(all)",)
    lst.text.set("bia")  # found by whose it is
    assert [v[0] for v in listed()] == ["Road trip", "Samba"] and lst.found.get() == "2 of 4"
    lst.move(1)
    lst.pick()
    assert app.pl_box.open_list is None and app.playlist.get() == "Samba" and [r["title"] for r in app._shown] == ["Four"]
    assert app.pl_box.cget("style") == "On.TCombobox" and app.pl_box._clear.winfo_manager() == "place"
    app.update()
    app.pl_box._clear.event_generate("<Button-1>")  # the x
    assert app.playlist.get() == "(all)" and len(app._shown) == 4 and not app.pl_box._clear.winfo_manager()

    app.pl_box._key(SimpleNamespace(char="r", state=0))  # typing on the closed box
    lst = app.pl_box.open_list
    assert lst.text.get() == "r" and [v[0] for v in listed()] == ["Road trip", "Rock", "★ Hearts"]
    lst.text.set("nothing like it")
    assert listed() == [] and lst.found.get() == "none found"
    lst.pick()  # nothing to pick: it stays open
    assert app.pl_box.open_list is lst
    order, destroy = [], lst.win.destroy
    lst._before = SimpleNamespace(winfo_exists=lambda: True, winfo_viewable=lambda: True,
                                  focus_set=lambda: order.append("keyboard back"))
    lst.win.destroy = lambda: (order.append("list gone"), destroy())
    lst.close()
    assert order == ["keyboard back", "list gone"]  # the other way round Tk drops every key typed afterwards
    app.set_view("albums")
    app.update()
    app._pick_key(SimpleNamespace(widget=app), app.pl_box)  # Ctrl+P on another page
    assert app.view.get() == "songs"
    lst, got = app.pl_box.open_list, []
    lst._before = app.pages["albums"].tree  # out of sight now: it cannot take the keyboard
    monkeypatch.setattr(app.pl_box, "focus_set", lambda: got.append("box"))
    lst.close()
    assert got == ["box"]
    assert app.playlist.get() == "(all)"

    app.owner_box.show("bi")
    assert app.owner_box.open_list.tree.item("Bia", "values")[:2] == ("Bia", "2 playlists")
    app.owner_box.open_list.pick()
    assert app.owner.get() == "Bia" and sorted(r["title"] for r in app._shown) == ["Four", "Three", "Two"]
    assert list(app.pl_box["values"]) == ["(all)", "★ Hearts", "Road trip", "Samba"]  # only that owner's
    app.owner_box.event_generate("<MouseWheel>", delta=-120)  # does not change the choice
    assert app.owner.get() == "Bia"


def test_the_favourites_page_has_filters_of_its_own(tmp_path, make_app):
    db = tmp_path / "l.db"
    _filters_library(db)
    app = make_app(db)

    def shown():
        return sorted(r["title"] for r in app._shown)

    app.playlist.set("Rock")
    app.search.set("one")
    app.refresh()
    assert shown() == ["One"]
    app.set_view("favourites")
    assert shown() == ["Four", "Two"] and app.playlist.get() == "(all)" and app.search.get() == ""  # all of them
    app.owner.set("Ana")
    app._owner_changed()
    assert shown() == ["Two"]
    app._save_session()
    assert app.lib.get_setting("playlist") == "Rock" and app.lib.get_setting("owner") == "(all)"  # the Songs page's
    assert not app._reorder_state()[0]
    app.set_view("songs")
    assert app.playlist.get() == "Rock" and app.search.get() == "one" and shown() == ["One"]
    app.set_view("favourites")
    assert app.owner.get() == "Ana" and shown() == ["Two"]
    app.set_view("albums")  # the song list behind another page is the Songs one
    assert app.playlist.get() == "Rock" and shown() == ["One"]
    app.set_view("favourites")
    app._open_playlist("Samba")  # from the side tab: a playlist opens on the Songs page, whole
    assert app.view.get() == "songs" and shown() == ["Four"] and app.owner.get() == "(all)"
    app._close()

    app = make_app(db)
    assert app.playlist.get() == "Samba"
    app.set_view("favourites")
    app._close()
    app = make_app(db)  # it opens on the page used last
    assert app.view.get() == "favourites" and shown() == ["Four", "Two"] and not app._no_favourites.winfo_manager()
    app.toggle_favourite(list(app._shown))
    assert shown() == [] and app._no_favourites.winfo_manager() == "place"  # says how to add some
    app.set_view("songs")
    assert app.playlist.get() == "Samba" and not app._no_favourites.winfo_manager()


# ---- editing what songs say about themselves ---------------------------------------------------------------------
def test_details_are_parsed_and_shown():
    from musiclib import details

    assert details.parse("year", " 1997 ") == "1997" and details.parse("genre", "  Trip   hop ") == "Trip hop"
    assert details.parse("track_no", "07") == 7 and details.parse("track_no", "2-5") == 1005
    assert details.parse("album", " ") is None and details.parse("artist", "") == ""
    for field, text in (("year", "97"), ("year", "3021"), ("track_no", "0"), ("track_no", "x"), ("title", " ")):
        with pytest.raises(ValueError):
            details.parse(field, text)
    assert [details.shown("track_no", n) for n in (None, 7, 1005)] == ["", "7", "2-5"] and details.shown("year", None) == ""


def test_editing_a_song_writes_its_file_and_undo_puts_everything_back(tmp_path):
    from mutagen.easyid3 import EasyID3

    from musiclib import details

    lib_ = _lib()
    path = _mp3(tmp_path / "a.mp3", artist="Ban", title="Song", date="1999-05-03", tracknumber="3/12", genre="Rock")
    t = lib_.upsert_track("Ban", "Song", local_path=path)
    before = dict(EasyID3(path))
    # its file was not read yet: what else it says is not lost
    done = details.edit(lib_, t, {"artist": "Band", "album": "First", "track_no": 1004})
    r, tag = _row(lib_, t), EasyID3(path)
    assert (r["artist"], r["album"], r["year"], r["genre"], r["track_no"]) == ("Band", "First", "1999", "Rock", 1004)
    assert (tag["artist"], tag["album"], tag["tracknumber"], tag["discnumber"]) == (["Band"], ["First"], ["4/12"], ["2"])
    assert tag["date"] == ["1999-05-03"] and not files.unread_details(lib_)
    assert lib_.track_id("Ban", "Song") == lib_.track_id("Band", "Song") == t  # a playlist's old spelling is still this song
    assert details.edit(lib_, t, {"artist": "Band", "genre": "Rock"}) is None  # nothing to change

    assert details.undo(lib_, done)
    r = _row(lib_, t)
    assert (r["artist"], r["album"], r["track_no"], r["key"]) == ("Ban", None, 3, "ban|song")
    assert dict(EasyID3(path)) == before and lib_.track_id("Band", "Song") is None

    details.edit(lib_, t, {"genre": None, "year": "2001"})  # taking one out, and a full date gives way to the new year
    tag = EasyID3(path)
    assert "genre" not in tag and tag["date"] == ["2001"] and _row(lib_, t)["genre"] is None
    lib_.close()


def test_an_edit_that_cannot_be_made_changes_nothing(tmp_path, monkeypatch):
    from mutagen.easyid3 import EasyID3

    from musiclib import details

    lib_ = _lib()
    path = _mp3(tmp_path / "a.mp3", artist="A", title="One")
    a = lib_.upsert_track("A", "One", local_path=path)
    lib_.upsert_track("B", "Two")
    with pytest.raises(ValueError, match="already has another song"):
        details.edit(lib_, a, {"artist": "B", "title": "Two"})
    assert EasyID3(path)["title"] == ["One"]

    def locked(*_a, **_kw):
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as m:
        m.setattr(lib_, "edit_track", locked)
        with pytest.raises(sqlite3.OperationalError):
            details.edit(lib_, a, {"title": "Three"})
    assert EasyID3(path)["title"] == ["One"] and _row(lib_, a)["title"] == "One"  # the file says what the library says

    os.remove(path)
    with pytest.raises(Exception):
        details.edit(lib_, a, {"genre": "Rock"})
    assert _row(lib_, a)["genre"] is None
    wav = tmp_path / "w.wav"  # no tags to write: only the library changes
    _wav(wav)
    w = lib_.upsert_track("W", "Wave", local_path=str(wav))
    done = details.edit(lib_, w, {"genre": "Noise"})
    assert done["file"] is None and _row(lib_, w)["genre"] == "Noise"
    missing = lib_.track_id("B", "Two")
    details.edit(lib_, missing, {"year": "1980"})
    assert _row(lib_, missing)["year"] == "1980"
    lib_.close()


def test_the_edit_details_window(tmp_path, make_app, monkeypatch):
    from tkinter import messagebox

    from mutagen.easyid3 import EasyID3

    db, said = tmp_path / "l.db", []
    lib_ = Library(db)
    paths = [_mp3(tmp_path / f"{n}.mp3", artist="Band", title=f"Song {n}", album="Old" if n < 3 else "Other") for n in (1, 2, 3)]
    with lib_.tx():
        for n, p in enumerate(paths, 1):
            lib_.upsert_track("Band", f"Song {n}", local_path=p)
    lib_.close()
    app = make_app(db)
    for kind in ("showinfo", "showwarning"):
        monkeypatch.setattr(messagebox, kind, lambda title, text, **kw: said.append(text))
    _wait(app, 1.5)  # the files' albums are read

    from musiclib.ui import edit_details

    opened = []
    real = edit_details.DetailsWindow
    monkeypatch.setattr(edit_details, "DetailsWindow", lambda *a: opened.append(real(*a)))

    # several songs: only what is ticked, which typing does
    app.tree.selection_set([str(r["id"]) for r in app._shown])
    app.edit_details()
    w = opened.pop()
    assert "title" not in w.vars and w.vars["artist"].get() == "Band" and w.vars["album"].get() == ""
    assert "several" in w.hints["album"].get() and not w.hints["artist"].get()
    w.vars["genre"].set("Samba")
    w._touched("genre")
    w.vars["year"].set("19")
    w.ticks["year"].set(True)
    w.save()
    assert "four digits" in said.pop() and "genre" not in EasyID3(paths[0])
    w.vars["year"].set("1970")
    w.save()
    _wait(app, 0.3)
    assert not w.win.winfo_exists()
    assert [(EasyID3(p)["genre"], EasyID3(p)["date"], EasyID3(p)["album"]) for p in paths] == [
        (["Samba"], ["1970"], ["Old"])] * 2 + [(["Samba"], ["1970"], ["Other"])]
    assert {r["genre"] for r in app._shown} == {"Samba"}

    # one song, the one that is playing: it goes on, and the player bar has the new title
    app.tree.selection_set([str(app._shown[0]["id"])])
    app.play_selected()
    app.edit_details()
    w = opened.pop()
    w.vars["title"].set("Song one")
    w.save_and_next()
    assert app.now_title.get() == "Song one" and app.player.state == "playing" and EasyID3(paths[0])["title"] == ["Song one"]
    assert w.win.winfo_exists() and w.vars["title"].get() == "Song 2"  # on to the next
    w.vars["title"].set("Song 3")
    w.save()
    assert "already has another song" in said.pop() and w.win.winfo_exists()  # what was typed stays
    w.close()
    assert EasyID3(paths[1])["title"] == ["Song 2"]

    app.undo_details()
    assert app.now_title.get() == "Song 1" and EasyID3(paths[0])["title"] == ["Song 1"] and not said
    app.undo_details()
    assert "No details were changed" in said.pop()

    app.edit_group_details("album", [r["key"] for r in _albums(app) if r["name"] == "Old"])
    assert len(opened.pop().rows) == 2


def _albums(app):
    from musiclib import browse

    return browse.summaries(app.lib, "album")


# ---- looking at all the online playlists for new songs -----------------------------------------------------------
def _spotify(monkeypatch, playlists):
    """A pretend Spotify: {id: its songs, as (artist, title), or what to raise}. Returns the pages asked for, in order."""
    import base64

    from musiclib import spotify_scrape as scrape

    asked = []
    item = lambda a, t: {"itemV2": {"data": {"uri": f"spotify:track:{a}{t}", "name": t, "artists": {  # noqa: E731
        "items": [{"profile": {"name": a}}]}}}} if t else {"itemV2": {"data": {"uri": "spotify:local:x"}}}

    def page(url):
        asked.append(url.split("spotify.com/")[1])
        pid = url.rsplit("/", 1)[1]
        songs = playlists.get(pid)
        if isinstance(songs, list) and songs and isinstance(songs[0], Exception):
            raise songs.pop(0)
        if "/embed/" in url:
            state = {"props": {"pageProps": {"state": {"data": {"entity": {"trackList": [
                {"uri": f"spotify:track:{a}{t}" if t else "spotify:local:x", "title": t or "x", "subtitle": a,
                 "duration": 1000} for a, t in songs[:100]]}}}}}}
            return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(state)}</script>'
        items = {} if songs is None else {f"spotify:playlist:{pid}": {
            "name": pid, "ownerV2": {"data": {"name": "ana"}},
            "content": {"totalCount": len(songs), "items": [item(a, t) for a, t in songs[:30]]}}}
        state = base64.b64encode(json.dumps({"entities": {"items": items}}).encode()).decode()
        return f'<script id="initialState" type="text/plain">{state}</script>'

    def browser(url, total, cancel=None):
        asked.append("browser " + url.rsplit("/", 1)[1])
        return [{"artist": a, "title": t, "url": ""} for a, t in playlists[url.rsplit("/", 1)[1]] if t], True

    monkeypatch.setattr(scrape, "_fetch_spotify_page", page)
    monkeypatch.setattr(scrape, "_scrape_playlist_tracks_in_browser", browser)
    return asked


def _online(lib_, **lists):
    for name, songs in lists.items():
        lib_.add_playlist(name, [{"artist": a, "title": t} for a, t in songs if t], source="Spotify", owner="ana",
                          url=f"https://open.spotify.com/playlist/{name}")


def test_checking_all_playlists_asks_for_as_little_as_it_can(monkeypatch):
    from musiclib import update_all

    lib_ = _lib()
    songs = lambda who, n: [(who, f"{who} {i}") for i in range(n)]  # noqa: E731
    small, middle, big, gone = songs("S", 5), songs("M", 60), songs("B", 150), songs("G", 3)
    _online(lib_, small=small, middle=middle, big=big, gone=gone, odd=songs("O", 39))
    lib_.create_playlist("Mine", [1])
    web = {"small": small[1:] + [("S", "new")], "middle": list(middle), "big": big + [("B", "new")],
           "odd": songs("O", 39) + [("", "")]}  # its last entry is a file of the owner's PC, which is no song
    asked = _spotify(monkeypatch, web)
    look = lambda **kw: update_all.check(lib_, update_all.candidates(lib_), pause=0, **kw)  # noqa: E731
    counted = []
    res = look(on_count=lambda *n: counted.append(n))
    assert asked == ["playlist/big", "browser big", "playlist/gone", "playlist/middle", "playlist/odd",
                     "embed/playlist/odd", "playlist/small"]
    changed = {d["name"]: d for d in res["changed"]}
    assert set(changed) == {"big", "small"} and counted[-1] == (5, 5)
    assert [t["title"] for t in changed["big"]["new"]] == [t["title"] for t in changed["small"]["new"]] == ["new"]
    assert [r["title"] for r in changed["small"]["gone"]] == ["S 0"] and not changed["big"]["gone"]
    assert res["failed"] == [("gone", "Spotify does not show this playlist: it was deleted or made private")]
    assert "2 new songs in 2 of them. 1 could not be read." in update_all.summary(res)
    assert lib_.stats()["tracks"] == 257  # nothing was added

    # those with new songs, and the one that could not be read, are first in line next time; the others had their look
    assert [r["name"] for r in update_all.not_recent(update_all.candidates(lib_))] == ["big", "gone", "small"]
    assert update_all.apply(lib_, res["changed"]) == {"playlists": 2, "added": 2, "removed": 0}
    asked.clear()
    res = look()
    assert asked[0] == "playlist/gone" and sorted(asked[1:]) == [f"playlist/{n}" for n in ("big", "middle", "odd", "small")]
    assert [(d["name"], len(d["new"]), len(d["gone"])) for d in res["changed"]] == [("small", 0, 1)]
    update_all.apply(lib_, res["changed"], remove_gone=True)
    assert len(lib_.tracks(playlist="small")) == 5
    web["middle"][0] = ("M", "another")  # as many songs as before, but not the same
    assert [t["title"] for t in look()["changed"][0]["new"]] == ["another"] and asked[-1] != "browser middle"
    lib_.close()


def test_a_check_gives_spotify_the_break_it_asks_for(monkeypatch):
    from musiclib import update_all
    from musiclib.spotify_scrape import RateLimited

    class Clock(threading.Event):
        slept = []

        def wait(self, timeout=None):
            self.slept.append(timeout)

    lib_, one = _lib(), [("A", "One")]
    _online(lib_, a=one, b=one, c=one, d=one)
    web = {n: list(one) for n in "abcd"}
    asked, rows = _spotify(monkeypatch, web), lambda: update_all.candidates(lib_)
    web["b"].insert(0, RateLimited(30))  # a short break: it is taken, then the same page again, then slower
    clock = Clock()
    res = update_all.check(lib_, rows(), cancel=clock, pause=1)
    assert asked == ["playlist/a", "playlist/b", "playlist/b", "playlist/c", "playlist/d"] and not res["stopped"]
    assert 1 <= clock.slept[0] <= 1.5 and clock.slept[1] == 31 and all(6 <= s <= 9 for s in clock.slept[2:])

    lib_.conn.execute("UPDATE playlists SET checked_at=NULL")
    for breaks in ([RateLimited(3600)], [RateLimited(None), RateLimited(5)]):  # a long one, or a second one, ends it
        web["b"][:0] = breaks
        asked.clear()
        res = update_all.check(lib_, rows(), cancel=Clock(), pause=0)
        assert (res["checked"], res["left"]) == (1, 3) and "Spotify asks to wait" in res["stopped"] and "playlist/c" not in asked
        assert "3 were not looked at" in update_all.summary(res)
        assert [r["name"] for r in update_all.not_recent(rows())] == ["b", "c", "d"]
        lib_.conn.execute("UPDATE playlists SET checked_at=NULL")

    stop = threading.Event()
    res = update_all.check(lib_, rows(), on_count=lambda n, of: n == 2 and stop.set(), cancel=stop, pause=0)
    assert (res["checked"], res["left"], res["stopped"]) == (2, 2, "cancelled")
    lib_.close()


def test_a_page_that_says_too_many_requests_is_not_asked_again_by_itself(monkeypatch):
    import http.server

    from musiclib import spotify_scrape as scrape

    hits = []

    class Busy(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(404 if self.path == "/gone" else 429)
            self.send_header("Retry-After", "7200")
            self.send_header("Content-Length", "0")
            self.end_headers()

        log_message = lambda self, *a: None  # noqa: E731

    server = http.server.HTTPServer(("127.0.0.1", 0), Busy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        here = f"http://127.0.0.1:{server.server_port}"
        with pytest.raises(scrape.RateLimited, match="wait 120 min") as e:
            scrape._fetch_spotify_page(here + "/x")
        assert e.value.wait == 7200 and hits == ["/x"]
        with pytest.raises(ValueError, match="deleted or made private"):
            scrape._fetch_spotify_page(here + "/gone")
    finally:
        server.shutdown()
        server.server_close()


def test_songs_that_could_not_be_read_are_not_taken_for_gone(monkeypatch):
    from musiclib import spotify_scrape as scrape
    from musiclib import sync, update_all

    lib_ = _lib()
    songs = [("A", f"Song {i}") for i in range(150)]
    _online(lib_, long=songs)
    _spotify(monkeypatch, {"long": songs + [("A", "new")]})
    monkeypatch.setattr(scrape, "_scrape_playlist_tracks_in_browser", lambda *a: ([], False))  # no playwright
    live = sync.fetch_remote("https://open.spotify.com/playlist/long")
    assert (len(live["tracks"]), live["total"], live["complete"]) == (30, 151, False)
    assert sync.diff_playlist(lib_, "long", live["tracks"], live["complete"])["gone"] == []
    res = update_all.check(lib_, update_all.candidates(lib_), pause=0)
    assert not res["changed"] and res["failed"] == [("long", "only 30 of its 151 songs could be read")]
    assert update_all.candidates(lib_)[0]["checked_at"] is None
    lib_.close()


def test_updating_playlists_from_the_command_line(tmp_path, monkeypatch, capsys):
    from musiclib import cli, update_all

    db = str(tmp_path / "l.db")
    lib_ = Library(db)
    _online(lib_, a=[("A", "One")], b=[("B", "Two")])
    lib_.close()
    asked = _spotify(monkeypatch, {"a": [("A", "One"), ("A", "New")], "b": [("B", "Two")]})
    monkeypatch.setattr(update_all, "PAUSE", 0)
    assert cli.main(["--db", db, "update-playlist", "--all"]) == 0
    out = capsys.readouterr().out
    assert "looking at 2 playlists" in out and "  + A - New" in out and "add --apply" in out
    asked.clear()
    assert cli.main(["--db", db, "update-playlist", "--all", "--apply"]) == 0
    out = capsys.readouterr().out
    assert asked == ["playlist/a"] and "1 of 2 playlists were looked at less than 12 hours ago" in out and "added 1" in out
    assert cli.main(["--db", db, "update-playlist", "a"]) == 0
    assert "online 2 | library 2 | new 0 | gone 0" in capsys.readouterr().out
    assert cli.main(["--db", db, "update-playlist"]) == 1
    assert "--all" in capsys.readouterr().out


def test_the_window_with_what_is_new_in_the_playlists(tmp_path, make_app, monkeypatch):
    from tkinter import messagebox

    from musiclib import update_all

    db, asked_user = tmp_path / "l.db", []
    lib_ = Library(db)
    _online(lib_, a=[("A", "One")], b=[("B", "Two")], c=[("C", "Three")])
    lib_.close()
    _spotify(monkeypatch, {"a": [("A", "One"), ("A", "New")], "b": [("B", "Other")], "c": [("C", "Three")]})
    monkeypatch.setattr(update_all, "PAUSE", 0)
    for kind in ("askokcancel", "askyesnocancel", "showinfo"):
        monkeypatch.setattr(messagebox, kind, lambda title, text, **kw: asked_user.append(text) or True)
    app = make_app(db)
    opened, real = [], app._update_all_window
    app._update_all_window = lambda res: opened.append(real(res))
    app.update_all_playlists()
    assert "in 3 playlist(s)" in asked_user[-1] and "about 1 minute" in asked_user.pop()
    for _ in range(100):
        _wait(app, 0.05)
        if opened:
            break
    win = opened.pop()
    tv = next(w for f in win.winfo_children() for w in f.winfo_children() if w.winfo_class() == "Treeview")
    assert [(tv.item(i, "text"), tv.set(i, "new"), tv.set(i, "gone")) for i in tv.get_children()] == [("a", "1", ""), ("b", "1", "1")]
    tv.selection_set(tv.get_children(tv.get_children()[0])[0])  # a song: its playlist
    app.update()
    buttons = {w.cget("text"): w for f in win.winfo_children() for w in f.winfo_children() if w.winfo_class() == "TButton"}
    assert "Add all 2 new songs" in buttons
    buttons["Only the playlists highlighted"].invoke()
    _wait(app, 0.5)
    assert "Added 1 song(s) to 1 playlist(s)" in app.status.get() and not app.busy
    assert {r["title"] for r in app.lib.tracks(playlist="a")} == {"One", "New"} and len(app.lib.tracks(playlist="b")) == 1

    app.update_all_playlists()  # c and a have had their look: only b is due
    assert "2 of the 3 playlists had nothing new" in asked_user.pop()
    for _ in range(100):
        _wait(app, 0.05)
        if opened:
            break
    assert len(opened) == 1
    app.update_all_playlists(["nothing of the kind"])
    assert "None of these playlists" in asked_user.pop()


# ---- the mini player and notifications ---------------------------------------------------------------------------
def test_the_mini_player_takes_the_place_of_the_big_window(tmp_path, make_app):
    db = tmp_path / "l.db"
    lib_ = Library(db)
    with lib_.tx():
        for n in (1, 2):
            path = tmp_path / f"{n}.mp3"
            _long_mp3(path)
            lib_.upsert_track("Band", f"Song {n}", local_path=str(path))
    lib_.close()
    app = make_app(db)
    app.play_all()
    app.open_mini()
    app.update()
    mini = app.mini
    assert app.state() == "withdrawn" and mini.win.state() == "normal"

    def on_top(yes):
        """The pin says so, and so does the window (on Linux that takes a window manager, which CI has not)."""
        assert str(app.mini.pin.cget("style")) == ("MiniOn.TButton" if yes else "Mini.TButton")
        if os.name == "nt":
            assert bool(app.mini.win.attributes("-topmost")) == yes

    on_top(True)
    assert mini.play.cget("text") == "⏸" and app.now_title.get() == "Song 1"
    app.open_mini()
    assert app.mini is mini  # only one
    app.player.next()
    app.toggle_play()
    app.toggle_mute()
    app._favourite_playing()
    assert app.now_title.get() == "Song 2"
    for mine, its in ((mini.play, app.play_btn), (mini.mute, app.mute_btn), (mini.heart, app.heart_btn)):
        assert mine.cget("text") == its.cget("text")
    assert mini.play.cget("text") == "▶" and float(mini.seek.cget("to")) == float(app.seek.cget("to"))
    app.vol_var.set(0.3)
    assert mini.vol.get() == app.vol.get() == 0.3
    app.update()
    end = float(app.seek.cget("to"))
    for bar, part in ((mini.seek, 0.75), (mini.seek, 0.25)):  # a click goes there
        where = {"x": int(bar.winfo_width() * part), "y": bar.winfo_height() // 2}
        bar.event_generate("<ButtonPress-1>", **where)
        assert app._dragging
        bar.event_generate("<ButtonRelease-1>", **where)
        assert not app._dragging and abs(app.player.position() / end - part) < 0.1
    mini.vol.event_generate("<ButtonPress-1>", x=mini.vol.winfo_width() - 12, y=mini.vol.winfo_height() // 2)
    mini.vol.event_generate("<ButtonRelease-1>")
    assert app.player.volume > 0.8

    mini.pin.invoke()  # not on top any more, and it stays that way
    on_top(False)
    assert app.lib.get_setting("mini_on_top") == "0"
    app.toggle_theme()
    app.hide_window()  # the tray icon shows and hides the window in use
    assert mini.win.state() == "withdrawn" and app.state() == "withdrawn"
    app.toggle_window()
    assert mini.win.state() == "normal" and app.state() == "withdrawn"
    mini.win.geometry("+100+80")
    app.update()
    app.close_mini()
    assert app.state() == "normal" and app.mini is None and not mini.win.winfo_exists()
    app.player.next()
    app.open_mini()
    app.update()
    assert "+100+80" in app.mini.win.geometry()
    on_top(False)
    app._save_session(final=True)
    assert "+100+80" in app.lib.get_setting("mini_window")
    app._close()  # with the mini player open


def test_a_notification_says_what_plays_when_nobody_is_looking(tmp_path, make_app, monkeypatch):
    from musiclib.ui import desktop

    db, told, focus = tmp_path / "l.db", [], [""]
    lib_ = Library(db)
    with lib_.tx():
        for n in (1, 2, 3):
            path = tmp_path / f"{n}.mp3"
            _long_mp3(path)
            tid = lib_.upsert_track("Band", f"Song {n}", local_path=str(path))
            lib_.conn.execute("UPDATE tracks SET album='First', year='1999', tags_path=local_path WHERE id=?", (tid,))
    lib_.close()
    monkeypatch.setattr(desktop, "NOTICE_AFTER", 50)
    app = make_app(db)
    app.tray.notify = lambda *a: told.append(a)
    app._away = lambda: not focus[0]

    app.play_all()
    _wait(app, 0.2)
    assert told == []  # off until asked for
    app.song_notices.set(True)
    app._toggle_notices()
    assert not app.song_notices.get() and "tray icon" in app.status.get()  # (the tests have no tray icon)
    app.tray.running = True
    app.song_notices.set(True)
    app._toggle_notices()
    assert told.pop() == ("Song 1", "Band\nFirst \u00b7 1999", b"") and app.lib.get_setting("song_notices") == "1"
    app.player.next()
    app.player.next()  # passing through a song tells nothing of it
    _wait(app, 0.2)
    assert [t[0] for t in told] == ["Song 3"]
    app.player.pause()
    app.player.resume()
    app.player.seek(3)
    _wait(app, 0.2)
    assert len(told) == 1
    focus[0] = "."  # in musiclib's window one sees it there
    app.player.previous()
    app.player.previous()
    _wait(app, 0.2)
    assert len(told) == 1 and app.now_title.get() != "Song 3"


def test_a_long_title_is_cut_for_a_notification():
    from musiclib import tray

    assert tray._cut("a" * 63, 63) == "a" * 63 and tray._cut("a" * 64, 63) == "a" * 62 + "\u2026"


# ---- lyrics (all of them made up) -------------------------------------------------------------------------------------
LRC = """[ar:Band]
[00:01.00]The kettle hums a purple tune
[00:03.50]
[00:05.00][00:09.00]And teaspoons dance across the moon
[00:07.00]My slippers don't know where they go"""
PLAIN = "A wooden duck went out for bread\nand came back home with jam instead"


def _result(artist, title, duration, text=LRC, **more):
    from musiclib import lyrics

    return dict(dict(artist=artist, title=title, album="", duration=duration, text=text, words=lyrics.plain(text),
                     instrumental=False), **more)


def test_lyrics_with_times_are_read_moved_and_edited():
    from musiclib import lyrics

    lines = lyrics.parse(LRC)
    assert [s for s, _ in lines] == [1, 3.5, 5, 7, 9] and lines[2][1] == lines[4][1] and lines[1][1] == ""
    assert [lyrics.line_at(lines, s) for s in (0, 1, 4.9, 5, 100)] == [-1, 0, 1, 2, 4]
    assert lyrics.parse("[offset:+500]\n" + LRC)[0][0] == 0.5 and lyrics.parse(PLAIN) == [] == lyrics.parse(None)
    assert lyrics.parse("[00:01.00]<00:01.00>Word <00:01.50>by word\n[00:02:50]more")[0][1] == "Word by word"
    assert lyrics.parse(lyrics.with_times(lines)) == lines and lyrics.plain(PLAIN) == PLAIN
    # a corrected word keeps the times; other lines do not
    fixed = lyrics.parse(lyrics.edited(lyrics.plain(LRC).replace("purple", "yellow"), LRC))
    assert [s for s, _ in fixed] == [1, 3.5, 5, 7, 9] and "yellow" in fixed[0][1]
    assert lyrics.edited(PLAIN, LRC) == PLAIN


def test_lyrics_inside_a_file_or_beside_it_are_kept_and_searched(tmp_path):
    from mutagen.id3 import ID3, USLT

    from musiclib import lyrics, smart

    lib_ = _lib()
    a, b, c = (str(_mp3(tmp_path / f"{n}.mp3", 128, 4, artist="Band", title=n)) for n in ("Uno", "Dos", "Tres"))
    tags = ID3(a)
    tags.add(USLT(encoding=3, lang="eng", desc="", text=PLAIN))
    tags.save(a)
    (tmp_path / "Dos.lrc").write_text(LRC, encoding="utf-8")
    tags = ID3(c)
    tags.add(USLT(encoding=3, lang="eng", desc="", text="www.example.com"))  # too short to be lyrics
    tags.save(c)
    ids = [lib_.upsert_track("Band", n, local_path=p) for n, p in (("Uno", a), ("Dos", b), ("Tres", c))]
    lib_.conn.commit()
    assert len(lyrics.unread(lib_)) == 3
    lyrics.save_read(lib_, [(t, p, lyrics.from_file(p)) for t, p in lyrics.unread(lib_)])
    assert not lyrics.unread(lib_)
    got = [lyrics.get(lib_, t) for t in ids]
    assert [(r["source"], r["timed"]) for r in got] == [("file", 0), ("file", 1), ("", 0)] and got[0]["text"] == PLAIN
    assert lyrics.with_words(lib_, "DUCK went") == {ids[0]} and lyrics.with_words(lib_, "went duck") == set()
    assert lyrics.with_words(lib_, "dont know whe") == {ids[1]} == lyrics.with_words(lib_, "don\u2019t know")  # begun; apostrophes
    assert lyrics.with_words(lib_, "uck went") == set() == lyrics.with_words(lib_, " ")
    found = lambda q: {r["id"] for r in smart.run(lib_, q)}  # noqa: E731
    assert found('lyrics:"wooden duck"') == {ids[0]} and found("has:lyrics") == set(ids[:2]) and found("-has:lyrics") == {ids[2]}
    # the lyrics you chose stay when the file is read again, and a song's lyrics go with it
    lyrics.save(lib_, ids[0], "Mine, and quite long enough to count", lyrics.YOURS)
    lib_.conn.execute("UPDATE lyrics SET path=NULL")
    lib_.conn.commit()
    lyrics.save_read(lib_, [(t, p, lyrics.from_file(p)) for t, p in lyrics.unread(lib_)])
    assert lyrics.get(lib_, ids[0])["source"] == "yours" and not lyrics.unread(lib_)
    lib_.merge_tracks(ids[2], ids[0])
    assert lyrics.get(lib_, ids[2])["source"] == "yours" and lyrics.get(lib_, ids[0]) is None


def test_only_the_lyrics_of_the_same_song_are_taken_from_the_site():
    from musiclib import lyrics

    song = dict(id=1, artist="Band, Other", title="Purple Tune (feat. Other) - Remastered 2011", duration=200)
    assert lyrics.query_of(song) == ("Band", "Purple Tune")
    assert lyrics.query_of(dict(artist="X", title="Opus (Part 2)"))[1] == "Opus (Part 2)"
    assert lyrics.query_of(dict(artist="X", title="Comfort (Dealer)"))[1] == "Comfort (Dealer)"
    right = _result("Band", "Purple Tune", 201)
    assert lyrics.best(song, [_result("Stranger", "Purple Tune", 200), _result("Band", "Green Tune Two", 200), right]) == (
        LRC, "lrclib")
    text, _ = lyrics.best(song, [_result("Band", "Purple Tune", 260)])  # another recording: its words, not its times
    assert not lyrics.parse(text) and "kettle" in text
    assert lyrics.best(song, [_result("Band", "Purple Tune", 200, text="", instrumental=True)]) == ("", "instrumental")
    assert lyrics.best(song, []) is None


def test_lyrics_for_all_songs_go_on_where_they_stopped(monkeypatch):
    from musiclib import lyrics

    lib_ = _lib()
    ids = [lib_.upsert_track("Band", t, local_path=f"{t}.mp3", duration=200) for t in ("Alpha", "Bravo", "Charlie", "Delta")]
    lib_.upsert_track("Band", "No file")
    lib_.conn.commit()
    lyrics.save(lib_, ids[3], None, lyrics.NONE)  # none wanted: never looked for
    asked, stop = [], threading.Event()

    def search(artist, title):
        asked.append(title)
        if asked == ["Alpha", "Bravo"]:
            raise lyrics.SiteBusy("a break")
        return [_result("Band", title, 200)] if title != "Charlie" else []

    monkeypatch.setattr(lyrics, "search", search)
    monkeypatch.setattr(lyrics, "LONG_PAUSE", 0)
    told = []

    def tell(done, total, found, row):
        told.append((done, total, found))
        if len(told) == 3:
            stop.set()

    assert lyrics.look_for_all(lib_, stop, tell, pause=0) == "stopped"
    assert asked == ["Alpha", "Bravo", "Bravo"] and told == [(0, 3, 0), (1, 3, 1), (2, 3, 2)]
    stop.clear()
    assert lyrics.look_for_all(lib_, stop, tell, pause=0) is None and asked[3:] == ["Charlie"]
    assert lyrics.wanted(lib_) == [] and lyrics.counts(lib_) == {"files": 4, "lyrics": 2, "timed": 2, "left": 0}
    lib_.edit_track(ids[2], {"title": "Charlie Two"})  # a corrected name is worth another look
    assert [r["id"] for r in lyrics.wanted(lib_)] == [ids[2]]

    def down(artist, title):
        raise OSError("no internet")

    monkeypatch.setattr(lyrics, "search", down)
    monkeypatch.setattr(stop, "wait", lambda s: None)
    assert "no internet" in lyrics.look_for_all(lib_, stop, lambda *a: None, pause=0)


def test_the_lyrics_window_follows_the_song_and_a_click_jumps(make_app, tmp_path, monkeypatch):
    import types

    from musiclib import lyrics
    from musiclib.ui import lyrics_window

    db = str(tmp_path / "t.db")
    lib_ = Library(db)
    a = lib_.upsert_track("Band", "Purple Tune", local_path=str(_mp3(tmp_path / "a.mp3", 128, 10, artist="Band", title="a")), duration=10)
    b = lib_.upsert_track("Band", "Duck", local_path=str(_mp3(tmp_path / "b.mp3", 128, 10, artist="Band", title="b")), duration=10)
    lyrics.save(lib_, a, LRC, lyrics.LRCLIB)
    lib_.close()
    asked, said = [], []
    monkeypatch.setattr(lyrics, "search", lambda artist, title: asked.append(title) or [_result("Band", "Duck", 10, text=PLAIN)])
    app = make_app(db)
    try:
        app.open_lyrics()
        w = app.lyrics.view
        assert w.note.get() == "Nothing is playing"
        at = {"s": 5.2}
        monkeypatch.setattr(app.player, "position", lambda: at["s"])
        sought = []
        monkeypatch.setattr(app.player, "seek", sought.append)
        w.show(_row(app.lib, a))
        w.follow(5.2)
        now = lambda: w.text.get(*w.text.tag_ranges("now")).strip()  # noqa: E731
        assert now().startswith("And teaspoons") and "lrclib.net" in w.note.get()
        w.follow(4.0)  # the empty line in between: the one before it stays
        assert now().startswith("The kettle")
        w.move(lyrics_window.STEP)
        assert lyrics.get(app.lib, a)["shift"] == 0.5 and w.timing_text.get() == "+0.5 s"
        w.text.see(f"{1 + lyrics_window.PAD}.0")
        app.update()
        x, y, width, height = w.text.bbox(f"{1 + lyrics_window.PAD}.2")
        w._clicked(types.SimpleNamespace(x=x + 1, y=y + height // 2))
        assert sought == [1.5]  # its time, moved

        # without lyrics: nothing goes online until you say yes
        monkeypatch.setattr(lyrics_window.messagebox, "askyesno", lambda *a, **k: said.append(a) and False)
        w.show(_row(app.lib, b))
        assert "no lyrics" in w.text.get("1.0", "end") and not asked and not app.lyrics_online.get()
        playing = _row(app.lib, b)
        monkeypatch.setattr(type(app.player), "current", property(lambda self: playing))
        app.lyrics_online.set(True)
        w._online()  # ticked, and "No"
        assert said and not app.lyrics_online.get() and not asked
        monkeypatch.setattr(lyrics_window.messagebox, "askyesno", lambda *a, **k: True)
        app.lyrics_online.set(True)
        w._online()
        assert _wait_until(app, lambda: "wooden duck" in w.text.get("1.0", "end"), 5)
        assert asked == ["Duck"] and "without times" in w.note.get() and app.lib.get_setting(lyrics.ONLINE) == "1"

        # the search box
        app.search.set("lyrics:wooden du")
        app._search_now()
        assert app.tree.get_children() == (str(b),) or [r["id"] for r in app._shown] == [b]
        app.search.set('lyrics:"purple tune" band')
        app._search_now()
        assert [r["id"] for r in app._shown] == [a]
        app.search.set("")
        app.toggle_theme()

        # the tab: nothing is read for it until it is seen, and one question online serves the window too
        tab, read = app.lyrics_tab, []
        get = lyrics.get
        monkeypatch.setattr(lyrics, "get", lambda lib, tid: read.append(tid) or get(lib, tid))
        app.toggle_lyrics()
        assert app.lyrics is None and not tab.winfo_viewable()
        app._player_changed(playing, "playing")
        assert not read and tab.stale
        app.nb.select(app.nb.index("end") - 1)
        assert _wait_until(app, lambda: "wooden duck" in tab.text.get("1.0", "end"), 3) and not tab.stale
        playing = _row(app.lib, a)
        at["s"] = 5.2
        app._player_changed(playing, "playing")
        assert tab.text.get(*tab.text.tag_ranges("now")).startswith("The kettle")  # moved half a second, above
        assert tab.follow(5.2) == pytest.approx(.15)
        app.lib.conn.execute("DELETE FROM lyrics")
        app.lib.conn.commit()
        asked.clear()
        app.open_lyrics()
        app._lyrics_follow()
        assert _wait_until(app, lambda: not app._lyrics_asked, 5) and asked == ["Purple Tune"]
    finally:
        app.destroy()


def test_lyrics_stay_still_for_a_song_with_auto_scroll_off(make_app, tmp_path, monkeypatch):
    import types

    from musiclib import lyrics
    from musiclib.ui import lyrics_window

    db = str(tmp_path / "t.db")
    with contextlib.closing(Library(db)) as l:
        a, b = l.upsert_track("Band", "Purple Tune", duration=200), l.upsert_track("Band", "Other Tune", duration=200)
        for tid in (a, b):
            lyrics.save(l, tid, LRC, lyrics.LRCLIB)
        l.conn.execute("ALTER TABLE lyrics DROP COLUMN still")  # a library from before there was one
        l.conn.commit()
    app = make_app(db)
    playing, sought = [_row(app.lib, a)], []
    monkeypatch.setattr(type(app.player), "current", property(lambda self: playing[0]))
    monkeypatch.setattr(app.player, "position", lambda: 5.2)
    monkeypatch.setattr(app.player, "seek", sought.append)
    app.nb.select(app.nb.index("end") - 1)
    app.open_lyrics()
    w, tab = app.lyrics.view, app.lyrics_tab
    marked = lambda view: bool(view.text.tag_ranges("now"))  # noqa: E731
    assert _wait_until(app, lambda: marked(w) and marked(tab)) and w.auto.get()
    w.auto_btn.invoke()
    assert lyrics.get(app.lib, a)["still"] == 1
    assert _wait_until(app, lambda: not marked(w) and tab.still and not marked(tab)) and not tab.auto.get()
    w.text.yview_moveto(0)
    _wait(app, 0.4)
    assert w.text.yview()[0] == 0 and not w.timing.winfo_ismapped() and w.follow(5.2) is None  # it stays there
    x, y, _, height = w.text.bbox(f"{1 + lyrics_window.PAD}.2")
    w._clicked(types.SimpleNamespace(x=x + 1, y=y + height // 2))
    assert not sought  # its times are wrong

    playing[0] = _row(app.lib, b)  # only that song
    app._lyrics_follow()
    assert marked(w) and w.auto.get()
    playing[0] = _row(app.lib, a)
    app._lyrics_follow()
    assert w.still and not marked(w)
    tab.auto_btn.invoke()
    assert _wait_until(app, lambda: marked(w) and marked(tab)) and lyrics.get(app.lib, a)["still"] == 0
    lyrics.keep_still(app.lib, a, True)
    lyrics.save(app.lib, a, LRC, lyrics.YOURS)  # other lyrics: their times may fit
    assert lyrics.get(app.lib, a)["still"] == 0


def test_other_lyrics_are_chosen_corrected_or_typed_in(make_app, tmp_path, monkeypatch):
    from musiclib import lyrics

    db = str(tmp_path / "t.db")
    lib_ = Library(db)
    a = lib_.upsert_track("Band", "Purple Tune", duration=200)
    lib_.set_setting(lyrics.ONLINE, "1")
    lib_.close()
    monkeypatch.setattr(lyrics, "search", lambda artist, title: [
        _result("Band", "Purple Tune", 300, text=PLAIN), _result("Band", "Purple Tune", 201)])
    app = make_app(db)
    try:
        row = _row(app.lib, a)
        f = app.find_lyrics(row)
        assert _wait_until(app, lambda: len(f.items) == 2, 5)
        app.update()
        assert "kettle" in f.text.get("1.0", "end") and f.tree.set("0", "kind") == "with times"  # the one that fits is first
        assert "+100 s" in f.tree.set("1", "length")
        f.text.insert("1.0", "Oh, ")
        f.use()
        got = lyrics.get(app.lib, a)
        assert got["source"] == "yours" and got["timed"] and lyrics.parse(got["text"])[0][1].startswith("Oh, The kettle")
        f = app.find_lyrics(row)
        assert _wait_until(app, lambda: len(f.items) == 3, 5)  # the ones in use now are offered too
        f.tree.selection_set("2")
        app.update()
        f.use()
        assert tuple(lyrics.get(app.lib, a))[1:4] == (PLAIN, 0, "lrclib")
        f = app.find_lyrics(row)
        f.none()
        assert lyrics.get(app.lib, a)["source"] == "none" and not app._lyrics_look(row)

        app.lyrics_all_window()
        app.lyrics_all_window()  # once only
        w = app._lyrics_all_win
        assert str(w["go"]["state"]) == "disabled" and "0 of your 0 songs" in w["said"].get()
        w["win"].destroy()
        app.update()
        assert app._lyrics_all_win is None
    finally:
        app.destroy()


# ---- one box for any link, or a name ---------------------------------------------------------------------------------
def test_any_link_or_a_name_is_understood(tmp_path, monkeypatch):
    from musiclib import importers, spotify_scrape

    song = {"name": "Awake", "artists": [{"name": "Tycho"}, {"name": "Ana"}], "duration": 283000}
    album = {"name": "Dive", "subtitle": "Tycho", "trackList": [
        {"uri": "spotify:track:a1", "title": "A Walk", "subtitle": "Tycho", "duration": 316000},
        {"uri": "spotify:track:a2", "title": "Hours", "subtitle": "Tycho,\u00a0Ana", "duration": 345000}]}
    asked = []

    def page(url):
        asked.append(url)
        entity = song if "/track/" in url else album if "/album/" in url else {}
        return {"props": {"pageProps": {"state": {"data": {"entity": entity}}}}}

    monkeypatch.setattr(spotify_scrape, "_fetch_spotify_page", page)
    monkeypatch.setattr(spotify_scrape, "_extract_spotify_initial_state", lambda found: found)
    monkeypatch.setattr(importers, "_ask_youtube", lambda url, sign_in, what: (asked.append(url), {
        "title": "Ana - Two (live)", "uploader": "x", "duration": 200, "url": "https://stream.example/secret"})[1])
    file = tmp_path / "walk.mp3"
    file.write_bytes(b"x")
    with contextlib.closing(Library(tmp_path / "l.db")) as lib:
        lib.upsert_track("Tycho", "A Walk", local_path=str(file))
        found = importers.look_up(lib, " https://open.spotify.com/intl-pt/track/abc123?si=1 ")
        assert (found["kind"], found["name"], found["have"]) == ("song", "Tycho, Ana - Awake", 0)
        assert asked[-1].endswith("/embed/track/abc123")
        before = lib.stats()
        assert importers.look_up(lib, "Ana - Three")["tracks"] == [{"artist": "Ana", "title": "Three"}] and lib.stats() == before
        video = importers.look_up(lib, "https://www.youtube.com/watch?v=abcdefghijk&list=RDabcdefghijk")
        assert video["kind"] == "song"
        assert video["tracks"][0]["url"] == "https://www.youtube.com/watch?v=abcdefghijk" == asked[-1]
        assert importers.look_up(lib, "https://youtu.be/abcdefghijk?t=3")["tracks"][0]["title"] == "Two (live)"
        for wrong in ("just a title", "https://example.org/song", "https://open.spotify.com/track/"):
            with pytest.raises(ValueError, match="Artist - Title"):
                importers.look_up(lib, wrong)
        with pytest.raises(ValueError, match="no such song"):
            song.clear()
            importers.look_up(lib, "https://open.spotify.com/track/gone")
        dive = importers.look_up(lib, "https://open.spotify.com/album/xyz")
        assert (dive["name"], len(dive["tracks"]), dive["have"]) == ("Dive - Tycho", 2, 1)
        ids = importers.add_found(lib, dive)
        assert [r["id"] for r in lib.tracks(playlist="Dive - Tycho")] == ids and len(ids) == 2
        assert len(importers.add_found(lib, found)) == 1 and lib.track_id("Tycho, Ana", "Awake")


def test_lyrics_can_be_looked_for_for_some_songs_only(tmp_path, monkeypatch):
    import threading

    from musiclib import lyrics

    looked = []
    monkeypatch.setattr(lyrics, "look", lambda lib, row: looked.append(row["title"]) or True)
    with contextlib.closing(Library(tmp_path / "l.db")) as lib:
        ids = [lib.upsert_track("Ana", t, local_path=f"{t}.mp3") for t in ("One", "Two", "Three")]
        assert lyrics.look_for_all(lib, threading.Event(), lambda *a: None, pause=0, only={ids[1]}) is None and looked == ["Two"]


def test_shuffle_mixes_every_queue_and_the_song_playing_stays_first(tmp_path, monkeypatch):
    from musiclib import player

    p = player.Player()
    monkeypatch.setattr(p, "_start", lambda row, start=0.0: True)
    rows = [{"id": i, "local_path": f"{i}.mp3"} for i in range(50)]
    assert p.set_queue(rows, 7) and p._order == list(range(50))
    p.set_shuffle(True)
    p.set_queue(rows, 7)
    assert p.current["id"] == 7 and p._order[0] == 7 and sorted(p._order) == list(range(50)) != p._order
    p.go_on_with(rows[10:40])
    assert p.current["id"] == 7 and p._order[0] == 0 and sorted(p._order) == list(range(31)) != p._order
    p.set_shuffle(False)
    p.go_on_with(rows[10:40])
    assert p.current["id"] == 7 and p._order == list(range(31))
