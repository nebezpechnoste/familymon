import pytest

from familymon.analyze.categories import Category
from familymon.categorize.brands import BrandTitleLookup


def _lookup(*pairs: tuple[str, Category]) -> BrandTitleLookup:
    b = BrandTitleLookup()
    for kw, cat in pairs:
        b.add(kw, cat)
    return b


def test_matches_brand_substring_case_insensitive():
    b = _lookup(("youtube", Category.VIDEO))
    hit = b.lookup("24 hours of black screen - YouTube — Mozilla Firefox")
    assert hit == (Category.VIDEO, "youtube")


def test_first_match_wins_in_insertion_order():
    b = _lookup(("youtube", Category.VIDEO), ("reddit", Category.SOCIAL))
    assert b.lookup("Reddit - the front page")[0] is Category.SOCIAL


def test_no_match_returns_none():
    b = _lookup(("youtube", Category.VIDEO))
    assert b.lookup("Some random blog post") is None
    assert b.lookup(None) is None
    assert b.lookup("") is None


def test_packaged_yaml_loads_known_brands():
    b = BrandTitleLookup.from_yaml()
    assert b.lookup("X - YouTube")[0] is Category.VIDEO
    assert b.lookup("r/python - Reddit")[0] is Category.SOCIAL
    assert b.lookup("familymon - GitHub")[0] is Category.CODE


def test_bundled_browser_game_brands_without_domain_in_title():
    """Poki-style titles carry no domain; the bundled brand list must still
    label them games — and school/video brands must keep precedence."""
    from familymon.analyze.categories import Category
    from familymon.categorize.brands import BrandTitleLookup

    b = BrandTitleLookup.from_yaml()
    assert b.lookup("Subway Surfers - Play on Poki")[0] is Category.GAMES
    assert b.lookup("Shell Shockers | Play Now on CrazyGames")[0] is Category.GAMES
    assert b.lookup("Melon Sandbox 🕹️ Online Game | Gameflare.com")[0] is Category.GAMES
    # precedence: earlier sections win on a shared title
    assert b.lookup("Online game - Wikipedia")[0] is Category.SCHOOL
    assert b.lookup("Top 10 online games of 2026 - YouTube")[0] is Category.VIDEO


def test_anime_streaming_title_without_domain_is_video():
    """atlantic.bz titles its pages "Watching <show> — Atlantic"; the magazine's
    "<article> - The Atlantic" must not be mistaken for it."""
    b = BrandTitleLookup.from_yaml()
    assert (
        b.lookup("Watching My Hero Academia S2E12 — Atlantic - Google Chrome")[0] is Category.VIDEO
    )
    assert b.lookup("Watch My Hero Academia (2016) — Atlantic - Google Chrome")[0] is Category.VIDEO
    hit = b.lookup("The Case for Reading - The Atlantic - Google Chrome")
    assert hit is None or hit[0] is not Category.VIDEO


def test_bundled_music_meetings_and_canvas_quizzes():
    b = BrandTitleLookup.from_yaml()
    for title, category in {
        "Some Song Tab by Some Band | Songsterr Tabs with Rhythm": Category.MUSIC,
        "New Project by kid | BandLab": Category.MUSIC,
        "How to use BandLab - YouTube": Category.VIDEO,
        "Meet - abc-defg-hij - Google Chrome": Category.MESSAGING,
        "Google Meet": Category.MESSAGING,
        "Quizzes - Take": Category.SCHOOL,
    }.items():
        assert b.lookup(title)[0] is category, title
    for title in ("Meet - the team", "Nice to meet you", "pre-made-abc"):
        assert b.lookup(title) is None, title


def test_parent_titles_come_first_and_a_broken_file_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("FAMILYMON_CONFIG_DIR", str(tmp_path))
    own = tmp_path / "title_categories.yaml"
    own.write_text(
        "homework: ['re:^week \\d+ ', youtube for school]\nschool: [Tutor Room]\nvideo:\n"
    )
    b = BrandTitleLookup.from_yaml()
    assert b.lookup("Week 9 Maths.pdf") == (Category.HOMEWORK, "re:^week \\d+ ")
    assert b.lookup("My week 9 plan") is None
    assert b.lookup("The TUTOR room")[0] is Category.SCHOOL
    assert b.lookup("YouTube for School")[0] is Category.HOMEWORK
    assert b.lookup("X - YouTube")[0] is Category.VIDEO  # the bundled list still applies
    for bad in ("nonsense: [x]\n", "school: x\n", "- x\n", "school: ['re:(']\n"):
        own.write_text(bad)
        with pytest.raises(ValueError):
            BrandTitleLookup().load_parent(own)
        b = BrandTitleLookup.from_yaml()
        assert b.lookup("x") is None and b.lookup("X - YouTube")[0] is Category.VIDEO
