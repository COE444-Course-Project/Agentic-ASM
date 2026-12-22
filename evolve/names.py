"""Small naming helpers shared by the resource builder and every matcher."""
from functools import lru_cache
import re

ID_WORDS = {"id", "ids", "uuid", "guid", "key", "identifier", "number", "ref"}
MAX_NAME = 300  # splitting is quadratic on long runs of capitals
GENERIC = {"id", "ids", "uuid", "guid", "key", "identifier", "number", "ref", "name", "slug", "code", "value"}
WRAPPER_WORDS = {"response", "request", "dto", "model", "schema", "output", "input", "out", "in", "create",
                 "update", "read", "public", "list", "collection", "result", "body", "payload"}


def singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("sses", "uses", "xes", "ches", "shes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


@lru_cache(maxsize=50_000)
def _split(name: str) -> tuple[str, ...]:
    spaced = re.sub(r"([a-z0-9])([A-Z])|([A-Z]+)([A-Z][a-z])", r"\1\3 \2\4", str(name))
    return tuple(singular(t) for t in re.findall(r"[a-z]+|[0-9]+", spaced.lower()))


def tokens(name: str) -> list[str]:
    return list(_split(str(name)[:MAX_NAME]))


def resource_key(name: str) -> str:
    """'OrderResponse', 'orders' and 'app__models__Order' all become 'order'."""
    parts = tokens(re.split(r"\.|__", str(name))[-1])
    kept = [t for t in parts if t not in WRAPPER_WORDS] or parts
    return "".join(kept)


def is_identifier(name: str) -> bool:
    parts = tokens(name)
    return bool(parts) and parts[-1] in ID_WORDS


def id_target(name: str) -> str:
    """'orderId' -> 'order'. A bare 'id' names nothing, so it returns ''."""
    parts = tokens(name)
    return "".join(parts[:-1]) if parts and parts[-1] in ID_WORDS else ""
