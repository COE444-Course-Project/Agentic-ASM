"""Which operations are new in the next version."""
import re

from evolve.spec_index import Operation, SpecIndex


def _signature(operation: Operation) -> tuple[str, str]:
    # Renaming {id} to {orderId} does not create a new endpoint.
    return operation.method, re.sub(r"\{[^{}]*\}", "{}", operation.path).rstrip("/")


def added_operations(old: SpecIndex, new: SpecIndex) -> list[Operation]:
    known = {_signature(op) for op in old.operations}
    return [op for op in new.operations if _signature(op) not in known]
