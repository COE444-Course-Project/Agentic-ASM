# Council verdict on this branch

22 December 2026. Five AI advisors with different roles judged the branch separately, with access to the code. Five more compared
their answers without knowing who wrote which. A chairman wrote the verdict. All of them are the same AI model in
different roles, so this does not replace a review by the professor or another person.

## Where they agreed

- The prototype runs, and the reported numbers could be reproduced.
- The research question was not tested. Each rule covers one endpoint, and no version of the shop changed anything that a
  repair depends on. "All old repairs still hold" was almost guaranteed.
- The Matcher's only visible gain was one field, `ordNum`, for about 18% more requests. Our own training data can contain that
  same name. The repairs were identical without it.
- Real APIs with several versions are needed.

## Where they disagreed

- **Is there a finding already?** One advisor said yes: old rules held while new endpoints exposed the same orders. The others
  answered that we planted those flaws. Both are right: it is a good question, but not yet evidence.
- **May we remove checks from other people's APIs to create test cases?** It gives known answers without labelling, but the flaws would
  then be ours. Good for development only.
- **Continue or stop?** The chairman sided with those who want a stopping point.

## What only the second round noticed

- Nobody had searched the literature properly.
- There is no comparison with another tool, or with simply repeating all access tests at every release.
- A repair was accepted when the original attack failed. Other forms of the attack should be tried too.
- An attack proves access, not a mistake. Data can be shared on purpose.
- The approved test with hand-made labels was skipped, and the professor should know.

## Verdict

| Question | Answer |
|---|---|
| Consistent? | Mostly, but the guide claimed more than was shown |
| Does it work? | Yes, as a prototype. Not shown on a real API with several versions |
| Useful? | Plausibly, as a check before each release |
| A genuine contribution? | Not today. Good engineering, but not a TDSC paper. The Matcher should not be the headline |

What could be a contribution is the answer to: *after a leak is repaired, how often do later versions open another path to the same
data, and what catches it?*

## What we changed because of it

| Problem | What we did |
|---|---|
| A check that disappears without a change in the API file went unseen | Every endpoint is attacked again in every version, with tests |
| Nothing ever challenged a repair | Version 5 of the practice shop breaks repairs. Only 3 of 9 survive, and the system makes the other 6 again |
| The model was on by default without passing its test | It is optional now |
| The guide said the Matcher helps the repair | Corrected: no repair was different with it |
| `ordNum` could come from our own training names | Stated in the guide |
| Repairs were tested only with the original attack | A new test sends more than 200 other requests at accepted repairs. None got private data |
| The VAmPI results were only described in text | Saved in `research/results/version-loop/` |
| No literature search | Done as a first pass: `docs/related-work.md`. It also found a possible set of real targets |

**Still open:** a real API with several versions, a comparison with another tool, the hand-labelled test, a full literature
review, and telling the professor.
