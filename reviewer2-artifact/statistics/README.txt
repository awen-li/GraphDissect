Reviewer 2: exploratory significance analysis

Reproduce from the GraphDissect code repository:
    python3 tools/experiments/analyze_revision_significance.py

Inputs are the existing audited comparisons.csv and coverage_trials.csv in
GraphDissect-paper/sections/Revision/data/reviewer1/. No campaigns are run.
All new generated data remains in this code-repository artifact directory.
audit.json records input SHA-256 hashes, method, assumptions, and references.

Each contrast compares candidate and reference medians of three completed
trials, separately for each executable. The script reconstructs those medians
from trial observations, checks the comparison CSV, rejects duplicate trial
checkpoints, and checks complete-subject membership. Temporal comparisons
use the seven subjects with three complete 72-hour trials in both conditions,
at both 24 and 72 hours. Policy comparisons use all eight subjects at 24h.
FFmpeg's incomplete temporal baseline is not imputed or tested.

The test statistic is the number of positive executable-level differences.
Under the null, signs are independent across executables and a positive sign
has probability 0.5 conditional on a nonzero difference. Zero differences
are excluded from the binomial sample size and retained in the displayed
counts. An all-zero comparison has p=1. The two-sided p-value is twice the
smaller binomial tail, capped at one. The calculation uses exact rational
arithmetic, with no simulation. It tests direction, not effect magnitude.
It does not require symmetric difference magnitudes, and it does not treat
the three within-executable trials as three independent executables.

Holm adjustment covers one family of ten tests: node and CFG-edge coverage
for MFuzz/single at 24 and 72 hours, and isolated/shared, random/fixed, and
progress/fixed at 24 hours. This includes both endpoints and metrics and all
three policy contrasts without selecting a family by significance. Holm
permits dependence between tests (shared references and endpoints), provided
each marginal p-value is valid under its stated null. Alpha is 0.05.
Python-exclusion effects, hourly curves, driver/corpus sensitivity, portfolio
comparisons, and original graph unions remain descriptive and are not given
inferential claims by this analysis.

This test choice is exploratory and was made during revision, after the
experiments. It was not preregistered. The selected executables are not a
probability sample of all programs. The analysis is conditional on observed
condition medians and the independent-sign null, and does not model their
within-executable estimation uncertainty. Small subject counts and ties limit
power. In fact, with at most eight nonzero executables the smallest possible
two-sided sign-test p-value is 2/2**8 = 0.0078125, exceeding Holm's first
threshold 0.05/10 = 0.005. A corrected rejection is unattainable for this
ten-test family at the available sample size. No adjusted test rejects;
this does not show equivalence, absence of
an effect, or that the observed coverage gains are unimportant. Existing
percentile-bootstrap intervals concern effect magnitude and are not
simultaneous intervals or inversions of these directional tests.

Outputs:
  executable_differences.csv: every tested median difference and relative effect.
  sign_tests.csv: signs, ties, effects, raw and Holm p-values, exact fractions.
  sign_tests.tex: shared response/manuscript table (six-decimal probabilities).
  audit.json: assumptions, scope, input hashes, and method-reference URLs.

Verification performed during preparation:
  - All 324 nonempty binomial cases with n=1..24 agree with scipy.stats.binomtest.
  - All-tie p=1 and boundary cases were checked.
  - Holm output agrees with an independent closed-form implementation,
    including tied probabilities and the ten exported results.
  - Every tested median and difference matches the underlying trial CSV.

Method references:
https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.binomtest.html
https://www.statsmodels.org/stable/generated/statsmodels.stats.multitest.multipletests.html
