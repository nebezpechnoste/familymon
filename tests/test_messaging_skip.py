import re

import pytest

from familymon.capture.messaging_skip import MessagingSkipList


def _make(classes=(), patterns=()):
    return MessagingSkipList(
        window_classes=frozenset(classes),
        title_patterns=tuple(re.compile(p, re.IGNORECASE) for p in patterns),
    )


def test_skip_by_class_case_insensitive():
    skip = _make(classes=["discord", "signal"])
    assert skip.should_skip("Discord", "anything")
    assert skip.should_skip("DISCORD", None)
    assert not skip.should_skip("firefox", "Discord")


def test_skip_matches_snap_namespaced_class():
    """Snap packages report `name_binary`-style classes (e.g. Telegram-Desktop
    snap reports `telegram-desktop_telegram-desktop`). A single skip-list entry
    must match all three packaging conventions: native, flatpak, snap."""
    skip = _make(classes=["telegram-desktop"])
    assert skip.should_skip("telegram-desktop_telegram-desktop", None)
    assert skip.should_skip("Telegram-Desktop_Telegram-Desktop", None)
    assert skip.should_skip("telegram-desktop", None)  # native


def test_skip_does_not_partial_match_substrings():
    """Splitting on `_` is segment-level, not substring — `firefox` in skip
    list must not accidentally catch `firefox-screenshot-tool`."""
    skip = _make(classes=["firefox"])
    assert skip.should_skip("firefox", None)
    assert skip.should_skip("firefox_firefox", None)
    assert not skip.should_skip("firefox-screenshot-tool", None)


def test_skip_by_title_pattern():
    skip = _make(patterns=[r"\bDM\b"])
    assert skip.should_skip("firefox", "DM with Alice")
    assert not skip.should_skip("firefox", "Documents folder")


def test_no_skip_when_lists_empty():
    skip = _make()
    assert not skip.should_skip("discord", "hello")
    assert not skip.should_skip(None, None)


def test_loads_packaged_default():
    """The shipped default YAML should parse and include at least Discord."""
    skip = MessagingSkipList.from_file()
    assert "discord" in skip.window_classes


def test_packaged_whatsapp_web_title_pattern():
    """The shipped WhatsApp-Web title pattern catches the browser tab but not a
    page merely mentioning WhatsApp."""
    skip = MessagingSkipList.from_file()
    # WhatsApp Web tab (any browser suffix), with/without unread count.
    assert skip.should_skip("firefox_firefox", "WhatsApp — Mozilla Firefox")
    assert skip.should_skip("firefox_firefox", "(3) WhatsApp — Mozilla Firefox")
    assert skip.should_skip("chromium", "WhatsApp - Google Chrome")
    # A page about WhatsApp must NOT match.
    assert not skip.should_skip(
        "firefox_firefox", "WhatsApp adds a feature - TechCrunch — Mozilla Firefox"
    )
    assert not skip.should_skip("firefox_firefox", "How to use WhatsApp — Mozilla Firefox")


@pytest.mark.parametrize(
    "title",
    [
        "WhatsApp Web - Google Chrome",
        "(4) WhatsApp",
        "Discord - Google Chrome",
        "Discord | Friends - Google Chrome",
        "(2) Discord | #general | Some Server — Mozilla Firefox",
        "• Discord | @someone - Google Chrome",
        "Discord | Friends",  # installed as an app: no browser suffix
        "Messenger | Facebook - Google Chrome",
        "(1) Messenger - Google Chrome",
        "Someone | Messenger — Mozilla Firefox",
        "Someone messaged you - Google Chrome",
        "Telegram Web - Google Chrome",
        "Telegram — Mozilla Firefox",
        "Telegram [Inactive] - Google Chrome",
        "1 notification - Google Chrome",
        "3 notifications — Mozilla Firefox",
        "discord.com/channels/@me - Google Chrome",
        "https://web.telegram.org/k/ - Google Chrome",
        "www.messenger.com",
    ],
)
def test_packaged_patterns_catch_web_chats(title):
    assert MessagingSkipList.from_file().should_skip("google-chrome", title)


@pytest.mark.parametrize(
    "title",
    [
        "How to use Discord - Google Chrome",
        "Discord's new feature explained - News - Google Chrome",
        "Discordant notes in music - Google Chrome",
        "The Messenger by Markus Zusak - Google Chrome",
        "Messenger RNA - Biology - Google Chrome",
        "Telegraph history - Google Chrome",
        "The Zimmermann Telegram - History - Google Chrome",
        "Turn off notifications - Help - Google Chrome",
        "notdiscord.com - Google Chrome",
        "discord.community - Google Chrome",
        "Facebook - Google Chrome",
        "Maths lesson 4 - Google Chrome",
        # familymon's own block page (chrome_extension/blocked.js)
        "web.whatsapp.com — blocked during the lesson - Google Chrome",
        "discord.com — blocked during the lesson",
        "web.whatsapp.com — blocked until the to-do list is approved - Google Chrome",
        "discord.com — blocked until the to-do list is approved",
    ],
)
def test_packaged_patterns_leave_other_pages_alone(title):
    assert not MessagingSkipList.from_file().should_skip("google-chrome", title)


def test_telegram_web_a_open_chat_is_a_known_gap():
    """Its title is the chat's name alone. If this ever starts to match, the
    docs that name the gap (docs/concepts.md) have to change too."""
    assert not MessagingSkipList.from_file().should_skip("google-chrome", "Alice - Google Chrome")
