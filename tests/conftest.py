import pytest


def pytest_collection_modifyitems(items):
    """The tests that open a window take most of the time: they are marked, so that -m "not window" leaves them out."""
    for item in items:
        if {"make_app", "tk_root"} & set(item.fixturenames):
            item.add_marker("window")


@pytest.fixture(autouse=True)
def no_real_firefox(monkeypatch):
    """No test reads the sign-in of the person who runs it, or opens their Firefox."""
    from musiclib import youtube_login

    monkeypatch.setattr(youtube_login, "_firefox_dirs", lambda: [])
    monkeypatch.setattr(youtube_login, "open_firefox", lambda: pytest.fail("a test opened Firefox"))


@pytest.fixture(autouse=True)
def _no_youtube(monkeypatch):
    """No test searches YouTube (a search finds one good video) or installs Deno; whether this computer has it says nothing."""
    from musiclib import resolver, updates

    monkeypatch.setattr(resolver, "search_youtube", lambda row, *a, **k: [
        {"id": "x", "title": f"{row['artist']} - {row['title']}", "duration": row["duration"], "channel": row["artist"]}])
    monkeypatch.setattr(updates, "deno", lambda: "deno")
    monkeypatch.setattr(updates, "install_deno", lambda: pytest.fail("a test installed Deno"))


@pytest.fixture(autouse=True)
def _no_lyrics_site(monkeypatch):
    """No test asks lrclib.net for lyrics."""
    from musiclib import lyrics

    monkeypatch.setattr(lyrics, "SITE", "http://127.0.0.1:9/")
