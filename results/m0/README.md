# M0 results so far

Recorded 2026-12-22. The final comparison on hand-labelled pairs has **not** been run.

## Specs

- Source: https://github.com/APIs-guru/openapi-directory (CC0-1.0), shallow clone in `../openapi-directory`
- Commit: `f04b8d0bcd39c52e1cf3ad7a5fe744709832ae49`

## Usable version pairs

```
.venv/bin/python -m evaluation.gold count --corpus ../openapi-directory
```

```json
{
  "pairs": 17,
  "new_operations": 160,
  "pairs_by_provider": {
    "googleapis.com": 5,
    "adyen.com": 4,
    "amazonaws.com": 4,
    "microsoft.com": 2,
    "windows.net": 1,
    "schooldigger.com": 1
  }
}
```

This is below the 30 pairs the plan treats as the least worth deciding on. The current rules allow one pair per API, at
most five APIs per provider and at most 40 new endpoints per pair. Lifting only the provider limit gives 37 APIs, 25 of
them from Google, so results would lean towards Google's naming style. That choice is open.

## Training

```
.venv/bin/python -m ml.train_matcher --corpus ../openapi-directory \
  --corpus-commit f04b8d0bcd39c52e1cf3ad7a5fe744709832ae49 \
  --encoder-revision 1110a243fdf4706b3f48f1d95db1a4f5529b4d41 --output models/m0
```

Average precision on 105 validation providers the model never saw (full report: `models/m0/training-report.json`):

| Scorer | Average precision |
|---|---|
| Trained matcher | 0.821 |
| Text similarity alone (best single signal) | 0.517 |
| Letter overlap alone | 0.506 |

An earlier version scored 0.836 on easier labels. In those, every link had a name ending in an id word, so the model
scored `parentOrder` and `ordNum` near 0. The labels now include such names and the model finds both. It still misses
synonyms with no description, such as `buyerId` for a customer.

These labels are made automatically from the specs themselves. They show the training works; they do not show that the
matcher beats the rules on real new endpoints. Only the hand-labelled gate can show that. The rules are not in the table
because they read the same schema references that produce the labels.
