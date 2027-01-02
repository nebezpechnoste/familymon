"""Heuristic-only classifier.

Pre-LLM signal layer: cheap, fast, fully local. The cost story depends on this
resolving the majority of captures so the VLM only sees the ambiguous ones.

Per capture we look at ALL visible windows (not just the focused one) and pick
the highest-priority category among them. A window that another window above
it covers completely is not visible (see `covered`). That closes the messaging-skip
loophole at the classification level: a focused chat window can't mask a
visible game or video, because games/video outrank a messaging overlay in the
priority order. This is the "priority" model — exactly one category per
capture, no schema change.

  PLANNED UPGRADE — hybrid: keep this priority-chosen *primary* category but
  also record the full *set* of categories present per capture (multi-label),
  for lossless multi-activity records and overlap-aware stats ("a game was on
  screen for N of M school-hour minutes" independent of focus). That needs a
  schema addition (a capture_id->category side table or JSON array). Tracked in
  task #18 / see README.

Per-window signal sources:
  1. App lookup (.desktop scan) — native app identity, highest confidence.
  2. Browser windows: the lesson-block page (a successful block, plain
     browsing) -> domain-in-title (most specific) -> brand-in-title (stopgap
     until real URL extraction) -> generic BROWSING_OTHER.

Captures suppressed for session reasons (locked / backgrounded) classify as
IDLE rather than polluting UNKNOWN.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from familymon.analyze.categories import Category
from familymon.analyze.schema import Classification
from familymon.categorize.apps import AppCategoryLookup
from familymon.categorize.brands import BrandTitleLookup
from familymon.categorize.domains import DomainCategoryLookup

# Browser WM_CLASSes (snap or otherwise). For these we try domain/brand title
# extraction before falling back to generic browsing.
_BROWSER_CLASSES = frozenset(
    {
        "firefox",
        "firefox-esr",
        "chromium",
        "chromium-browser",
        "google-chrome",
        "chrome",
        "brave",
        "brave-browser",
        "vivaldi",
        "vivaldi-stable",
        "opera",
        "librewolf",
        "zen",
    }
)

# Most monitoring-salient first. When several category-bearing windows are
# visible, the lowest index wins. Leisure/distraction (games, video, social)
# surfaces above productive work and above a messaging overlay.
_PRIORITY: tuple[Category, ...] = (
    Category.GAMES,
    Category.VIDEO,
    Category.SOCIAL,
    Category.SCHOOL,
    Category.HOMEWORK,
    Category.CODE,
    Category.PRODUCTIVITY,
    Category.MESSAGING,
    Category.MUSIC,  # below messaging: a tab editor behind a chat must not hide it
    Category.BROWSING_OTHER,
    Category.IDLE,
    Category.UNKNOWN,
)
_PRIORITY_INDEX = {c: i for i, c in enumerate(_PRIORITY)}

# All that a window kept off the taskbar can cover (see `covered`).
_WORK = frozenset({Category.SCHOOL, Category.HOMEWORK, Category.CODE, Category.PRODUCTIVITY})

_SESSION_IDLE_REASONS = frozenset({"session_locked", "session_inactive"})

# The title the lesson-block extension gives its page
# (familymon/chrome_extension/blocked.js): "<host> — blocked during the lesson",
# and so on.
# The kid was stopped, so the capture is plain browsing, not the messaging or
# game site the title names; before this rule every successful block showed up
# as a lesson-time conflict. Anchored on the host so a page merely mentioning
# the phrase does not match.
LESSON_BLOCK_TITLE_RE = re.compile(
    r"^\S+ \u2014 blocked(?: during the lesson| until the to-do list is approved"
    r"|, no (?:games|YouTube) today)\b"
)

_DOMAIN_IN_TITLE_RE = re.compile(
    r"\b([a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class WindowView:
    """Minimal per-window data the classifier needs. Decoupled from SQLAlchemy
    rows so tests don't need a DB."""

    wm_class: str | None = None
    title: str | None = None
    active: bool = False
    minimized: bool = False
    on_current_desktop: bool = True
    # Frame geometry (logical pixels) and KWin stacking position (0 = bottom).
    # Unknown (0 size or stack None, as on rows from before they were
    # recorded): the window is never treated as covered and covers nothing.
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0
    stack: int | None = None
    # Kept off the taskbar and the pager, as overlays are (capture/backend.py).
    unlisted: bool = False
    # The parent called its program fine, so a game's name does not make it one.
    no_game: bool = False

    @property
    def hidden(self) -> bool:
        """Not on screen: minimized, or on another virtual desktop/activity."""
        return self.minimized or not self.on_current_desktop

    @property
    def placed(self) -> bool:
        """Geometry and stacking position are both known."""
        return self.stack is not None and self.width > 0 and self.height > 0

    def contains(self, other: WindowView) -> bool:
        """This frame covers all of `other`'s (a pixel of slack for rounding)."""
        slack = 1.0
        return (
            self.x <= other.x + slack
            and self.y <= other.y + slack
            and self.x + self.width >= other.x + other.width - slack
            and self.y + self.height >= other.y + other.height - slack
        )


