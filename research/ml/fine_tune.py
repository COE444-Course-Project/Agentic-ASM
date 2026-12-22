"""Train the text model itself to put a field close to the resource it points to.

Each step shows the model a batch of fields. For every field it must pick the right resource out of all resources in
the batch, including the wrong ones taken from the same API.
"""
from __future__ import annotations

import hashlib
import random

from evolve.matching.features import link_text, resource_text
from research.ml.corpus import AZURE
from research.ml.weak_labels import Example

HELD_OUT = 20  # percent of training providers
MAX_TOKENS = 96
BATCH = 48
SHARPNESS = 20.0  # usual value for this loss with cosine similarity


def _provider(e: Example) -> str:
    return e.api.split("/")[0]


def hold_out(examples: list[Example]) -> tuple[list[Example], list[Example]]:
    """Providers to tune on, and providers kept back to weigh the tuned model fairly. Azure is only ever tuned on."""
    def held(e: Example) -> bool:
        name = _provider(e)
        return name not in AZURE and int(hashlib.sha256(f"dev:{name}".encode()).hexdigest(), 16) % 100 < HELD_OUT
    return [e for e in examples if not held(e)], [e for e in examples if held(e)]


def groups(examples: list[Example]) -> list[list[Example]]:
    """One right answer followed by its wrong ones. weak_examples writes them in that order."""
    found: list[list[Example]] = []
    for e in examples:
        if e.label:
            found.append([e])
        elif e.kind != "non_identifier" and found and e.field.name == found[-1][0].field.name \
                and e.operation.key == found[-1][0].operation.key and _provider(e) == _provider(found[-1][0]):
            found[-1].append(e)
    return found


def tune(examples: list[Example], model_name: str, revision: str, seed: int, epochs: int, rate: float,
         after_epoch=lambda number, model: None):
    import torch
    from sentence_transformers import SentenceTransformer

    torch.manual_seed(seed)
    order, data = random.Random(seed), groups(examples)
    model = SentenceTransformer(model_name, revision=revision, local_files_only=True)
    model.max_seq_length = MAX_TOKENS
    steps = epochs * (len(data) // BATCH)
    if not steps:
        raise ValueError("too few examples to tune on")
    optimizer = torch.optim.AdamW(model.parameters(), lr=rate, weight_decay=0.01)
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda s: min((s + 1) / (0.1 * steps), max(0.0, (steps - s) / (0.9 * steps))))

    def embed(texts):
        inputs = {k: v.to(model.device) if hasattr(v, "to") else v for k, v in model.preprocess(texts).items()}
        return torch.nn.functional.normalize(model(inputs)["sentence_embedding"], dim=-1)

    for epoch in range(epochs):
        model.train()
        order.shuffle(data)
        for start in range(0, len(data) - BATCH + 1, BATCH):
            batch = data[start:start + BATCH]
            options = [(number, e.resource) for number, group in enumerate(batch) for e in group]
            right = [next(i for i, (owner, _) in enumerate(options) if owner == n) for n in range(BATCH)]
            scores = SHARPNESS * embed([link_text(g[0].operation, g[0].field) for g in batch]) \
                @ embed([resource_text(r) for _, r in options]).T
            # Another API's resource of the same name is not a wrong answer, so it is left out.
            same = torch.tensor([[owner != n and r.id == batch[n][0].resource.id for owner, r in options]
                                 for n in range(BATCH)], device=scores.device)
            loss = torch.nn.functional.cross_entropy(scores.masked_fill(same, -1e4), torch.tensor(right, device=scores.device))
            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            schedule.step()
        model.eval()
        after_epoch(epoch + 1, model)
    return model
