# Independent Dual-Developer Review Comment Evaluation Instructions

This folder contains **50 unrated CodeSarthi review comments** (`human_eval_50_comments.csv` and `human_eval_50_comments.json`) sampled from real V3 outputs across the frozen V1 test set, adversarial set, Task 2 benchmark, and indexed public GitHub repositories.

> **Important:** All rating cells are intentionally blank. No ratings have been fabricated. Two independent developers must score each comment without discussing scores first.

## Rating Scale (1–5 integers)

| Score | Correctness | Relevance | Clarity | Actionability |
|---:|---|---|---|---|
| **1** | Clearly wrong / false positive | Irrelevant or trivial nitpick | Confusing or misleading | No usable next step |
| **2** | Mostly wrong or overstated | Weak tie to real risk | Vague wording | Generic advice only |
| **3** | Partially right / misses nuance | Moderately useful | Understandable with effort | Directionally helpful |
| **4** | Mostly accurate and grounded | Clearly addresses a real issue | Clear and concise | Concrete fix direction |
| **5** | Completely accurate with valid evidence | High-impact, directly important | Crisp, precise explanation | Ready-to-apply fix guidance |

## Workflow

1. **Rater 1** opens `human_eval_50_comments.csv`, reviews each snippet/evidence independently, and fills only `rater1_*` columns.
2. **Rater 2** opens a separate copy independently and fills only `rater2_*` columns.
3. Merge both columns into a single completed CSV and save separately (do not overwrite this blank template).
4. Compute per-dimension mean, median, disagreement rate (`|r1 - r2| >= 2`), and quadratic-weighted Cohen's kappa for inter-rater agreement.
