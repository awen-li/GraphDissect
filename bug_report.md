# GraphDissect bug and PoC inventory

This inventory describes the PoCs committed under [`PoC/`](PoC/). Each case
directory contains an `input`, an executable `run.sh`, and a `report.txt`.
The replay script records the command, input hash, and GDB output when the
evaluated build is available.

## Counts and classification

The manuscript reports 11 original findings. The revision experiments added
four reproducible crash signatures and one excessive-output timeout. The
manuscript therefore discusses 16 documented cases. The repository contains
20 PoC directories because the recovered inventory includes additional
inputs, duplicate byte sequences with different recorded invocations, and
representative inputs for the revision crash signatures.

The public issue-tracker check found prior reports for three of the five cases
added during the revision. `GD-H5D-001` matches HDF5 issue [#6488](https://github.com/HDFGroup/hdf5/issues/6488),
`GD-H5D-002` matches the N-Bit parameter-array issue [#6489](https://github.com/HDFGroup/hdf5/issues/6489),
and `GD-H5D-003` matches the N-Bit decompression issue [#6492](https://github.com/HDFGroup/hdf5/issues/6492).
The Git crash and the HDF5 excessive-output timeout had no matching public
issue in the repository searches performed for this revision. They are
candidate previously unreported cases, not confirmed novel bugs. The timeout
is classified as resource exhaustion rather than a confirmed security bug.

| Revision case | Public issue check | Classification |
|---|---|---|
| `GD-GIT-001` | No matching Git issue found in the checked search terms | Candidate previously unreported crash |
| `GD-H5D-001` | HDF5 [#6488](https://github.com/HDFGroup/hdf5/issues/6488) | Previously reported crash |
| `GD-H5D-002` | HDF5 [#6489](https://github.com/HDFGroup/hdf5/issues/6489) | Previously reported crash |
| `GD-H5D-003` | HDF5 [#6492](https://github.com/HDFGroup/hdf5/issues/6492) | Previously reported crash |
| `GD-H5D-004-tlayouto_hang` | No matching HDF5 issue found in the checked search terms | Candidate previously unreported timeout |

The 16 documented cases are classified as follows.

| Category | Count | Repository location | Evidence |
|---|---:|---|---|
| Original findings | 11 | `PoC/Netcdf`, `PoC/Hdf5/h5repack`, and `PoC/Binutils` | Author-confirmed reproduction on the evaluated builds |
| Additional crash signatures | 4 | `PoC/Git/GD-GIT-001` and `PoC/Hdf5/h5dump/GD-H5D-001` through `GD-H5D-003` | One representative per signature reproduced under GDB |
| Excessive-output timeout | 1 | `PoC/Hdf5/h5dump/GD-H5D-004-tlayouto_hang` | Reproduced output-producing workload timeout |

The Lua workload in
[`PoC/Lua/lua/GD-LUA-001-excessive-computation`](PoC/Lua/lua/GD-LUA-001-excessive-computation/)
is retained as a supplementary resource-exhaustion example. It is a
script-induced excessive-computation timeout and is not counted as a new
memory-safety bug or added to the 16-case total.

No sanitizer was used. The available deduplication record uses GDB stack
traces. These records establish reproduced failures and observed signatures.
They do not establish distinct root causes, issue-tracker confirmation, or
confirmed security vulnerabilities. The revision classifies zero of the 11
original findings as confirmed security vulnerabilities.

## Packaged PoCs

### NetCDF `ncdump`

| Identifier | Invocation | Status |
|---|---|---|
| `N1-Assertion_failure_01` | `ncdump -b f input` | Input and replay script packaged. The evaluated binary is unavailable on this host. |
| `N2-Double_Free_01` | `ncdump -x input` | Input and replay script packaged. The evaluated binary is unavailable on this host. |
| `N3-Heap_Corruption_01` | `ncdump -b f input` | Same input bytes as N2, with a different recorded invocation and label. |
| `N4-Heap_Corruption_02` | `ncdump -b f input` | Input and replay script packaged. The evaluated binary is unavailable on this host. |

### HDF5 `h5repack`

| Identifier | Invocation | Status |
|---|---|---|
| `HDF5-C1-double_free` | `h5repack -z descending input out.h5` | Reproduced SIGABRT under GDB. |
| `HDF5-C2-invalid_read` | `h5repack -l CONTI input out.h5` | Input and replay script packaged. The current build did not confirm the failure. |
| `HDF5-C3-OOB_Read` | `h5repack -l CHUNK=2x2 input out.h5` | Reproduced SIGSEGV under GDB. |
| `HDF5-C4-OOB_Read_02` | `h5repack -l CHUNK=2x2 input out.h5` | Reproduced SIGSEGV under GDB. |
| `HDF5-C5-OOB_Read_03` | `h5repack -l COMPA input out.h5` | Reproduced SIGSEGV under GDB. |

### Binutils `readelf`

The five `BINUTILS-C1` through `BINUTILS-C5` directories contain the
recovered inputs, commands, and reports. Their evaluated binary is unavailable
on this host, so the local reports mark those replays as not run.

### Revision crash and timeout cases

| Identifier | Target | Status |
|---|---|---|
| `GD-GIT-001` | Git | GDB-confirmed crash signature. |
| `GD-H5D-001` | `h5dump -B` | GDB-confirmed crash signature. |
| `GD-H5D-002` | `h5dump -e` | GDB-confirmed crash signature. |
| `GD-H5D-003` | `h5dump -m %.3g` | GDB-confirmed crash signature. |
| `GD-H5D-004-tlayouto_hang` | `h5dump -B` | Reproduced excessive-output timeout. |

## Replay

Run a case from its own directory.

```sh
./run.sh
```

The scripts use the evaluated-build paths recorded in each report when those
paths exist. They create temporary output under `/tmp` and do not modify the
PoC input. The top-level [`PoC/run_original_poc.sh`](PoC/run_original_poc.sh)
replays the original input set where the required binaries are available.
