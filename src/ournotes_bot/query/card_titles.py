# L3
# Input: Visible card names, regional activity and gacha records, title keywords.
# Output: Matching card IDs and tentative corrections, never an automatic substitution.
# Pos: Query / Deterministic card title resolution.
# Effects: None.

from collections import defaultdict
from difflib import SequenceMatcher

from ..data import normalize, regional_catalog
from ..domain.regions import CURRENT_REGION
from .info_query import available
from .song_identity import is_three_han_title


def related_titles(catalog):
    """Only join verified member references from this region's visible records."""
    catalog = regional_catalog(catalog)
    server = catalog.metadata.get("catalog_server", CURRENT_REGION.get().catalog)
    if server != CURRENT_REGION.get().catalog:
        return {}
    visible = {card.id for card in catalog.cards if card.catalog.get("server", server) == server}
    result = {}
    for field, resource, links in (
        ("activity", "activities", ("bonus_cards", "reward_cards", "pickup_cards", "featured_cards",
                                    "pt_cards", "exchange_cards")),
        ("gacha", "gachas", ("pickup_cards", "featured_cards")),
    ):
        if not available(catalog, resource):
            continue
        titles = defaultdict(set)
        for record in getattr(catalog, resource):
            ids = {ref.id for link in links for ref in getattr(record, link)
                   if ref.resource_type == 2 and ref.id in visible}
            for name in (record.title, *record.names.values()):
                if name and ids:
                    titles[normalize(name)].update(ids)
        result[field] = titles
    return result


def _near(needle, name):
    if is_three_han_title(needle) and is_three_han_title(name):
        return sum(a != b for a, b in zip(needle, name)) == 1
    if len(needle) < 4 or 2 * min(len(needle), len(name)) < 0.72 * (len(needle) + len(name)):
        return False
    return SequenceMatcher(None, needle, name).ratio() >= (0.75 if len(needle) == 4 else 0.72)


def title_matches(terms, titles, related):
    """Each keyword must match. At most one misspelling may yield a suggestion."""
    confirmed = set(titles)
    tentative = set()
    for field, value in dict.fromkeys(terms):
        word = normalize(value)
        if not word:
            raise ValueError("请提供卡名或卡名片段。")
        found = set()
        near = set()
        if field in (None, "title"):
            exact = {key for key, names in titles.items() if word in names}
            for key, names in titles.items():
                if key in exact or (not exact and any(word in name for name in names)):
                    found.add(key)
                elif not any(word in name for name in names) and any(_near(word, name) for name in names):
                    near.add(key)
        if field in ("activity", "gacha") or (field is None and not found):
            sources = (related[field],) if field else related.values()
            for source in sources:
                if word in source:
                    found.update(source[word])
                else:
                    for name, ids in source.items():
                        if word in name:
                            found.update(ids)
        tentative = (tentative & found) | (confirmed & near)
        confirmed &= found
    return tuple(sorted(confirmed)), tuple(sorted(tentative - confirmed))
