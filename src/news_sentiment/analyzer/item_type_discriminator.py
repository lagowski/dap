"""Classify a news item URL into a broad content type bucket."""

from __future__ import annotations

import re
from enum import Enum


class ItemType(Enum):
    BUSINESS_ANNOUNCEMENT = "business_announcement"
    GENERAL_NEWS = "general_news"
    OPINION = "opinion"
    UNKNOWN = "unknown"


# Ceiling: the highest promotion tier a match in this bucket may reach.
_TYPE_CEILING: dict[ItemType, str] = {
    ItemType.BUSINESS_ANNOUNCEMENT: "MEDIUM",
    ItemType.GENERAL_NEWS: "LOW",
    ItemType.OPINION: "LOW",
    ItemType.UNKNOWN: "NONE",
}

# Re-promotion: four signal classes that unlock a second promotion attempt
# for BUSINESS_ANNOUNCEMENT items.
_BUSINESS_REPROMOTION_PATTERN: re.Pattern[str] = re.compile(
    r"(?:earnings|quarterly|annual.?report|press.?release)",
    re.IGNORECASE,
)

_URL_HEURISTICS: list[tuple[re.Pattern[str], ItemType]] = [
    (
        re.compile(
            r"/(?:"
            r"business"
            r"|tech"
            r"|markets"
            r"|companies"
            r"|startups"
            r"|industry"
            r"|innovation"
            r"|products"
            r"|investor-relations"
            r"|ir"
            r"|financial-results"
            r")/",
            re.IGNORECASE,
        ),
        ItemType.BUSINESS_ANNOUNCEMENT,
    ),
    (
        re.compile(r"/(?:opinion|editorial|commentary|letters)/", re.IGNORECASE),
        ItemType.OPINION,
    ),
]


def classify_item_type_from_url(url: str) -> ItemType:
    """Return the :class:`ItemType` that best matches *url*.

    Iterates through ``_URL_HEURISTICS`` in order and returns the first match.
    Falls back to :attr:`ItemType.UNKNOWN` when no pattern matches.
    """
    for pattern, item_type in _URL_HEURISTICS:
        if pattern.search(url):
            return item_type
    return ItemType.UNKNOWN
