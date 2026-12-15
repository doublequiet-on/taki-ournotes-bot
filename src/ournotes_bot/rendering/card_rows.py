"""Row identity and order shared by the image and its text/candidate reply."""
from collections import defaultdict
from dataclasses import dataclass

from ..data import SupportCard, character_identity, normalize

_RARITY = {4: 0, 20: 1, 10: 1, 3: 2, 2: 3}


@dataclass(frozen=True)
class CardGroup:
    band: int
    people: tuple
    cards: tuple


def _order(person):
    order = person.get("order")
    return person.get("band") or 999, order if order is not None else 999, person["id"]


def _party(card):
    people = {p["id"]: p for p in card.catalog.get("people", ())}
    # Group on the complete ID set even if the public dictionary has not
    # supplied a particular character's name or portrait yet.
    ids = card.catalog.get("character_ids") or tuple(people)
    if ids:
        cast = [people.get(i) or {"id": i, "name": {"zh": f"#{i}"}} for i in ids]
        return tuple(sorted(cast, key=lambda p: (p.get("band") or 999, p["id"])))
    names = getattr(card, "characters", ()) or (card.character,)
    return tuple({"id": 0, "name": {"zh": name}} for name in sorted(set(names)))


def _identity(person):
    return person["id"], "" if person["id"] else normalize(character_identity(person["name"]["zh"]))


def rows(cards, *, characters=(), bands=()):
    selected = {normalize(character_identity(s)) for s in characters}
    wanted = {normalize(s) for s in bands}
    index = defaultdict(list)
    people = {}
    for card in cards:
        party = _party(card)
        if isinstance(card, SupportCard):
            groups = (party,)
        else:
            # Member cards belong to a player. A support card always keeps
            # the full cast even when a query requested only one of them.
            by_name = tuple(p for p in party if selected.intersection(
                normalize(character_identity(n)) for n in p.get("name", {}).values() if n))
            ids = {i for i, name in zip(card.catalog.get("band_ids", ()), card.catalog.get("bands", ()))
                   if normalize(name) in wanted}
            by_band = tuple(p for p in party if p.get("band") in ids)
            groups = ((p,) for p in (by_name or by_band or party))
        for group in groups:
            key = tuple(map(_identity, group))
            people.setdefault(key, group)
            index[key].append(card)

    def sort_key(key):
        party = people[key]
        bands = {p.get("band") or 999 for p in party}
        band = -1 if len(bands) > 1 else next(iter(bands))
        return band, len(party) == 1, sorted(map(_order, party)), key

    def sort_card(card):
        return _RARITY.get(card.rarity, 9), card.card_type, card.id

    return tuple(CardGroup(sort_key(k)[0], people[k], tuple(sorted(index[k], key=sort_card)))
                 for k in sorted(index, key=sort_key))