def covered(
    windows: list[WindowView], is_work: Callable[[WindowView], bool] = lambda w: False
) -> set[int]:
    """Indexes of windows another on-screen window above them covers entirely,
    so none of their pixels are on screen. The active window never counts as
    covered: it is what the user is looking at.

    A window kept off the taskbar may be a see-through overlay across the whole
    screen, and any user can set that up. So it covers work and nothing
    else: whichever it is, it never makes a capture look better."""
    shown = [w for w in windows if not w.hidden and w.placed]
    out: set[int] = set()
    for i, w in enumerate(windows):
        below = w.stack
        if w.active or w.hidden or not w.placed or below is None:
            continue
        above = [v for v in shown if v.stack is not None and v.stack > below and v.contains(w)]
        if any(not v.unlisted for v in above) or (above and is_work(w)):
            out.add(i)
    return out


@dataclass(frozen=True)
class _WindowVerdict:
    category: Category
    confidence: float
    evidence: str
    source: str  # "heuristic" | "domain"


def looks_like_browser(wm_class: str | None) -> bool:
    """Is this WM_CLASS a web browser? (Also used by the PlayTime charge-back
    reconciler to find game time that timekpr can't see inside a browser.)"""
    if not wm_class:
        return False
    normalized = wm_class.strip().lower()
    return any(c in _BROWSER_CLASSES for c in (normalized, *normalized.split("_")))


_looks_like_browser = looks_like_browser


def _domain_candidates_from_title(title: str | None) -> list[str]:
    if not title:
        return []
    return [m.group(1).lower() for m in _DOMAIN_IN_TITLE_RE.finditer(title)]


class HeuristicClassifier:
    def __init__(
        self,
        apps: AppCategoryLookup,
        domains: DomainCategoryLookup,
        brands: BrandTitleLookup,
    ) -> None:
        self._apps = apps
        self._domains = domains
        self._brands = brands

    def _classify_window(self, w: WindowView) -> _WindowVerdict | None:
        if w.hidden:
            return None

        if _looks_like_browser(w.wm_class):
            if w.title and LESSON_BLOCK_TITLE_RE.match(w.title):
                return _WindowVerdict(
                    Category.BROWSING_OTHER, 0.9, "lesson block page", "heuristic"
                )
            for candidate in _domain_candidates_from_title(w.title):
                cat = self._domains.lookup(candidate)
                if cat is not None:
                    return _WindowVerdict(cat, 0.7, f"domain={candidate}", "domain")
            brand = self._brands.lookup(w.title)
            if brand is not None:
                cat, keyword = brand
                return _WindowVerdict(cat, 0.6, f"brand={keyword!r}", "heuristic")
            return _WindowVerdict(
                Category.BROWSING_OTHER, 0.5, f"browser={w.wm_class!r}", "heuristic"
            )

        cat = self._apps.lookup(w.wm_class)
        if cat is not None and not (w.no_game and cat is Category.GAMES):
            return _WindowVerdict(cat, 0.85, f"app={w.wm_class!r}", "heuristic")
        return None

    def _is_work(self, w: WindowView) -> bool:
        verdict = self._classify_window(w)
        return verdict is not None and verdict.category in _WORK

    def classify(
        self,
        capture_id: int,
        windows: list[WindowView],
        *,
        suppressed_reason: str | None = None,
        game_running: bool = False,
    ) -> Classification:
        # A locked / backgrounded session is idle time, not "unknown".
        if suppressed_reason in _SESSION_IDLE_REASONS:
            return Classification(
                capture_id=capture_id,
                category=Category.IDLE,
                confidence=0.9,
                evidence_text=f"session {suppressed_reason}",
                source="heuristic",
                present_categories=[Category.IDLE],
            )

        # A window fully behind another (a maximized app behind a maximized
        # browser) has no pixel on screen, so it says nothing about what is
        # being looked at. An installed game is still caught by `game_running`.
        hidden_behind = covered(windows, self._is_work)
        on_screen = [w for i, w in enumerate(windows) if i not in hidden_behind]
        verdicts = [v for v in (self._classify_window(w) for w in on_screen) if v is not None]
        # Trusted game detection (an installed game's process owns a window) is
        # authoritative — inject a GAMES verdict so it wins on priority, even if
        # the game's window isn't in our .desktop scan.
        if game_running:
            verdicts.append(
                _WindowVerdict(Category.GAMES, 0.95, "installed game process", "game_process")
            )
        if not verdicts:
            return Classification(
                capture_id=capture_id,
                category=Category.UNKNOWN,
                confidence=0.1,
                evidence_text="no signal from any visible window",
                source="heuristic",
                present_categories=[Category.UNKNOWN],
            )

        # Highest priority (lowest index); ties broken by higher confidence.
        best = min(verdicts, key=lambda v: (_PRIORITY_INDEX[v.category], -v.confidence))
        # All distinct categories present, priority-ordered (present[0] == best).
        present = sorted({v.category for v in verdicts}, key=lambda c: _PRIORITY_INDEX[c])
        n_visible = sum(1 for w in on_screen if not w.hidden)
        plural = "s" if n_visible != 1 else ""
        return Classification(
            capture_id=capture_id,
            category=best.category,
            confidence=best.confidence,
            evidence_text=f"{best.evidence} (of {n_visible} visible window{plural})",
            source=best.source,  # type: ignore[arg-type]
            present_categories=present,
        )
