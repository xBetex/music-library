from musiclib import dedupe, files, importers, pick
from musiclib.db import Library
from musiclib.normalize import norm, track_key
import json


def lib():
    return Library(":memory:")


def test_norm_strips_noise_and_accents():
    assert norm("Héllo (Official Video)") == "hello"
    assert track_key("AC/DC", "Back In Black") == track_key("ac dc", "back in black")


def test_add_playlist_merges_by_key_and_keeps_both_urls():
    l = lib()
    l.add_playlist("A", [{"artist": "X", "title": "Song", "url": "https://open.spotify.com/track/1"}])
    l.add_playlist("B", [{"artist": "x", "title": "Song (Official Audio)", "url": "https://youtu.be/abc"}])
    assert l.stats()["tracks"] == 1 and l.stats()["playlists"] == 2
    t = l.tracks()[0]
    assert t["spotify_url"] and t["youtube_url"]


def test_fuzzy_dedupe_merge_keeps_links_and_local(tmp_path):
    l = lib()
    l.add_playlist("A", [{"artist": "Daft Punk", "title": "One More Time"}])
    l.add_playlist("B", [{"artist": "Daft Punk", "title": "One More Tyme"}])
    with l.tx():
        l.conn.execute("UPDATE tracks SET local_path='f.mp3' WHERE title='One More Tyme'")
    groups = dedupe.find_duplicates(l)
    assert len(groups) == 1
    assert dedupe.merge_duplicates(l, groups) == 1
    assert l.stats()["tracks"] == 1
    t = l.tracks()[0]
    assert t["local_path"] == "f.mp3"
    assert len(l.tracks(playlist="A")) == 1 and len(l.tracks(playlist="B")) == 1


def test_dedupe_does_not_merge_different_numbers():
    l = lib()
    l.add_playlist("A", [{"artist": "Band", "title": "Song Part 1"}, {"artist": "Band", "title": "Song Part 2"}])
    assert dedupe.find_duplicates(l) == []


def test_scan_matches_files_and_missing(tmp_path):
    l = lib()
    l.add_playlist("A", [{"artist": "Foo", "title": "Bar"}, {"artist": "Foo", "title": "Baz"}])
    (tmp_path / "Foo - Bar.mp3").write_bytes(b"x")
    (tmp_path / "Other - Thing.mp3").write_bytes(b"x")
    s = files.scan_folder(l, tmp_path)
    assert s["matched"] == 1 and s["orphans"] == 1
    assert [r["title"] for r in l.tracks(playlist="A", local=False)] == ["Baz"]
    (tmp_path / "Foo - Bar.mp3").unlink()
    assert files.prune_missing_files(l) == 1


def test_import_legacy_both_shapes(tmp_path):
    l = lib()
    p1 = tmp_path / "pl.json"
    p1.write_text(json.dumps({"Mix": {"url": "u", "source": "Spotify",
                  "songs": [{"artist": "A", "title": "T", "url": "https://open.spotify.com/track/9"}]}}))
    p2 = tmp_path / "ml.json"
    p2.write_text(json.dumps([{"artist": "A", "title": "T", "filepath": "a.mp3", "duration": 3.0}]))
    importers.import_legacy_json(l, p1)
    importers.import_legacy_json(l, p2)
    assert l.stats() == {"tracks": 1, "playlists": 1, "local": 1, "missing": 0}


def test_random_pick_filters():
    l = lib()
    l.add_playlist("A", [{"artist": "A", "title": "One"}, {"artist": "A", "title": "Two"}])
    assert pick.random_track(l, "A", local=True) == []
    assert len(pick.random_track(l, "A", n=5)) == 2


def test_dedupe_respects_roman_numerals_and_versions():
    l = lib()
    l.add_playlist("A", [{"artist": "Meth", "title": "Guillotine II"}, {"artist": "Meth", "title": "Guillotine"},
                         {"artist": "Amy", "title": "Valerie"}, {"artist": "Amy", "title": "Valerie Live"}])
    assert dedupe.find_duplicates(l) == []


def test_sync_diff_and_apply():
    from musiclib import sync
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": "Old"}, {"artist": "A", "title": "Keep"}], url="u")
    remote = [{"artist": "A", "title": "Keep"}, {"artist": "B", "title": "New", "url": "https://open.spotify.com/track/1"}]
    d = sync.diff_playlist(l, "P", remote)
    assert [t["title"] for t in d["new"]] == ["New"] and [r["title"] for r in d["gone"]] == ["Old"]
    assert sync.apply_diff(l, "P", d, remove_gone=False) == {"added": 1, "removed": 0}
    assert len(l.tracks(playlist="P")) == 3
    assert sync.apply_diff(l, "P", d, remove_gone=True)["removed"] == 1
    assert sorted(r["title"] for r in l.tracks(playlist="P")) == ["Keep", "New"]
    assert l.stats()["tracks"] == 3  # 'Old' stays in the library


