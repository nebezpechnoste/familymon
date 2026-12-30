from dataclasses import replace

import pytest

from familymon.analyze.categories import Category
from familymon.analyze.heuristics import HeuristicClassifier, WindowView
from familymon.categorize.apps import AppCategoryLookup
from familymon.categorize.brands import BrandTitleLookup
from familymon.categorize.domains import DomainCategoryLookup


def _classifier(
    apps_map: dict[str, Category] | None = None,
    domains_map: dict[str, Category] | None = None,
    brands: list[tuple[str, Category]] | None = None,
) -> HeuristicClassifier:
    a = AppCategoryLookup()
    for k, v in (apps_map or {}).items():
        a.add(k, v)
    d = DomainCategoryLookup()
    for k, v in (domains_map or {}).items():
        d.add(k, v)
    b = BrandTitleLookup()
    for kw, cat in brands or []:
        b.add(kw, cat)
    return HeuristicClassifier(a, d, b)


def _win(wm_class=None, title=None, active=False, minimized=False):
    return WindowView(wm_class=wm_class, title=title, active=active, minimized=minimized)


def test_single_native_app():
    c = _classifier(apps_map={"telegram-desktop": Category.MESSAGING})
    cls = c.classify(1, [_win("telegram-desktop_telegram-desktop", "chat", active=True)])
    assert cls.category is Category.MESSAGING
    assert cls.confidence >= 0.8


def test_browser_domain_in_title_beats_brand():
    c = _classifier(
        domains_map={"youtube.com": Category.VIDEO},
        brands=[("youtube", Category.VIDEO)],
    )
    cls = c.classify(
        1, [_win("firefox_firefox", "vid - youtube.com - Mozilla Firefox", active=True)]
    )
    assert cls.category is Category.VIDEO
    assert cls.source == "domain"


def test_browser_brand_in_title_when_no_domain():
    c = _classifier(brands=[("youtube", Category.VIDEO)])
    cls = c.classify(1, [_win("firefox_firefox", "Cat videos - YouTube", active=True)])
    assert cls.category is Category.VIDEO
    assert cls.source == "heuristic"
    assert "brand=" in cls.evidence_text


def test_browser_plain_is_browsing_other():
    c = _classifier()
    cls = c.classify(1, [_win("firefox_firefox", "Some Blog", active=True)])
    assert cls.category is Category.BROWSING_OTHER


def test_loophole_messaging_focus_does_not_mask_visible_game():
    """The whole point of B: chat focused, game visible but unfocused -> games."""
    c = _classifier(apps_map={"telegram-desktop": Category.MESSAGING, "minetest": Category.GAMES})
    windows = [
        _win("telegram-desktop_telegram-desktop", "chat", active=True),
        _win("minetest", "Minetest", active=False),
    ]
    cls = c.classify(1, windows)
    assert cls.category is Category.GAMES
    # present_categories lists all present, priority-ordered, primary first.
    assert cls.present_categories == [Category.GAMES, Category.MESSAGING]


def test_present_categories_single_window():
    c = _classifier(apps_map={"minetest": Category.GAMES})
    cls = c.classify(1, [_win("minetest", "Minetest", active=True)])
    assert cls.present_categories == [Category.GAMES]


def test_present_categories_idle_when_suppressed():
    c = _classifier()
    cls = c.classify(1, [_win(None, None)], suppressed_reason="session_locked")
    assert cls.category is Category.IDLE
    assert cls.present_categories == [Category.IDLE]


def test_game_running_classifies_as_games_even_when_window_unmapped():
    """Trusted game detection is authoritative: classifies GAMES even if the
    game's window isn't in our .desktop scan."""
    c = _classifier()
    cls = c.classify(1, [_win("some-unmapped-game", "Game", active=True)], game_running=True)
    assert cls.category is Category.GAMES
    assert cls.source == "game_process"
    assert Category.GAMES in cls.present_categories


def test_game_running_with_foreground_video_still_games_but_video_present():
    c = _classifier(brands=[("youtube", Category.VIDEO)])
    cls = c.classify(
        1, [_win("firefox_firefox", "Movie - YouTube", active=True)], game_running=True
    )
    assert cls.category is Category.GAMES
    assert Category.VIDEO in cls.present_categories


def test_video_outranks_messaging():
    c = _classifier(
        apps_map={"telegram-desktop": Category.MESSAGING},
        brands=[("youtube", Category.VIDEO)],
    )
    windows = [
        _win("telegram-desktop_telegram-desktop", "chat", active=True),
        _win("firefox_firefox", "Movie - YouTube", active=False),
    ]
    assert c.classify(1, windows).category is Category.VIDEO


def test_school_outranks_messaging_but_not_games():
    c = _classifier(
        apps_map={
            "telegram-desktop": Category.MESSAGING,
            "minetest": Category.GAMES,
        },
        brands=[("wikipedia", Category.SCHOOL)],
    )
    # school + messaging -> school
    win_school = [
        _win("telegram-desktop_telegram-desktop", "chat", active=True),
        _win("firefox_firefox", "Photosynthesis - Wikipedia", active=False),
    ]
    assert c.classify(1, win_school).category is Category.SCHOOL
    # school + game -> games (parent wants the game surfaced during schoolwork)
    win_game = [
        _win("firefox_firefox", "Photosynthesis - Wikipedia", active=True),
        _win("minetest", "Minetest", active=False),
    ]
    assert c.classify(1, win_game).category is Category.GAMES


