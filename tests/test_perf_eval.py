"""Synthetic tests for the supplementary forecast evaluation (auction_models/perf_eval.py). No real data."""
import math
import unittest

import numpy as np
import pandas as pd

from auction_models import perf_eval as pe


def log1p(v):
    return np.log1p(np.asarray(v, float))


class RatioMetrics(unittest.TestCase):
    def test_threshold_boundaries_inclusive_and_strict(self):
        v = np.array([100., 100., 100., 100., 100., 100.])
        vh = np.array([120., 80., 150., 50., 151., 121.])    # +20%, -20%, +50%, -50%, +51%, +21%
        r = pe.ratio_metrics(log1p(v), log1p(vh))
        # exact boundaries survive the log1p/expm1 round trip through the fixed EPS tolerance
        self.assertEqual(r['n_valid'], 6)
        self.assertEqual(r['accurate_20_n'], 2)           # |rel| <= 0.20: +20%, -20%
        self.assertEqual(r['rough_50_n'], 5)              # plus +50%, -50%, +21%
        self.assertEqual(r['severe_over_50_n'], 1)        # only +51%; +50% is not > 50%
        self.assertEqual(r['part_over_6pct_n'], 3)        # +50%, +51%, +21% exceed 6%; exactly +20% does not

    def test_zero_actual_excluded_and_counted(self):
        y = log1p([0., 10., 0., 20.])
        p = log1p([5., 10., 0., 20.])
        r = pe.ratio_metrics(y, p)
        self.assertEqual(r['n_rows'], 4)
        self.assertEqual(r['n_valid'], 2)
        self.assertEqual(r['n_zero_or_invalid_actual'], 2)
        self.assertAlmostEqual(r['coverage'], 0.5)
        self.assertEqual(r['accurate_20_n'], 2)

    def test_negative_log_prediction_clipped_to_zero_volume(self):
        v, n = pe.to_volume([-0.5, 0.0, 1.0])
        self.assertEqual(n, 1)
        self.assertEqual(v[0], 0.0)
        r = pe.ratio_metrics(log1p([10.]), [-0.5])
        self.assertEqual(r['n_pred_clipped'], 1)
        self.assertEqual(r['severe_under_50_n'], 1)

    def test_participation_equals_order_share_when_exact(self):
        y = log1p([1000., 5000.])
        r = pe.ratio_metrics(y, y)
        self.assertAlmostEqual(r['part_p50'], 0.05, places=9)
        self.assertEqual(r['part_over_6pct_n'], 0)


class Comparisons(unittest.TestCase):
    def test_oos_r2_and_rmse_change(self):
        y = np.array([1., 2., 3., 4.])
        base = y + 2.0
        model = y + 1.0
        c = pe.oos_comparison(y, model, base)
        self.assertAlmostEqual(c['r2_oos'], 1 - 4 / 16)
        self.assertAlmostEqual(c['rmse_pct_change'], -50.0)
        self.assertAlmostEqual(c['mae_pct_change'], -50.0)
        self.assertAlmostEqual(pe.oos_comparison(y, base, base)['r2_oos'], 0.0)

    def test_holm(self):
        adj = pe.holm([0.01, 0.04, 0.03])
        np.testing.assert_allclose(adj, [0.03, 0.06, 0.06])


class RankIC(unittest.TestCase):
    def test_perfect_constant_and_small_sessions(self):
        n = 40
        dates = ['d1'] * n + ['d2'] * n + ['d3'] * 10
        real = np.r_[np.arange(n), np.arange(n), np.arange(10)].astype(float)
        pred = np.r_[np.arange(n), np.full(n, 3.0), np.arange(10)].astype(float)
        ic = pe.daily_rank_ic(dates, pred, real, min_n=30)
        self.assertAlmostEqual(ic.loc['d1', 'ic'], 1.0)
        self.assertEqual(ic.loc['d2', 'status'], 'constant')
        self.assertTrue(math.isnan(ic.loc['d2', 'ic']))
        self.assertEqual(ic.loc['d3', 'status'], 'too_few')
        s = pe.ic_summary(ic)
        self.assertEqual((s['sessions_valid'], s['sessions_constant'], s['sessions_too_few']), (1, 1, 1))

    def test_ties_use_average_ranks(self):
        dates = ['d'] * 4
        pred, real = [1., 1., 2., 3.], [1., 2., 3., 4.]
        ic = pe.daily_rank_ic(dates, pred, real, min_n=2)
        from scipy.stats import spearmanr
        self.assertAlmostEqual(ic.loc['d', 'ic'], spearmanr(pred, real).correlation)

    def test_abnormal_ic_removes_level_effect(self):
        rng = np.random.default_rng(0)
        n, t = 200, 30
        dates = np.repeat(np.arange(t), n)
        size = np.tile(np.linspace(0, 10, n), t)                # persistent level differences
        ma22 = size + rng.normal(0, 0.01, n * t)
        y = size + rng.normal(0, 1, n * t)                     # abnormal part is pure noise
        pred = size + rng.normal(0, 1, n * t)                  # forecast of the abnormal part is unrelated
        lev = pe.daily_rank_ic(dates, pred, y)
        ab = pe.daily_rank_ic(dates, pred - ma22, y - ma22)
        self.assertGreater(lev.ic.mean(), 0.8)
        self.assertLess(abs(ab.ic.mean()), 0.05)


