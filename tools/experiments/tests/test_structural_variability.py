"""Scientific checks for the repeated-graph analysis, without campaign data."""
from collections import Counter
from itertools import product
from pathlib import Path
from statistics import median
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analyze_structural_variability as analysis


class StructuralVariabilityTests(unittest.TestCase):
    def test_metrics_keep_isolates(self):
        result = analysis.graph_metrics({'a', 'b', 'c'}, {('a', 'b')})
        self.assertEqual(result['wcc'], 2)
        self.assertEqual(result['lcc'], 2/3)
        self.assertEqual(result['modularity'], 0)
        edgeless = analysis.graph_metrics({'a', 'b'}, set())
        self.assertEqual(edgeless['wcc'], 2)
        self.assertEqual(edgeless['lcc'], .5)
        self.assertEqual(edgeless['modularity'], 0)

    def test_modularity_known_partition(self):
        # Two disconnected triangles have Q=1/2 with their optimal partition.
        edges = {('a','b'), ('b','c'), ('c','a'), ('d','e'), ('e','f'), ('f','d')}
        result = analysis.graph_metrics(set('abcdef'), edges)
        self.assertEqual(result['lcc'], .5)
        self.assertEqual(result['wcc'], 2)
        self.assertAlmostEqual(result['modularity'], .5)

    def test_attribution_and_static_induction_are_distinct(self):
        large = (1 << 65) | 1
        text = '\n'.join([
            f'a [label="(mask={large:b}) (HitNum=2)"];',
            f'b [label="(mask={large:b}) (HitNum=3)"];',
            'c [label="(mask=1) (HitNum=1)"];',
            'a -> b[label="(mask=1) (HitNum=1)"];',
            'b -> c[label="(mask=0) (HitNum=0)"];',
        ])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'graph.dot'
            path.write_text(text)
            graphs, covered, exclusions = analysis.parse(path, {1,66})
            self.assertEqual(exclusions, [])
            self.assertEqual(covered, 3)
            self.assertEqual(graphs['static_induced'][66][1], {('a','b')})
            self.assertEqual(graphs['observed_edges'][66][1], set())
            self.assertEqual(graphs['static_induced'][1][1], {('a','b'),('b','c')})
            self.assertEqual(graphs['observed_edges'][1][1], {('a','b')})

    def test_missing_endpoint_attribution_is_filtered_and_recorded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'graph.dot'
            path.write_text('a [label="(mask=1) (HitNum=1)"];\n'
                            'b [label="(mask=10) (HitNum=1)"];\n'
                            'a -> b[label="(mask=1) (HitNum=1)"];\n')
            graphs, _, exclusions = analysis.parse(path, {1,2})
            self.assertEqual(graphs['observed_edges'][1][1], set())
            self.assertEqual(len(exclusions), 1)
            self.assertEqual(exclusions[0]['driver_id'], 1)
            self.assertFalse(exclusions[0]['target_attributed'])

    def test_bootstrap_matches_all_ordered_resamples(self):
        for values in ([1], [0,2], [-1,0,3], [1,1,2,5]):
            distribution = Counter(median(draw) for draw in product(values, repeat=len(values)))
            total = len(values)**len(values)
            expected = []
            for percentile in [.025,.975]:
                count = 0
                for value, frequency in sorted(distribution.items()):
                    count += frequency
                    if count >= percentile*total:
                        expected.append(value)
                        break
            self.assertEqual(analysis.bootstrap_interval(values), tuple(expected))

    def test_sample_variance_and_iou(self):
        summary = analysis.describe([1,2,3])
        self.assertEqual(summary['variance'], 1)
        self.assertEqual(summary['sd'], 1)
        self.assertEqual(analysis.iou({1,2},{2,3}), 1/3)
        self.assertEqual(analysis.iou(set(),set()), 0)


if __name__ == '__main__':
    unittest.main()
