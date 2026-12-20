# GraphDissect PoCs

Each packaged PoC uses the same layout:

```text
<bug-directory>/
├── input       # exact PoC input
├── run.sh      # command-line replay and GDB capture
└── report.txt  # input hash, command, and replay report
```

## Original PoCs

The recovered original inputs are packaged one per directory:

- NetCDF `ncdump`: `Netcdf/ncdump/N1-*` through `N4-*`
- HDF5 `h5repack`: `Hdf5/h5repack/HDF5-C1-*` through `HDF5-C5-*`
- HDF5 `h5dump`: `Hdf5/h5dump/GD-H5D-001` through `GD-H5D-004`
- Binutils `readelf`: `Binutils/readelf/BINUTILS-C1-*` through `BINUTILS-C5-*`

The directory names are artifact identifiers for the recovered inputs. They
do not assign the recovered HDF5 or Binutils files to a particular manuscript
finding when that mapping is not recorded in the available material.

The original finding inventory is in [`bug_report.md`](../bug_report.md).

## Supplementary Lua workload

- Lua `lua`: `Lua/lua/GD-LUA-001-excessive-computation`

  This PoC reproduces a deterministic excessive-computation timeout derived
  from `testes/big.lua`. It is classified as resource exhaustion rather than
  an interpreter memory-safety defect.

The inventory, recorded invocations, SHA-256 values, and current replay status
are in [`../bug_report.md`](../bug_report.md).

## Revision-campaign crash candidates

The revision campaigns also have one directory per representative crash:

- `Git/GD-GIT-001`
- `Hdf5/h5dump/GD-H5D-001`
- `Hdf5/h5dump/GD-H5D-002`
- `Hdf5/h5dump/GD-H5D-003`
- `Hdf5/h5dump/GD-H5D-004-tlayouto_hang`

Their source campaigns, commands, stack hashes, SHA-256 values, and GDB
results are summarized in [`../bug_report.md`](../bug_report.md) and in the
reports stored beside each PoC.
