# L3
# Input: Server, card collection and private Haneoka token file.
# Output: Card index rows absent from the anonymous view of the same release.
# Pos: Data / Sources; see ../L2-2.md.
# Effects: Bounded Haneoka GETs and one local credential read per query.

from ..errors import ChartDataError
from ..json_validation import decode_json
from .identity import RESOURCE_SERVERS, check_headers, release_identity
from .transport import ORIGIN, public_get, public_http_scope, restricted_card_response

_CARD_IDS = {"cards": "cardId", "support-cards": "supportCardId"}
_INDEX_BYTES = 8_000_000
_TIMEOUT = 12


class CardAccessDenied(ChartDataError):
    """Haneoka rejected the configured credential or its access."""


def _index(raw, id_field):
    rows = decode_json(raw)
    if not isinstance(rows, dict):
        raise ChartDataError("Invalid Haneoka card index")
    for key, row in rows.items():
        identity = row.get(id_field) if isinstance(row, dict) else None
        if type(identity) is not int or identity < 1 or str(identity) != key:
            raise ChartDataError("Invalid Haneoka card identity")
    return rows


@public_http_scope()
def read_restricted_cards(server, resource, token_file):
    if server not in RESOURCE_SERVERS or resource not in _CARD_IDS:
        raise ChartDataError("Invalid Haneoka card collection")
    with token_file.open(encoding="ascii") as secret:
        token = secret.read(96).strip()
    base = f"{ORIGIN}/api/v1/servers/{server}"
    raw, headers = public_get(f"{base}/release?projection=identity", 16_384, _TIMEOUT)
    identity = release_identity(decode_json(raw), server)
    check_headers(headers, identity)
    url = f"{base}/{resource}?release={identity['releaseId']}"

    status, raw, headers = restricted_card_response(url, _INDEX_BYTES, _TIMEOUT, token)
    if status in (401, 403):
        raise CardAccessDenied(f"Haneoka HTTP {status}")
    if status != 200:
        raise ChartDataError(f"Haneoka HTTP {status}")
    check_headers(headers, identity)
    authorized = _index(raw, _CARD_IDS[resource])

    raw, headers = public_get(url, _INDEX_BYTES, _TIMEOUT)
    check_headers(headers, identity)
    public = _index(raw, _CARD_IDS[resource])
    if not public.keys() <= authorized.keys():
        raise ChartDataError("Haneoka card views disagree on public cards")
    return tuple(row for key, row in authorized.items() if key not in public)
