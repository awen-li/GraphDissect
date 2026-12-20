"""Compare greedy and Louvain partitions on the same RQ3 graphs."""
from concurrent.futures import ProcessPoolExecutor
from statistics import mean

import networkx as nx
from analyze_structural_variability import OUT, ROOT, digest, parse, read_csv, write_csv


def compare(source):
    path = ROOT / source['path']
    assert digest(path) == source['sha256']
    exe = path.parents[2].name
    trial = int(path.parent.name.split('-')[-1])
    rows = [r for r in read_csv(OUT / 'drivers.csv')
            if r['variant'] == 'static_induced' and r['executable'] == exe
            and int(r['trial']) == trial]
    views = parse(path, {int(r['driver_id']) for r in rows})[0]['static_induced']
    cache = {}
    for row in rows:
        nodes, edges = views[int(row['driver_id'])]
        assert (len(nodes), len(edges)) == (int(row['nodes']), int(row['edges']))
        key = frozenset(nodes), frozenset(edges)
        if key not in cache:
            graph = nx.Graph()
            graph.add_nodes_from(sorted(nodes))
            graph.add_edges_from(sorted(edges))
            cache[key] = [
                nx.community.modularity(graph, nx.community.louvain_communities(
                    graph, weight=None, seed=seed), weight=None) if edges else 0.0
                for seed in range(5)]
        row.update({f'seed_{i}': q for i, q in enumerate(cache[key])})
        row['louvain'] = mean(cache[key])
    return rows


if __name__ == '__main__':
    with ProcessPoolExecutor(6) as pool:
        sources = [s for s in read_csv(OUT / 'sources.csv') if s['path'].endswith('.dot')]
        data = [r for group in pool.map(compare, sources) for r in group]
    assert len({(r['executable'], r['trial'], r['driver_id']) for r in data}) == 615
    write_csv(OUT / 'driver_modularity.csv', data)
    print(nx.__version__, sum(int(r['edges']) == 0 for r in data))
    for exe in sorted({r['executable'] for r in data}):
        rows = [r for r in data if r['executable'] == exe]
        print(exe, mean(float(r['modularity']) for r in rows), mean(r['louvain'] for r in rows))