class Bootstrap(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(1)
        self.t, self.n = 60, 50
        self.dates = np.repeat([f'2024-{i:03d}' for i in range(self.t)], self.n)
        self.y = rng.normal(0, 1, self.t * self.n)
        self.a = self.y + rng.normal(0, 0.5, self.y.size)
        self.b = self.y + rng.normal(0, 1.0, self.y.size)

    def test_block_indices_are_whole_contiguous_blocks(self):
        rng = np.random.default_rng(0)
        idx = pe.block_indices(10, 4, 3, rng)
        self.assertEqual(idx.shape, (3, 10))
        for row in idx:
            for s in range(0, 8, 4):
                blk = row[s:s + 4]
                self.assertTrue(all((blk[i + 1] - blk[i]) % 10 == 1 for i in range(3)))

    def test_paired_draws_and_point_estimate(self):
        stats = pe.session_stats(self.dates, self.y, {'a': self.a, 'b': self.b})
        self.assertEqual(int(stats.n.sum()), self.y.size)
        rows = pe.bootstrap(stats, {}, [('a', 'b')], length=5, n_boot=300, seed=7)
        r = {x['statistic']: x for x in rows}
        direct = pe.oos_comparison(self.y, self.a, self.b)
        self.assertAlmostEqual(r['rmse_pct_change']['estimate'], direct['rmse_pct_change'], places=9)
        self.assertAlmostEqual(r['r2_oos']['estimate'], direct['r2_oos'], places=9)
        self.assertLess(r['rmse_pct_change']['ci_high'], 0)
        # identical model and baseline: every paired draw is exactly zero
        same = {x['statistic']: x for x in pe.bootstrap(stats, {}, [('a', 'a')], length=5, n_boot=50, seed=7)}
        self.assertEqual(same['rmse_pct_change']['ci_low'], 0.0)
        self.assertEqual(same['rmse_pct_change']['ci_high'], 0.0)

    def test_seed_reproducible(self):
        stats = pe.session_stats(self.dates, self.y, {'a': self.a, 'b': self.b})
        r1 = pe.bootstrap(stats, {}, [('a', 'b')], length=10, n_boot=100, seed=3)
        r2 = pe.bootstrap(stats, {}, [('a', 'b')], length=10, n_boot=100, seed=3)
        self.assertEqual([x['ci_low'] for x in r1], [x['ci_low'] for x in r2])

    def test_ic_difference_and_invalid_sessions(self):
        stats = pe.session_stats(self.dates, self.y, {'a': self.a, 'b': self.b})
        ia = pe.daily_rank_ic(self.dates, self.a, self.y).ic
        ib = pe.daily_rank_ic(self.dates, self.b, self.y).ic
        ib.iloc[0] = np.nan                                     # an invalid session is dropped from the pair only
        rows = pe.bootstrap(stats, {'ic': (ia, ib)}, [('a', 'b')], length=5, n_boot=200, seed=1)
        r = {x['statistic']: x for x in rows}
        self.assertAlmostEqual(r['ic_diff']['estimate'], float((ia - ib).dropna().mean()))
        self.assertAlmostEqual(r['ic_mean_model']['estimate'], float(ia.mean()))
        self.assertGreater(r['ic_diff']['ci_low'], 0)


class Calibration(unittest.TestCase):
    def test_mz_recovers_ideal_and_biased(self):
        rng = np.random.default_rng(2)
        t, n = 80, 40
        dates = np.repeat(np.arange(t), n)
        p = rng.normal(5, 2, t * n)
        y = p + rng.normal(0, 0.5, t * n)
        r = pe.mincer_zarnowitz(dates, y, p)
        self.assertAlmostEqual(r['beta'], 1.0, delta=0.02)
        self.assertGreater(r['wald_p'], 0.001)
        r2 = pe.mincer_zarnowitz(dates, y, 0.8 * p + 1)
        self.assertLess(r2['wald_p'], 1e-6)

    def test_nw_mean_test(self):
        r = pe.nw_mean_test(np.r_[np.full(50, 0.1), np.full(50, 0.3)] + np.tile([0.01, -0.01], 50))
        self.assertAlmostEqual(r['mean'], 0.2)
        self.assertLess(r['p_value'], 0.05)


if __name__ == '__main__':
    unittest.main()