def test_titles_of_symbols_are_songs_of_their_own(tmp_path):
    from musiclib import download, resolver, smart

    assert norm("???") == "???" and norm(" \u2026 ") == "..." and norm("What?") == "what" and norm("  ") == "" == norm(None)
    l, artist = lib(), "The Band With Quite A Long Name"
    ids = [l.upsert_track(artist, t) for t in ("???", "!!!", "?", "+", "What?")]
    assert len(set(ids)) == 5 and l.upsert_track(artist.upper(), " ??? ") == ids[0]
    assert dedupe.find_duplicates(l, 80) == []  # nor are they offered as one
    names = [download._stem(r) for r in l.tracks()]
    assert len(set(names)) == 5 and not any(set(n) & set('<>:"/\\|?*') for n in names)
    assert all(track_key("", n.split(" - ")[1]) == track_key("", r["title"]) for n, r in zip(names, l.tracks()))
    found = lambda q: {r["title"] for r in smart.run(l, q)}
    assert found("title:!!!") == {"!!!"} and found("title:?") == {"???", "?", "What?"} and found("+") == found("band")
    assert found("band - what") == {"What?"}  # pasted as "Artist - Title"
    row = l.conn.execute("SELECT * FROM tracks WHERE id=?", (ids[0],)).fetchone()
    right, wrong = ({"title": f"{artist} - {t}", "duration": 200, "channel": artist} for t in ("???", "Other"))
    assert resolver.rank_candidates(row, [wrong, right])[0][1] is right


def test_an_old_library_gets_new_keys_for_titles_of_symbols(tmp_path):
    db = tmp_path / "old.db"
    l = Library(db)
    l.add_playlist("P", [{"artist": "X", "title": "???"}], url="https://open.spotify.com/playlist/1")
    l.add_playlist("Q", [{"artist": "X", "title": "Song"}], url="https://open.spotify.com/playlist/2")
    nameless = l.upsert_track("", "Alone")
    for name in "PQ":
        l.mark_checked(name, 2)
    with l.tx():  # as older versions had it
        l.conn.execute("UPDATE tracks SET key='x|' WHERE title='???'")
        l.conn.execute("DELETE FROM settings WHERE key='keys_made'")
    l.close()
    for _ in range(2):  # the second time there is nothing left to do
        l = Library(db)
        assert {r["key"] for r in l.tracks()} == {"x|???", "x|song", "|alone"} and l.track_id("", "Alone") == nameless
        assert l.track_id("X", "!!!") is None
        # what "!!!" was lost in is read whole at the next look online; other playlists are not
        assert dict(l.conn.execute("SELECT name, online_total FROM playlists").fetchall()) == {"P": None, "Q": 2}
        l.close()


def test_a_transaction_inside_another_is_saved_with_it():
    l = lib()
    try:
        with l.tx():
            with l.tx():  # first thing in it: must not be saved by itself
                l.upsert_track("A", "inner")
            l.upsert_track("A", "outer")
            raise RuntimeError
    except RuntimeError:
        pass
    assert l.tracks() == []
    with l.tx():
        l.upsert_track("A", "kept")
        try:
            with l.tx():
                l.upsert_track("A", "failed")
                raise ValueError
        except ValueError:
            pass
        l.set_setting("x", "1")
    l.conn.rollback()  # nothing is left unsaved
    assert [r["title"] for r in l.tracks()] == ["kept"] and l.get_setting("x") == "1"


def test_the_search_box_reads_smart_terms_and_leaves_names_alone():
    from musiclib import smart

    def split(text):
        words, terms, wrong = smart.split_search(text)
        return words, list(terms), wrong

    assert split("don't stop") == ("don't stop", [], "")  # no quotes opened
    assert split("re:stacks 2:45 AC/DC") == ("re:stacks 2:45 AC/DC", [], "")
    for name in ("missing", "Local hero", "orphan girl", "-local"):
        assert split(name) == (name, [], "")
    assert split("local favourite") == ("", ["local", "favourite"], "")
    assert split('blue Artist:"tim maia" -local') == ("blue", ["Artist:tim maia", "-local"], "")
    assert split('artist:"tim ma') == ("", ["artist:tim ma"], "")  # its second quote is still to come
    assert split("blue artist:") == split('blue artist:"') == ("blue", [], "")
    words, terms, wrong = split("blue plays:> year:1990")
    assert (words, terms) == ("blue", ["year:1990"]) and wrong.startswith("plays:>: bad number")

    for term in ("artist:tim maia", "any:don't", 'title:the "one" \\ only', "plays:>3", "local"):
        import shlex
        assert shlex.split(smart.quoted(term)) == [term]
    assert smart.quoted("artist:tim maia") == 'artist:"tim maia"'


def test_any_looks_where_the_search_box_does():
    from musiclib import smart

    l = Library(":memory:")
    a, b = l.upsert_track("Legião Urbana", "Tempo Perdido"), l.upsert_track("Ira!", "Núcleo Base")
    l.add_playlist("Rock nacional", [{"artist": "Ira!", "title": "Núcleo Base"}], url="u", source="Spotify", owner="ana")
    found = lambda q: {r["id"] for r in smart.run(l, q)}  # noqa: E731
    assert found('any:"tempo legiao"') == {a} and found('any:"nacional ira ana"') == {b} and found("-any:nacional") == {a}
    l.close()
