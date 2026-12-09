C5: repeated structural measurements

Reproduce from the GraphDissect code repository:
  .analysis-venv/bin/python tools/experiments/analyze_structural_variability.py
  .analysis-venv/bin/python tools/experiments/validate_structural_variability.py
  .analysis-venv/bin/python tools/experiments/tests/test_structural_variability.py

Dependencies are in experiments/requirements-analysis.txt. Inputs are the
24 retained completed 72-hour MFuzz graphs, their driver manifests, final
coverage CSVs, and status records under experiment-results-r2/runs/temporal/.
No target execution or additional fuzzing is performed. Source hashes are
listed in sources.csv and checked against the existing graph_sources.csv.
Raw campaign files remain in the experiment archive; these exports do not
replace that archive.

Scope and graph definitions
  Eight executables, 205 driver configurations, three trials each:
  615 driver/trial graphs and 12,135 within-trial driver pairs per variant.
  There are also 615 same-driver, cross-trial pairs per variant.
  static_induced uses covered-node masks and all static edges between those
  nodes, matching the retained getDriverGraph plus RQ3/RQ4 endpoint filter.
  observed_edges requires the edge's driver mask as well. Both variants
  retain isolated covered nodes and exclude self-loops and edges without
  both driver-attributed endpoints. Node coverage is not augmented merely
  because a positive call edge names an endpoint.

  The attribution audit found 29,381 driver/edge incidences with an unmarked
  endpoint: cppcheck 144, FFmpeg 21,444, git 7,530, and Python 263, summed
  over three trials. They are listed in edge_exclusions.csv and excluded
  from the observed-edge variant. These are mapping inconsistencies, not
  unique missing edges or new bugs; the offline analysis does not establish
  their instrumentation cause. All 24 node-positive totals equal the final
  72-hour coverage.csv values. No driver node set or pair union is empty.

  Q uses unweighted undirected greedy modularity, resolution 1, with sorted
  node/edge insertion for deterministic tie breaking (NetworkX 3.4.2).
  Both edge representations use the same covered nodes. The analysis does
  not reproduce the original 43-executable graphs or their historical
  partition tie breaking. It measures repeat-run variation on the revision
  subset using the documented metric definitions.

Statistical unit and comparisons
  LCC/WCC/Q: B averages absolute differences between distinct drivers in the
  same trial; R averages absolute differences for the same driver in two
  trials. Both average all eligible pairs within an executable.
  Node/edge overlap uses distance 1-IoU in the same definitions.
  Delta=B-R is one contrast per executable and metric. Driver pairs and
  trial pairs are dependent and are never counted as independent subjects.
  Larger Delta describes variation between driver bundles (mode, format,
  and corpus); it does not isolate a causal effect of the command line.

  Five two-sided exact sign tests use independent, equiprobable nonzero
  signs across executables under the null. Absolute differences within
  1e-12 of zero are ties. Holm correction covers these five structural
  tests separately from the ten previously reported coverage tests.
  Neither family claims paper-wide family-wise error control.

  Primary raw / Holm-adjusted probabilities:
    LCC:                0.0703125 / 0.3515625 (7 positive, 0 ties, 1 negative)
    WCC:                0.1250000 / 0.3750000 (6 positive, 1 tie, 1 negative)
    Q:                  0.0703125 / 0.3515625 (7 positive, 0 ties, 1 negative)
    Node distance:      0.2890625 / 0.5781250 (6 positive, 0 ties, 2 negative)
    Call-edge distance: 0.2890625 / 0.5781250 (6 positive, 0 ties, 2 negative)
  None meets family-wise alpha=0.05. Non-rejection does not establish
  equivalence. The observed-edge variant is reported as sensitivity, not
  selected after inspecting outcomes to replace the primary tests.

  Exploratory 95% percentile-bootstrap intervals resample the eight
  executable contrasts, enumerating all 8^8 ordered resamples by multinomial
  weights. The reported statistic is the median Delta; median B minus
  median R need not equal median Delta. Intervals condition on the observed
  trials and selected drivers, do not resample driver pairs or trials, and
  are neither simultaneous intervals nor population-wide inference.
  Their endpoints are not inversions of the multiplicity-adjusted sign
  tests. Exact enumeration removes Monte Carlo error, not small-sample
  uncertainty. Per-driver and per-pair variation is reported as all three
  observations, sample variance (ddof=1), SD, and range. Zero observed SD
  across three trials does not establish zero variance in future runs.

Files
  analysis_plan.txt: measurement and test definitions, including the
    endpoint-attribution amendment from the initial validation pass.
  drivers.csv / driver_variation.csv: all driver observations and variability.
  pairs.csv / pair_variation.csv: all within-trial driver-pair IoUs and variability.
  repeated.csv: same-driver overlaps and metric differences across trial pairs.
  trial_stats.csv / trial_summary_variation.csv: trial means and their variability.
  contrasts.csv: B, R, and Delta for every executable, metric, and variant.
  sign_tests.csv / structural_tests.tex: exact tests and bootstrap intervals.
  structural_trials.tex: all 24 primary trial summaries and their SDs.
  sources.csv / audit.json / validation.json: provenance and verification.
  <executable>.json: intermediate per-subject exports for recomputation.

After regeneration, export only typeset tables to the paper:
  python3 GraphDissect-paper/tools/export_reviewer2_tables.py