def test_minimized_window_does_not_contribute():
    c = _classifier(apps_map={"telegram-desktop": Category.MESSAGING, "minetest": Category.GAMES})
    windows = [
        _win("telegram-desktop_telegram-desktop", "chat", active=True),
        _win("minetest", "Minetest", active=False, minimized=True),  # minimized
    ]
    # The minimized game must not surface; only messaging is visible.
    assert c.classify(1, windows).category is Category.MESSAGING


def test_suppressed_session_classifies_as_idle():
    c = _classifier()
    cls = c.classify(1, [_win(None, None)], suppressed_reason="session_locked")
    assert cls.category is Category.IDLE
    cls2 = c.classify(
        1, [_win("firefox_firefox", "x", active=True)], suppressed_reason="session_inactive"
    )
    assert cls2.category is Category.IDLE


def test_messaging_skip_reason_is_not_idle():
    """A messaging_app screenshot-skip is NOT a session-idle reason — the tick
    still classifies normally (and a visible game would surface)."""
    c = _classifier(apps_map={"telegram-desktop": Category.MESSAGING})
    cls = c.classify(
        1,
        [_win("telegram-desktop_telegram-desktop", "chat", active=True)],
        suppressed_reason="messaging_app",
    )
    assert cls.category is Category.MESSAGING


def test_no_signal_is_unknown():
    c = _classifier()
    cls = c.classify(1, [_win("some-unknown-app", "x", active=True)])
    assert cls.category is Category.UNKNOWN
    assert cls.confidence < 0.5


def test_empty_window_list_is_unknown():
    c = _classifier()
    assert c.classify(1, []).category is Category.UNKNOWN


def test_schedule_group_code_in_title_classifies_as_school():
    """The LMS titles its course pages with the school's group code and nothing
    else identifiable ("10L CYCLE TEST AC-26/27 - Google Chrome"). With the
    imported schedule's codes added as school brands, it's school, not
    browsing_other."""
    c = _classifier(brands=[("10L CYCLE TEST AC-26/27", Category.SCHOOL)])
    cls = c.classify(
        1, [_win("google-chrome", "10L CYCLE TEST AC-26/27 - Google Chrome", active=True)]
    )
    assert cls.category is Category.SCHOOL


def test_window_on_another_virtual_desktop_does_not_contribute():
    """Parked on another desktop or activity = not on screen, like minimized."""
    c = _classifier(apps_map={"telegram-desktop": Category.MESSAGING, "minetest": Category.GAMES})
    windows = [
        _win("telegram-desktop_telegram-desktop", "chat", active=True),
        WindowView(wm_class="minetest", title="Minetest", on_current_desktop=False),
    ]
    cls = c.classify(1, windows)
    assert cls.category is Category.MESSAGING
    assert cls.present_categories == [Category.MESSAGING]
    assert "of 1 visible window)" in cls.evidence_text


def test_lesson_block_page_is_plain_browsing():
    """The lesson-block extension names the blocked site in its page title.
    That capture is a successful block, not a distraction: neither the domain
    nor the brand in the title may file it under messaging."""
    c = _classifier(
        domains_map={"discord.com": Category.MESSAGING, "web.whatsapp.com": Category.MESSAGING},
        brands=[("discord", Category.MESSAGING), ("whatsapp", Category.MESSAGING)],
    )
    for title in (
        "discord.com — blocked during the lesson - Google Chrome",
        "web.whatsapp.com — blocked during the lesson - Google Chrome",
        "poki.com — blocked, no games today - Google Chrome",
    ):
        cls = c.classify(1, [_win("google-chrome", title, active=True)])
        assert cls.category is Category.BROWSING_OTHER, title
        assert "lesson block page" in cls.evidence_text
    # A page that merely contains the phrase is classified as usual.
    cls = c.classify(1, [_win("google-chrome", "Discord | why — blocked during the lesson?")])
    assert cls.category is Category.MESSAGING


def test_lesson_block_title_matches_the_extension():
    """The rule and the extension's `document.title` must not drift apart."""
    from pathlib import Path

    from familymon.analyze.heuristics import LESSON_BLOCK_TITLE_RE

    js = (Path(__file__).resolve().parents[1] / "familymon/chrome_extension/blocked.js").read_text()
    assert "`${host} — blocked during the lesson`" in js
    assert LESSON_BLOCK_TITLE_RE.match("example.com — blocked during the lesson")
    assert "`${host} — blocked until the to-do list is approved`" in js
    assert LESSON_BLOCK_TITLE_RE.match("poki.com — blocked until the to-do list is approved")


# ---- windows covered by another window ------------------------------------------


