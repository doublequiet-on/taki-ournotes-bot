# L3
# Input: A private Haneoka resource token file and the live visibility endpoint.
# Output: A request-local authenticated fetcher and a memory-only view identity.
# Pos: Data / Sources; see ../L2-2.md.
# Effects: Reads a small local secret and checks Haneoka access over direct HTTPS.

from dataclasses import dataclass, field
from functools import partial
import hashlib

from ..errors import ChartDataError
from ..json_validation import decode_json
from .transport import ORIGIN, authorized_get


@dataclass(frozen=True)
class CatalogAccess:
    key: tuple[int, str, bytes]
    token: str = field(repr=False)

    def fetcher(self):
        return partial(authorized_get, token=self.token, header_retry=True, retry_http_500=True)


def read_token(path):
    with path.open(encoding="ascii") as secret:
        return secret.read(96).strip()


def check_access(token_file):
    token = read_token(token_file)
    raw, _ = authorized_get(f"{ORIGIN}/api/v1/content-visibility", 131_072, 12, token)
    view = decode_json(raw)
    if (not isinstance(view, dict) or type(view.get("version")) is not int
            or not isinstance(view.get("group"), str) or view["group"] in {"", "guest"}):
        raise ChartDataError("Haneoka resource access was not verified")
    return CatalogAccess((view["version"], view["group"], hashlib.sha256(token.encode("ascii")).digest()), token)
