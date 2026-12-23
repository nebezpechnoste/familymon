"""Brand-substring → Category lookup for browser window titles.

A stopgap until real URL extraction (DNS log + AT-SPI URL bar) lands in a later
phase. Browser titles usually carry the site brand even when they don't carry
the domain.
"""

import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Self

import yaml

from familymon.analyze.categories import Category

logger = logging.getLogger(__name__)

_REGEX_PREFIX = "re:"
# A page chooses its own title; no pattern gets to chew on an endless one.
_REGEX_TITLE_CHARS = 500


def _matcher(entry: str) -> tuple[str, Callable[[str], bool]] | None:
    """(what to show as evidence, does this title match). None for an empty
    entry; ValueError for a broken pattern."""
    if entry.startswith(_REGEX_PREFIX):  # not stripped: a space can be part of it
        pattern = entry.removeprefix(_REGEX_PREFIX)
        if not pattern:
            return None
        try:
            compiled = re.compile(pattern, re.IGNORECASE)
        except re.error as e:
            raise ValueError(f"{entry!r} is not a valid pattern: {e}") from None
        return entry, lambda title: compiled.search(title[:_REGEX_TITLE_CHARS]) is not None
    brand = entry.strip().lower()
    return (brand, lambda title: brand in title.lower()) if brand else None


class BrandTitleLookup:
    def __init__(self) -> None:
        # Ordered (evidence, matcher, category); first match wins.
        self._brands: list[tuple[str, Callable[[str], bool], Category]] = []
        # The parent's own (title_categories.yaml); asked before _brands.
        self._parent: list[tuple[str, Callable[[str], bool], Category]] = []

    def __len__(self) -> int:
        return len(self._brands) + len(self._parent)

    def add(self, brand: str, category: Category) -> None:
        if m := _matcher(brand):
            self._brands.append((*m, category))

    def load_parent(self, path: Path) -> None:
        """title_categories.yaml: category -> list of texts. Anything wrong is
        a ValueError, and then none of the file is used."""
        raw = yaml.safe_load(path.read_text()) or {}
        if not isinstance(raw, dict):
            raise ValueError(f"{path.name} must be a mapping of category -> titles")
        entries = []
        for cat_name, titles in raw.items():
            category = Category(cat_name)
            if titles is None:
                continue
            if not isinstance(titles, list):
                raise ValueError(f"{path.name}: {cat_name} must be a list of titles")
            entries += [(*m, category) for t in titles if (m := _matcher(str(t)))]
        self._parent = entries

    def lookup(self, title: str | None) -> tuple[Category, str] | None:
        if not title:
            return None
        for evidence, matches, category in (*self._parent, *self._brands):
            if matches(title):
                return category, evidence
        return None

    @classmethod
    def from_yaml(cls, path: Path | None = None) -> Self:
        """title_brands.yaml plus the parent's title_categories.yaml; with a
        `path`, that brand file alone. A broken parent file is logged and
        skipped: the bundled brands still apply."""
        # Resolved at call time so /etc/familymon and FAMILYMON_CONFIG_DIR
        # overrides are honored (see familymon.config.config_file).
        from familymon.config import config_file

        brand_file = path or config_file("title_brands.yaml")
        raw = yaml.safe_load(brand_file.read_text()) or {}
        lookup = cls()
        for cat_name, brands in raw.items():
            try:
                cat = Category(cat_name)
            except ValueError:
                continue
            for b in brands or []:
                lookup.add(b, cat)
        if path is None:
            own = config_file("title_categories.yaml")
            try:
                lookup.load_parent(own)
            except (OSError, ValueError, yaml.YAMLError) as e:
                logger.warning("ignoring %s: %s", own, e)
        return lookup
