"""Which operations are new in the next version."""
import re

from evolve.spec_index import Operation, SpecIndex

VERSION_SEGMENT = re.compile(r"/v[0-9]+(?:[a-z]+[0-9]*)?(?=/|$)", re.I)


def _signature(operation: Operation) -> tuple[str, str]:
    # Renaming {id} to {orderId} does not create a new endpoint.
    return operation.method, re.sub(r"\{[^{}]*\}", "{}", operation.path).rstrip("/")


def _unversioned(signature: tuple[str, str]) -> tuple[str, str]:
    return signature[0], VERSION_SEGMENT.sub("/", signature[1])


def added_operations(old: SpecIndex, new: SpecIndex) -> list[Operation]:
    """New operations. One that only moved from /v1/ to /v2/ is not new, unless the old one is still there too."""
    before, after = ({_signature(op) for op in index.operations} for index in (old, new))
    moved = {_unversioned(s) for s in before - after}
    return [op for op in new.operations if (s := _signature(op)) not in before and _unversioned(s) not in moved]
