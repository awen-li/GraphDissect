# GraphDissect reported-finding artifact

This report is the artifact record for the 11 findings listed in the
revision manuscript. It records the local proof-of-concept (PoC) inputs,
the triggering invocation, the observed symptom, and the current evidence
status. A PoC demonstrates a triggering input for the recorded build; it is
not by itself a confirmed vulnerability, a unique root cause, or evidence of
consistent sanitizer behavior.

The four NetCDF inputs are stored under [`PoC/Netcdf/ncdump/`](PoC/Netcdf/ncdump/).
The archived report and stack snapshots are in [`Vulnerabilities.pdf`](Vulnerabilities.pdf).
The HDF5 and Binutils files imported below are the recovered historical PoCs
for the corresponding manuscript entries. The authors confirm that all 11
findings, including Lua, were reproduced on the evaluated builds. No
sanitizers were used; findings were deduplicated using GDB stack traces.
The Lua PoC and the complete reproduction records are to be transferred
from the authors' other host for final artifact packaging. Local file
availability below is separate from that author-confirmed reproduction.

## Inventory

| ID | Benchmark / executable | Reported symptom | Recorded invocation or options | Local PoC | SHA-256 | Evidence status |
|---|---|---|---|---|---|---|
| N1 | NetCDF / `ncdump` | Assertion failure | `./ncdump -b f Assertion_failure_01` | [`Assertion_failure_01`](PoC/Netcdf/ncdump/Assertion_failure_01) | `772617cb1908c7ea99102cc2d48e0fae7fa26b8cc379b10efca0b2a38a965c37` | PoC present; archived stack snapshot; current replay not rerun |
| N2 | NetCDF / `ncdump` | Double free | `./ncdump -x Double_Free_01` | [`Double_Free_01`](PoC/Netcdf/ncdump/Double_Free_01) | `53fc68a323f46a20e2969fc5cea19b7bfec73945227453c3521dc9e71dab9e29` | PoC present; archived stack snapshot; current replay not rerun |
| N3 | NetCDF / `ncdump` | Heap corruption / invalid free | `./ncdump -b f Heap_Corruption_01` | [`Heap_Corruption_01`](PoC/Netcdf/ncdump/Heap_Corruption_01) | `53fc68a323f46a20e2969fc5cea19b7bfec73945227453c3521dc9e71dab9e29` | PoC present; archived stack snapshot; current replay not rerun |
| N4 | NetCDF / `ncdump` | Heap corruption / invalid free | `./ncdump -b f Heap_Corruption_02` | [`Heap_Corruption_02`](PoC/Netcdf/ncdump/Heap_Corruption_02) | `01947fb28b7cc20c8549223d698f92ea983f3c152bac560386cf613a225382c0` | PoC present; archived stack snapshot; current replay not rerun |
| H1 | HDF5 / `h5repack` | Double free | `h5repack`: `-n` | Recovered HDF5 set below | — | Historical input recovered; archived command and signal preserved |
| H2 | HDF5 / `h5repack` | Double free | `h5repack`: `-q name` | Recovered HDF5 set below | — | Historical input recovered; archived command and signal preserved |
| H3 | HDF5 / `h5repack` | Heap corruption | `h5repack`: `-q creation_order` | Recovered HDF5 set below | — | Historical input recovered; archived command and signal preserved |
| H4 | HDF5 / `h5repack` | Heap corruption | `h5repack`: `-z ascending` | Recovered HDF5 set below | — | Historical input recovered; archived command and signal preserved |
| B1 | Binutils / `readelf` | SIGABRT | `readelf`: `-w all` | Recovered readelf set below | — | Historical input recovered; archived command and signal preserved |
| B2 | Binutils / `readelf` | SIGABRT | `readelf`: `-a` | Recovered readelf set below | — | Historical input recovered; archived command and signal preserved |
| L1 | Lua / `lua` | Hang | `lua`: `-E` (input omitted) | — | — | Author-confirmed reproduction; PoC transfer for packaging pending |

The two NetCDF files `Double_Free_01` and `Heap_Corruption_01` are byte
identical. They are retained as separate table entries because the archived
report associates the same input bytes with two different command-line modes
and symptom labels. The four NetCDF rows therefore represent four reported
input-and-mode observations, but only three distinct input byte strings.

## Recovered HDF5 and Binutils PoCs

The following inputs were imported from the local companion PoC archive. They
are the recovered historical inputs for the HDF5 and Binutils executable
entries. The source archive records the command and signal for each input;
the manuscript table groups those inputs by executable mode and symptom.

