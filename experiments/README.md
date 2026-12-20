# TOSEM revision experiments

This directory defines the outcome-independent eight-executable validation
set and the campaign matrix for the TOSEM revision.

## Driver validation

Run `python3 tools/experiments/driver_agreement.py` from the repository root
to recompute the agreement and disagreement percentages in Section 4.4.2.
`experiments/driver_validation.json` contains the authors' aggregate counts
before reconciliation. Each configuration contributes once. The calculation
uses all 854 configurations, including those subsequently corrected.
The separate duplicate audit covers 205 profiles on eight executables.

## Controlled experiments

The normal workflow uses only two entry scripts:

```sh
python3 tools/experiments/run_experiments.py
python3 tools/experiments/collect_data.py
```

To reclaim space from runs produced by older versions, first stop all
campaigns, review the dry run, then apply it:

```sh
python3 tools/experiments/cleanup_results.py --results experiment-results
python3 tools/experiments/cleanup_results.py --results experiment-results --apply
```

The first validates and runs runtime-isolated groups across 16 workers. Because
MFuzz cannot serialize scheduler and fuzzer process state, an interrupted
continuous campaign restarts from the beginning. The second refuses incomplete
datasets by default and produces all analysis-ready CSVs.

The production supervisor pins workers to CPUs
`0,2,4,6,8,10,12,14,16,17,18,19,20,21,22,23`, one campaign per CPU. A mutable
runtime stays serialized even when independent staged variants execute in
parallel. The supervisor records status hourly and restarts an unexpectedly
terminated runner; failed campaigns are retried after the same hourly interval.

Regenerate only the drivers for the eight selected subjects with:

```sh
tools/regenerate_drivers.sh --selected
```

Use `tools/regenerate_drivers.sh --all` for every non-baseline executable.
The script does not rebuild targets or run fuzzing experiments.

The corrected protocol writes to `experiment-results-r2/`; the original
coverage-only results remain untouched in `experiment-results/`. Every
campaign has a separate output directory:

```text
experiment-results-r2/runs/<experiment>/<benchmark>/<executable>/<condition>/trial-<NN>/
```

For example:

```text
experiment-results-r2/runs/temporal/snort3/snort/mfuzz/trial-01/
experiment-results-r2/runs/queue/snort3/snort/shared/trial-01/
experiment-results-r2/runs/scheduling/snort3/snort/progress_w15/trial-01/
```

MFuzz keeps its existing benchmark-local output behavior while a campaign is
running. Each campaign uses one continuous MFuzz process; the runner samples
paper-facing coverage metrics hourly without restarting the scheduler or
fuzzer. At successful completion, it freezes the final graph, driver runtime
profiles, seed provenance, crash inputs, and bounded logs in the run directory
before the next campaign cleans the shared benchmark directory.

All experiment scratch state is kept below repository-local `.work-tmp/`.
The runner sets `GRAPHDISSECT_WORK_TMP`, `TMPDIR`, `TMP`, and `TEMP` for every
MFuzz/honggfuzz child; production runs must not use the host `/tmp` directory.

Only mutable fuzzing and runtime results are isolated. The following benchmark
artifacts remain shared, read-only inputs across all experiments and trials:

- executable binaries and instrumentation metadata;
- `cmdspec.yaml`;
- per-driver JSON definitions and the canonical `drivers/driver_list.json`;
- original driver seed metadata and auxiliary configuration files;
- the whole-program static call-graph backbone and function-address map.

For the single-driver condition, the runner uses the existing one-driver
subject under `benchmarks/baseline/<benchmark>/<executable>/`; it does not edit
the multi-driver subject. Runtime trees remain benchmark-local and are not
duplicated; only paper-facing metrics, progress, and logs are retained.

## Selection

The subject in each domain is the eligible executable with the largest static
function count. Driver count breaks ties. The selected subjects are `snort`,
`ffmpeg`, `git`, `pdftops`, `cppcheck`, `python`, `upx`, and `h5dump`.

## Planning and validation

### 1. Build and preflight the selected subjects

Build the project tools and eight selected benchmarks using the repository's
normal build procedure. Before any long campaign, confirm for every subject:

- `cmdspec.yaml` and `drivers/driver_list.json` exist;
- the instrumented target and every configured driver launch successfully;
- every configured driver accepts at least one initial seed;
- function and CFG-edge coverage are recorded;
- the output filesystem has enough free space.

