# M0 results so far

Recorded 2026-12-22. The final comparison on hand-labelled pairs has **not** been run.

## Specs

- Source: https://github.com/APIs-guru/openapi-directory (CC0-1.0), shallow clone in `../openapi-directory`
- Commit: `f04b8d0bcd39c52e1cf3ad7a5fe744709832ae49`

## Usable version pairs

```
.venv/bin/python -m research.evaluation.gold count --corpus ../openapi-directory
```

```json
{
  "pairs": 11,
  "new_operations": 146,
  "pairs_by_provider": {
    "googleapis.com": 5,
    "amazonaws.com": 3,
    "adyen.com": 2,
    "microsoft.com": 1
  }
}
```

This is far below the 30 pairs the plan treats as the least worth deciding on. An earlier count of 17 was too high: it
included endpoints that had only moved from `/v1/` to `/v2/`, APIs too small for any matcher to show a gain, and an Azure
service republished by `windows.net`.

| Choice | Pairs | Catch |
|---|---|---|
| Rules as they are | 11 | Too few |
| No limit per provider | 15 | Still too few |
| Test on Azure too, and never train on it | 148 | 132 are Azure, so one company's style dominates |

The choice is open and must be made before anyone labels.

## Training

```
.venv/bin/python -m research.ml.train_matcher --corpus ../openapi-directory \
  --corpus-commit f04b8d0bcd39c52e1cf3ad7a5fe744709832ae49 \
  --encoder-revision 1110a243fdf4706b3f48f1d95db1a4f5529b4d41 --output research/models/m0
```

Average precision on 69 validation providers (109 APIs) the model never saw. Full report:
`research/models/m0/training-report.json`.

| Scorer | Links the rules would miss (1,502) | All links |
|---|---|---|
| Trained matcher | 0.660 | 0.795 |
| Same signals added up, no training | 0.618 | 0.762 |
| Text similarity alone | 0.299 | 0.545 |

What this does and does not show:

- Combining several signals helps a lot. **Training the weights adds only about 0.04**, so this model is a weak claim to
  a machine learning contribution on its own.
- The labels are made automatically from the specs. They do not show that the matcher beats the rules on real new
  endpoints. Only the hand-labelled gate can show that.
- Earlier runs reported 0.836 and 0.821. Both used labels with shortcuts: every link's name ended in an id word, and a
  resource named in the path was never a wrong answer. Those numbers should not be quoted.

## Fine-tuning the text model: rules set in advance

Written on 2026-12-22 before the fine-tuned model was scored on any validation provider.

- **Question:** does training the text model itself add something that adding up the untrained signals does not?
- **Choosing settings:** only on training providers held back from fine-tuning. The 69 validation providers are scored
  once, with the chosen settings.
- **Main number:** average precision on links the rules would miss.
- **Keep it only if** it beats the untrained sum by at least 0.05, and the 95% interval of that difference, resampling
  whole providers, is above 0. Otherwise the current model stays.
- **Also required, added before scoring:** the same difference must stay above 0 without the `hidden_name` examples. Their
  abbreviations (`ordNum`, `refCode`) are made up by this project, so the model could simply learn how they are made.
- **Chosen settings:** 3 passes, rate 3e-5, the model reads the field, its endpoint and its neighbours. On 73 held-out
  training providers this scored 0.694 against 0.581 for the untrained sum.
- **Shortcut checks on those providers:** with the field removed the text model scores 0.131 (chance is 0.125), and with
  only the field it scores 0.616 of its full 0.639, so it is reading the field and not guessing from the rest.
- The 0.694, 0.131 and 0.616 came from one-off checks whose script was not kept, so this repository cannot repeat them.
- **Known limit:** these validation providers were already used to report the earlier models, and the labels are automatic.
  Passing means "worth taking to the hand-labelled gate", not "better on real APIs".

## Fine-tuning result

Scored once on the 69 validation providers. **Both conditions are met, so the fine-tuned model is kept** (`research/models/m1`).

| Links the rules would miss | Fine-tuned matcher | Untrained sum | Difference (95% interval) |
|---|---|---|---|
| All (1,502) | 0.741 | 0.618 | +0.123 (0.094 to 0.154) |
| Without made-up abbreviations (707) | 0.669 | 0.569 | +0.100 (0.050 to 0.155) |

The earlier trained matcher (`research/models/m0`) scored 0.660 on the same links.

- This shows that training helps on automatically labelled links. It does not show that the matcher beats the rules on
  real new endpoints. Only the hand-labelled gate can show that, and it has not been run.
- Of those 707 links, 200 still have an `Id` ending that this project added. An independent review repeated the
  comparison on the 507 untouched ones: +0.087 (0.054 to 0.131, 200 resamples). The conclusion holds.
- The final weights were fitted on 73 training providers the text model had not seen, so its scores were not inflated.

The text model is 87 MB, so git does not hold it. This rebuilds it in about 7 minutes on an M2 Pro. A rebuild on other
hardware can differ slightly, so share the original file when results must match exactly:

```
.venv/bin/python -m research.ml.train_matcher --fine-tune --corpus ../openapi-directory \
  --corpus-commit f04b8d0bcd39c52e1cf3ad7a5fe744709832ae49 \
  --encoder-revision 1110a243fdf4706b3f48f1d95db1a4f5529b4d41 --output research/models/m1
```
