Validation of h5dump main-reachability sensitivity

Reproduce from the code repository:
    python3 tools/validate_h5dump_reachability.py

This is an offline audit of three completed 72-hour MFuzz trials. It does
not execute targets, change the original graphs, or rerun fuzzing.

Checks passed:
  1. SHA-256 hashes of all three marked graphs and the raw SVF graph match
     the retained graph_sources.csv inventory.
  2. Independent line parsers reproduce the production parser's nodes and
     edges. Node-positive coverage equals the production covered-node set.
  3. Independent breadth-first search reproduces NetworkX main reachability.
  4. The marked topology is the raw static graph induced on retained nodes.
  5. Full raw-static reachability omits exactly the same covered functions.
     The discrepancy is not introduced by the marked-graph node filtering.
  6. All reported counts/fractions for full and main-reachable backbones
     reproduce under NetworkX 3.4.2, Louvain resolution 1, seed 20260416.
  7. Covered-node counts match all three final 72-hour coverage checkpoints.

Exact results (trial order 1, 2, 3):
  Full graph: 5,649 nodes, 59,513 edges, 168 regions.
  Covered nodes: 1,677; 1,635; 1,674.
  Completely uncovered regions: 138; 138; 137 (82.14%; 82.14%; 81.55%).
  Uncovered singleton regions: 132; 132; 131.
  Nodes in completely uncovered regions: 152; 152; 151.
  Main-reachable graph: 3,891 nodes, 48,350 edges, 10 repartitioned regions.
  Covered nodes retained: 1,543; 1,503; 1,538.
  Covered nodes omitted: 134; 132; 136.
  Completely uncovered regions: 0/10 in all trials.
  Uncovered functions still retained: 2,348; 2,388; 2,353.

Interpretation:
  The reported percentage is the fraction of regions with zero covered
  functions, with every region receiving equal weight. It is not the
  fraction of uncovered functions. In trial 1, 138 entirely unhit regions
  contain only 152 nodes; 132 of those regions are singletons. Most of the
  3,972 uncovered functions belong to regions that also have covered nodes.
  After pruning, every one of the ten newly computed regions has some
  coverage, while 2,348 functions remain uncovered. Pruning changes the
  node set and the partition; these are not matched regions before/after.

Static-edge discrepancy:
  H5VL__native_file_open and H5FD__sec2_read have positive retained node hits
  and zero incoming edges in both the original SVF and marked graphs.
  Current local HDF5 source registers them as file-open/read callbacks:
    benchmarks/hdf5/hdf5/src/H5VLnative.c:119
    benchmarks/hdf5/hdf5/src/H5FDsec2.c:145
  Corresponding indirect dispatch appears at:
    benchmarks/hdf5/hdf5/src/H5VLcallback.c:3714
    benchmarks/hdf5/hdf5/src/H5FDint.c:267
  Source snippets and hashes are retained in audit.json. This corroborates
  the callback explanation for these concrete examples; it is not a claim
  that every omitted function has the same cause or that current source
  establishes a historical build lock.

Conclusion:
  The percentages are numerically reproducible. Their interpretation needs
  explicit region denominators and function coverage. Main-only static
  pruning is a representation-sensitivity diagnostic; it cannot establish
  that discarded functions are infeasible or that retained code is fully
  covered. Before prioritizing a cold region, inspect region size and the
  static representation of callback paths, alongside observed node hits.

Files:
  summary.csv: exact full/pruned counts for each trial.
  omitted_covered_functions.csv: every omitted covered function, hits, degrees.
  audit.json: assertions, graph hashes, environment, source evidence, limits.