def _placed(wm_class, title=None, *, stack, x=0, y=0, w=2560, h=1440, active=False):
    return WindowView(
        wm_class=wm_class, title=title, active=active, x=x, y=y, width=w, height=h, stack=stack
    )


def _chat_over_maximized_ide():
    return _classifier(
        apps_map={"com.example.ide": Category.CODE},
        domains_map={"web.whatsapp.com": Category.MESSAGING},
        brands=[("whatsapp", Category.MESSAGING)],
    )


def test_maximized_app_fully_behind_the_active_browser_is_not_on_screen():
    c = _chat_over_maximized_ide()
    cls = c.classify(
        1,
        [
            _placed("google-chrome", "WhatsApp - Google Chrome", stack=5, active=True),
            _placed("com.example.ide", "editor", stack=2),
        ],
    )
    assert cls.category is Category.MESSAGING
    assert cls.present_categories == [Category.MESSAGING]
    assert "(of 1 visible window)" in cls.evidence_text


def test_partly_visible_or_unplaced_windows_still_count():
    c = _chat_over_maximized_ide()
    front = _placed("google-chrome", "WhatsApp - Google Chrome", stack=5, w=1280, active=True)
    # Half the IDE shows beside a half-width browser.
    beside = c.classify(1, [front, _placed("com.example.ide", "editor", stack=2)])
    assert beside.category is Category.CODE
    # The IDE is above the browser: not covered.
    above = _placed("google-chrome", "WhatsApp - Google Chrome", stack=1, active=True)
    assert c.classify(1, [above, _placed("com.example.ide", stack=2)]).category is Category.CODE
    # Rows from before stacking was recorded keep the old meaning.
    old = [_win("google-chrome", "WhatsApp - Google Chrome", active=True), _win("com.example.ide")]
    assert c.classify(1, old).category is Category.CODE
    # A minimized window covers nothing.
    hidden_front = WindowView(
        wm_class="google-chrome", minimized=True, x=0, y=0, width=2560, height=1440, stack=9
    )
    under = [
        _win("com.example.ide", active=True),
        hidden_front,
        _placed("com.example.ide", stack=1),
    ]
    assert c.classify(1, under).category is Category.CODE


@pytest.mark.parametrize("active", [True, False])
@pytest.mark.parametrize("wm_class", ["overlay", "google-chrome"])
def test_a_window_kept_off_the_taskbar_covers_only_work(wm_class, active):
    """It may be opaque or see-through, and its class is anything the child
    likes: neither may make the capture look better."""
    c = _chat_over_maximized_ide()
    over = replace(_placed(wm_class, "", stack=9, active=active), unlisted=True)
    chat = _placed("google-chrome", "WhatsApp - Google Chrome", stack=2)
    ide = _placed("com.example.ide", "editor", stack=2)
    assert c.classify(1, [over, chat]).category is Category.MESSAGING
    assert c.classify(1, [over, ide]).category is not Category.CODE
    page = _placed("firefox", "a site nobody knows", stack=2)
    assert Category.BROWSING_OTHER in c.classify(1, [over, page]).present_categories
    # An ordinary window covers both.
    over = replace(over, unlisted=False)
    assert c.classify(1, [over, chat]).category is not Category.MESSAGING


def test_a_chat_kept_off_the_taskbar_does_not_become_work():
    front = _placed("google-chrome", "WhatsApp - Google Chrome", stack=5, active=True)
    ide = _placed("com.example.ide", "editor", stack=2)
    cls = _chat_over_maximized_ide().classify(1, [replace(front, unlisted=True), ide])
    assert cls.category is Category.MESSAGING


def test_active_window_is_never_covered_and_games_still_win():
    c = _chat_over_maximized_ide()
    # An always-on-top window over the active one does not hide what the
    # user is working in.
    cls = c.classify(
        1,
        [
            _placed("com.example.ide", stack=1, active=True),
            _placed("google-chrome", "WhatsApp - Google Chrome", stack=4),
        ],
    )
    assert cls.category is Category.CODE
    # A game process behind the browser is still a game.
    behind = c.classify(
        1,
        [
            _placed("google-chrome", "WhatsApp - Google Chrome", stack=5, active=True),
            _placed("steam_app_1", "game", stack=1),
        ],
        game_running=True,
    )
    assert behind.category is Category.GAMES


def test_every_category_has_a_priority():
    """One left out would turn its captures into `unknown` with an error."""
    from familymon.analyze.heuristics import _PRIORITY

    assert sorted(_PRIORITY) == sorted(Category)


def test_music_never_hides_a_chat_or_a_video():
    c = _classifier(
        brands=[
            ("whatsapp", Category.MESSAGING),
            ("songsterr", Category.MUSIC),
            ("youtube", Category.VIDEO),
        ]
    )
    music = _win("google-chrome", "Some Tab | Songsterr", active=True)
    assert c.classify(1, [music]).category is Category.MUSIC
    for title, expected in (("WhatsApp", Category.MESSAGING), ("X - YouTube", Category.VIDEO)):
        r = c.classify(1, [music, _win("google-chrome", title)])
        assert r.category is expected and Category.MUSIC in r.present_categories
