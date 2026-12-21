# GraphDissect

GraphDissect is the research code for *Dissecting Software Graphs: Structural Insights for Driver-Guided Fuzzing*. It studies how different command-line configurations of the same executable affect function coverage and which parts of the call graph they cover in common.

A **driver** specifies an invocation, an input format, and an initial seed corpus. **MFuzz** records coverage for each driver during a campaign. **GDissert**, the offline analysis component, uses these records to construct driver-specific subgraphs and compare their connectivity, community structure, and overlap.

## Repository guide

| Path | Contents |
| --- | --- |
| [graphdissect/](graphdissect/) | Python analysis package and the `gdist` command-line interface |
| [mfuzz/](mfuzz/) | MFuzz implementation and call-graph mapping code |
| [benchmarks/](benchmarks/) | Benchmark descriptions and driver specifications |
| [experiments/](experiments/) | Controlled study design, subject list, and validation summaries |
| [tools/experiments/](tools/experiments/) | Experiment management and data analysis scripts |
| [SVF/](SVF/) | Static value-flow analysis framework |
| [honggfuzz/](honggfuzz/) | Fuzzing engine used by MFuzz |

## Experiment setup

The full study covers 24 projects, 43 executables, and 854 drivers. The [controlled study](experiments/subjects.json) uses eight executables and 205 drivers. The [experiment configuration](experiments/experiments.json) defines the comparison groups and checkpoints.

| Comparison | Total budget per trial | Completed trials |
| --- | ---: | ---: |
| Single driver and multiple drivers | 72 h | 46 |
| Seed queues | 24 h | 24 |
| Scheduling policies | 24 h | 48 |
| Common seed corpora | 24 h | 81 |
| Nested driver portfolios | 24 h | 27 |

The temporal comparison uses the same trials at hours 24 and 72. Seven executables have three completed trials per condition. Only one single-driver trial finished for `ffmpeg`. All eight executables enter the queue and scheduling comparisons, which reuse the first 24 hours of the shared-queue round-robin trials as their reference.

## Run the offline analysis

### 1. Install GDissert

Use Linux, Python 3.10 with development headers and `venv`, and a C++17 compiler. Run these commands from the repository root in Bash. They build the two native graph libraries inside a virtual environment.

```bash
python3.10 -m venv .work-tmp/gdist-env
source .work-tmp/gdist-env/bin/activate
mkdir -p "$VIRTUAL_ENV/include"
ln -sfn "$PWD/mfuzz/comlib/comgraph/include" "$VIRTUAL_ENV/include/comgraph"
export CPLUS_INCLUDE_PATH="$VIRTUAL_ENV/include:$PWD/mfuzz/comlib/cgmarker/include"
export LIBRARY_PATH="$VIRTUAL_ENV/lib"
export LD_LIBRARY_PATH="$VIRTUAL_ENV/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

g++ -std=c++17 -fPIC -shared -Imfuzz/comlib/comgraph/include mfuzz/comlib/comgraph/source/*.cpp -o "$VIRTUAL_ENV/lib/libcomgraph.so"
g++ -std=c++17 -fPIC -shared mfuzz/comlib/cgmarker/source/*.cpp -L"$VIRTUAL_ENV/lib" -lcomgraph -o "$VIRTUAL_ENV/lib/libcgmarker.so"
python -m pip install matplotlib ./graphdissect
gdist list
```

In a new shell, activate the environment and repeat the `LD_LIBRARY_PATH` export before running `gdist`.

### 2. Prepare the analysis inputs

Set `SUITE` to a writable copy of a completed benchmark suite. The CLI expects the projects and executables listed in [benchs.py](graphdissect/gdist/benchs.py). Each executable needs the following files.

```text
<project>/<executable>/
├── final_marked_callgraph.dot
└── drivers/
    ├── driver_list.json
    └── <driver-name>/<driver-name>.json
```

The checkout contains benchmark definitions. The marked graphs must come from completed runs. The original full-suite per-trial profiles are unavailable.

### 3. Analyze graph structure and overlap

Replace the example path with your suite directory. Use `rq3` for connectivity and modularity and `rq4` for pairwise function and call-edge overlap.

```bash
export SUITE="/path/to/completed-suite"
gdist analyze --suite "$SUITE" --analyzers rq3 rq4
gdist present --suite "$SUITE" --analyzers rq3 rq4
```

The analysis writes CSV files to each executable’s `tables/` directory. The presentation step writes summaries and figures to `$SUITE/paper_artifacts/rq3/` and `$SUITE/paper_artifacts/rq4/`.

## License

Original GraphDissect code is licensed under the [Apache License, Version 2.0](LICENSE) (SPDX identifier `Apache-2.0`).

Bundled third-party code retains its own licenses and notices, including the following.

- [SVF](SVF/LICENSE.TXT) — GNU Affero General Public License, version 3 or later
- [honggfuzz](honggfuzz/COPYING) — Apache License, Version 2.0
- FastCluster — [header notices](SVF/svf/include/FastCluster/LICENSE.TXT) and [source notices](SVF/svf/lib/FastCluster/LICENSE.TXT)