Run the integration test for checkpoint recovery:

```sh
python3 tools/experiments/tests/test_resume.py
```

### 2. Verify the single-driver baselines

Each selected subject must have a one-entry configuration at
`benchmarks/baseline/<benchmark>/<executable>/drivers/driver_list.json`. These
are the established single-driver configurations from the original study.

### 3. Generate and inspect the plan

```sh
python3 tools/experiments/prepare_sensitivity_campaigns.py
python3 tools/experiments/run_campaigns.py plan
python3 tools/experiments/run_campaigns.py validate
```

The commands create `experiment-results-r2/plan.csv`. Validation checks the
multi-driver directory for MFuzz conditions and the corresponding baseline
directory for the single-driver condition.

The targeted review matrix contains 228 campaigns: 48 temporal campaigns, 24
additional independent-queue campaigns, 48 additional scheduling campaigns,
81 crossed driver--seed campaigns, and 27 driver-portfolio campaigns. Temporal
campaigns use three independent 72-hour trials. All other campaigns use three
independent 24-hour trials. The first 24 hours of the temporal MFuzz condition
are the paired shared-queue and fixed-scheduling baseline, avoiding duplicate
runs. The matrix represents 7,776 CPU-hours: 40.5 ideal wall-clock days with
eight workers. Sixteen workers have a 20.25-day arithmetic lower bound and a
21-day registered lane schedule because campaigns sharing one runtime are
indivisible. Each campaign still receives one exclusive physical CPU.

### 4. Run a smoke campaign

Run one campaign before submitting the complete matrix:

```sh
python3 tools/experiments/run_campaigns.py run \
  --run-id temporal__snort3__snort__mfuzz__t01
```

For the first smoke test, temporarily use a short-duration copy of
`experiments.json`; do not edit the registered production matrix after
collecting outcomes. Check `coverage.csv`, `driver_windows.csv`,
`seed_provenance.csv`, final graph artifacts, and the MFuzz/honggfuzz logs
before starting the full array.

### 5. Launch with sixteen concurrent jobs

For a cluster, generate a bounded Slurm array after reviewing `plan.csv`:

```sh
python3 tools/experiments/emit_slurm_array.py \
  --plan experiment-results-r2/plan.csv \
  --results experiment-results-r2 \
  --output experiment-results-r2/run-array.sh --max-concurrent 16
```

Review the generated script and submit it with `sbatch`. Re-submitting the same
array is safe: completed runs are skipped and incomplete continuous campaigns
restart. On a
non-Slurm host, invoke individual `--run-id` commands from `plan.csv` with at
most sixteen simultaneous processes.

### 6. Monitor and recover

For each run, inspect `status.json`, `progress.json`, and the latest log tail.
After an ordinary process failure, resubmit the same run ID. After a host
restart, resubmit the same array. Never delete a run directory to recover it.
Use `--force` only when intentionally discarding the logical completion state
and starting a scientifically new campaign.

## Minimal MFuzz options

Output isolation and segment bookkeeping stay in the experiment runner. MFuzz
uses its original `-b` and `-t` arguments plus four small policy options:

```text
mfuzz -b DIR -t SECONDS -s fixed|random|progress \
  -q shared|independent -w WINDOW_SECONDS -r RANDOM_SEED
```

Each run directory must retain, rather than delete:

- `coverage.csv` with elapsed seconds, covered call-graph nodes, and CFG edges;
- `driver_windows.csv` with driver, start/end time, allocation, and new global coverage;
- `seed_provenance.csv` for both policies, including cross-driver execution flags;
- final driver-indexed graph/profile artifacts;
- crashes and replay metadata;
- the resolved configuration and tool versions.

Shared driver definitions and the unmodified static call-graph backbone should
be referenced from run provenance rather than copied into every trial. Record
their paths and content hashes so every runtime result can be tied to the exact
shared inputs used.

Only one campaign per executable runs at a time, so two campaigns never write
the same benchmark-local `fuzz/` directory. Different executables may run
concurrently.

## Shutdown recovery

Production campaigns use one continuous MFuzz process so scheduler state is
not reset at hourly checkpoints. Coverage is sampled hourly. After successful
completion, analysis-critical runtime artifacts are copied into the run
directory before another campaign may clean the benchmark-local runtime tree.
Restarting the same run command:

- skips campaigns whose `status.json` is `complete`;
- reclaims a stale lock left by a dead process or host shutdown;
- validates every artifact before skipping a completed campaign;
- restarts an interrupted continuous campaign from the beginning because
  exact MFuzz scheduler and fuzzer state cannot be serialized.

Segment-level continuation remains available only for integration testing and
non-production recovery experiments.

Locks from another hostname are not reclaimed automatically because the run
may still be active on a shared filesystem. After independently confirming
that the other job is dead, pass `--recover-foreign-lock` once.

After campaigns complete, summarize each trial separately:

```sh
python3 tools/experiments/summarize_coverage.py \
  --results experiment-results-r2 --experiment temporal
```

This produces raw checkpoint values and per-subject medians with bootstrap
intervals. It never unions trials. Inferential paired comparisons will be
added after the final condition names and baseline-selection procedure are
fixed.

Run the summarizer separately for all campaign families:

```sh
python3 tools/experiments/summarize_coverage.py --results experiment-results-r2 --experiment temporal \
  --checkpoints 21600 43200 64800 86400 172800 259200
python3 tools/experiments/summarize_coverage.py --results experiment-results-r2 --experiment queue \
  --checkpoints 21600 43200 64800 86400
python3 tools/experiments/summarize_coverage.py --results experiment-results-r2 --experiment scheduling \
  --checkpoints 21600 43200 64800 86400
```

Archive the exact manifests, plan, run directories, analysis outputs, Git
commit identifiers, build logs, and tool versions. Do not overwrite the raw
campaign directory when regenerating figures or tables.

## Reviewer-facing sensitivity analyses

Backbone and community-detection sensitivity consume retained campaign
profiles and never launch new fuzzing campaigns. Seed/driver factorial and
driver-count experiments use the preregistered eligibility decisions in
`sensitivity-eligibility.json` and the separately frozen input variants.

Build the pinned analysis environment once:

```sh
python3 -m venv .analysis-venv
.analysis-venv/bin/python -m pip install -r experiments/requirements-analysis.txt
```

The required offline variants, category rule, algorithms, resolutions, and
random seeds are fixed in `analysis.json`. Generate the immutable targeted
corpora and nested driver portfolios once, before freezing the protocol, with:

```sh
python3 tools/experiments/prepare_sensitivity_campaigns.py
python3 tools/experiments/run_campaigns.py validate \
  --experiments driver_seed driver_portfolio
```

Generation refuses to replace an existing input tree. The targeted design uses
three outcome-independently selected subjects (lowest, median, and highest
driver counts), all three compatible drivers, three nested corpus sizes, and
three fuzzing trials. Driver-count sensitivity uses one nested portfolio at
sizes one, middle, and full. Its scope is deliberately limited to answering
the reviewers and does not support universal claims about every corpus or
portfolio composition.

Launch the combined matrix with the fixed CPU lanes:

```sh
python3 tools/experiments/run_experiments.py \
  --matrix experiments/experiments.json \
  --output experiment-results-r2 \
  --workers 16 --cpus 0,2,4,6,8,10,12,14,16,17,18,19,20,21,22,23 --retry-failed
```

The runner serializes trials that share a mutable runtime directory and uses
independent staged variants concurrently. Runtime groups are assigned to CPU
lanes with longest-processing-time balancing. Plans are interleaved by
executable so Slurm arrays do not waste their first slots waiting on the same
runtime lock.

The retained results are processed with:

```sh
.analysis-venv/bin/python tools/experiments/analyze_graph_sensitivity.py \
  --results experiment-results-r2
.analysis-venv/bin/python tools/experiments/analyze_statistics.py \
  --results experiment-results-r2
.analysis-venv/bin/python tools/experiments/replay_crashes.py \
  --results experiment-results-r2
```

`collect_data.py` invokes these automatically for the registered production
matrix. Crash findings are counted only when every replay reproduces the same
normalized sanitizer/stack signature; timeouts and ordinary nonzero exits are
not counted as bugs.

## Protocol freeze

Production entry points verify `protocol-lock.json` before planning, running,
or collecting registered campaigns. After any intentional code, binary,
benchmark, corpus, or configuration change, rerun all preflights and explicitly
replace the lock:

```sh
python3 tools/experiments/freeze_protocol.py freeze --force
python3 tools/experiments/freeze_protocol.py verify
```

Never regenerate the lock merely to bypass a mismatch. A mismatch means the
protocol changed and the resulting campaigns are not part of the same frozen
experiment.