| Executable | Candidate input | Recorded command | Recorded signal | SHA-256 | Current status |
|---|---|---|---|---|---|
| HDF5 / `h5repack` | [`double_free`](PoC/Hdf5/h5repack/double_free) | `./h5repack -z descending double_free out.h5` | SIGABRT / double free | `6ddb3196f2b4636f99a1fda14e98a02e664131dfacfe9b0697220b51914c4246` | Recovered; replayed with the current h5repack; SIGABRT and double-free diagnostic observed |
| HDF5 / `h5repack` | [`invalid_read`](PoC/Hdf5/h5repack/invalid_read) | `./h5repack -l CONTI invalid_read out.h5` | SIGFPE | `2ce5449d3ee103d32ee695dbfcabdb9d68996c534119f8f188dc6bb3d3da0213` | Recovered; current replay not rerun |
| HDF5 / `h5repack` | [`OOB_Read`](PoC/Hdf5/h5repack/OOB_Read) | `./h5repack -l CHUNK=2x2 OOB_Read out.h5` | SIGSEGV | `db38aeeaf736a71da491463ea576b05308d8de9ab7ca86b86e8ba0f83dd1faa7` | Recovered; current replay not rerun |
| HDF5 / `h5repack` | [`OOB_Read_02`](PoC/Hdf5/h5repack/OOB_Read_02) | `./h5repack -l CHUNK=2x2 OOB_Read_02 out.h5` | SIGSEGV | `e69ef942bab2c779af993eb7a5d37ced571607fcf49e9187b03115465e5a9ea8` | Recovered; current replay not rerun |
| HDF5 / `h5repack` | [`OOB_Read_03`](PoC/Hdf5/h5repack/OOB_Read_03) | `./h5repack -l COMPA OOB_Read_03 out.h5` | SIGSEGV | `b8393b11ddac8ce46eb356d657a6ce994785ffe9f8f7b53377d28ded0a73dbd7` | Recovered; current replay not rerun |
| Binutils / `readelf` | [`Denial_of_Service`](PoC/Binutils/readelf/Denial_of_Service) | `./readelf -a -D Denial_of_Service` | SIGABRT | `45ae90c5ae8d65d373e0c6de9cf16fad1b482c6fa055714a6bd6ee697386a449` | Recovered; archived command and SIGABRT preserved |
| Binutils / `readelf` | [`Heap_Corruption`](PoC/Binutils/readelf/Heap_Corruption) | `./readelf -a Heap_Corruption` | SIGSEGV | `4e01f97fb89d471ea53269afc2dd21238de943a48889ee2832cb27048744f14d` | Recovered; archived command and signal preserved |
| Binutils / `readelf` | [`Null_Pointer_1`](PoC/Binutils/readelf/Null_Pointer_1) | `./readelf -a Null_Pointer_1` | SIGSEGV | `ca447518188777625746efb1b4fbe42ff7c4024b106d2760e597f484e3a7d598` | Recovered; archived command and signal preserved |
| Binutils / `readelf` | [`Null_Pointer_2`](PoC/Binutils/readelf/Null_Pointer_2) | `./readelf -a -D Null_Pointer_2` | SIGSEGV | `493b7046c0e4db3303d8c60ba75562a4428e35785f78fc03c06ed4b5f7907e01` | Recovered; archived command and signal preserved |
| Binutils / `readelf` | [`Null_Pointer_3`](PoC/Binutils/readelf/Null_Pointer_3) | `./readelf -a Null_Pointer_3` | SIGSEGV | `2fb0671341bf825823f38315af505e76d12eb906cba3e2672b17d827aa819d1a` | Recovered; archived command and signal preserved |

## Reproduction record

The four NetCDF commands above are the exact commands recorded in the
archived report. The recovered HDF5 and Binutils files preserve their
recorded commands and hashes and are used as the PoCs for the corresponding
manuscript entries. The current h5repack replay confirms the recovered
`double_free` input under its recorded `-z descending` command; replay of
the remaining HDF5 and Binutils inputs awaits the matching instrumented
executables. The Lua PoC awaits transfer for packaging.
The archived GDB output is preserved in `Vulnerabilities.pdf`; it records
the symptom and stack for the four NetCDF cases. This artifact does not yet
contain the complete evaluated-build records, replay logs, and GDB
stack-trace deduplication record for all 11 rows. No sanitizer log is
expected because the authors used no sanitizers. Consequently the manuscript
uses the term “reported findings” and does not report a confirmed-
vulnerability count.

To complete packaging, transfer the Lua input and the authors' build,
replay, and stack-trace deduplication records. Map every finding ID to its
exact input and invocation, including the HDF5 mode differences and the
readelf signal labels in the two inventories above. Check packaged replay
commands against the evaluated builds before release. Preserve the finding
IDs and distinguish stack-trace deduplication from root-cause uniqueness.
