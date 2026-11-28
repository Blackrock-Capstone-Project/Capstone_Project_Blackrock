"""auction_models tree families (design M7b) and runtime progress (design M7c)."""
import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from auction_models.data import feature_dir, load_daily, load_profiles
from auction_models.experiment import ConfigError, ROOT, load_config, scaled
from auction_models.models import TREES, TreeModel, fit_tree, grid, rounds, stop_reason
from auction_models.partial import daily_columns, run_partial
from auction_models.pipeline import MarketContext, fit_daily, tree_inputs
from auction_models.preprocess import tree_design_for
from auction_models.progress import Interrupted, Progress, Unit
from tests import model_helpers as mh

EXP = ROOT / 'experiments'
GIT = dict(commit='0' * 40, dirty=False)
TEST_START = '2025-07-01'
QUIET = lambda *a: None  # noqa: E731
LEVELS = ['0', '1', '2', '3', 'unassigned']        # '3' never occurs in the data below


def cfg_full():
    return load_config(EXP / 'daily_v1.toml')


def toy(n=3000, seed=0, signal=1.0):
    rng = np.random.default_rng(seed)
    df = pd.DataFrame(dict(a=rng.normal(size=n), p=np.where(rng.random(n) < .2, np.nan, rng.normal(size=n)),
                           b=rng.random(n) > .5, dow=rng.integers(0, 5, n),
                           cluster_id=rng.choice(['0', '1', '2', 'unassigned'], n)))
    y = signal * (df.a + .5 * (df.cluster_id == '1') + .2 * df.dow) + rng.normal(size=n)
    design = tree_design_for(['a', 'p', 'b', 'dow', 'cluster_id'], df.dtypes, LEVELS, nan_ok=['p'])
    return df, y.to_numpy(), design


def split(df, y, design, lib, cut=2000):
    return design.frame(df[:cut], lib), y[:cut], design.frame(df[cut:], lib), y[cut:]


def with_trees(cfg, **trees):
    c = copy.deepcopy(cfg)
    c['trees'].update(trees)
    return c


class TreeConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.text = (EXP / 'daily_v1.toml').read_text()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def load(self, text):
        p = Path(self.tmp) / 'c.toml'
        p.write_text(text)
        return load_config(p)

    def test_registered_values(self):
        t = cfg_full()['trees']
        self.assertEqual(t['learning_rate'], [0.03, 0.05, 0.10])
        self.assertEqual(t['max_rounds'], [3334, 2000, 1000])
        self.assertEqual(t['patience'], [167, 100, 50])
        self.assertEqual([scaled(100, x) for x in t['learning_rate']], [3334, 2000, 1000])
        self.assertEqual(len(grid(cfg_full(), 'lgbm')), 12)
        self.assertEqual(len(grid(cfg_full(), 'xgb')), 6)
        self.assertEqual(rounds(cfg_full(), 0.03), (3334, 167))

    def test_rule_mismatch_rejected(self):
        with self.assertRaisesRegex(ConfigError, 'ceil'):
            self.load(self.text.replace('max_rounds = [3334, 2000, 1000]', 'max_rounds = [2000, 2000, 1000]'))

    def test_catboost_threshold_rejected(self):
        with self.assertRaisesRegex(ConfigError, 'one_hot_max_size'):
            self.load(self.text.replace('one_hot_max_size = 11', 'one_hot_max_size = 10'))

    def test_lgbm_histogram_mode_required(self):
        with self.assertRaisesRegex(ConfigError, 'force_row_wise'):
            self.load(self.text.replace('force_row_wise = true', 'force_row_wise = false'))

    def test_scalar_learning_rate_in_model_rejected(self):
        with self.assertRaisesRegex(ConfigError, 'grid and params'):
            self.load(self.text.replace('params = {tree_method = "hist"}',
                                        'params = {tree_method = "hist"}\nlearning_rate = 0.05'))


class StopRules(unittest.TestCase):
    def test_stop_reason(self):
        self.assertEqual(stop_reason(2000, 1950, 100), 'max_rounds')      # cap reached before patience ran out
        self.assertEqual(stop_reason(2000, 2000, 100), 'max_rounds')
        self.assertEqual(stop_reason(450, 400, 50), 'patience')

    def test_cap_and_patience_recorded(self):
        df, y, d = toy(signal=1.0)
        cap = with_trees(cfg_full(), max_rounds=[3334, 2000, 15], patience=[167, 100, 20])  # lr 0.10: 15 rounds
        noise_df, noise_y, _ = toy(seed=1, signal=0.0)
        for lib in TREES:
            hp = grid(cap, lib)[-1]
            self.assertEqual(hp['learning_rate'], 0.10)
            m, info = fit_tree(cap, lib, hp, d, *split(df, y, d, lib))
            self.assertEqual(info['n_rounds_run'], 15, lib)
            self.assertEqual(info['stop_reason'], 'max_rounds', lib)
            self.assertTrue(info['hit_cap'], lib)
            self.assertEqual(m.num_trees(), info['best_n_trees'])
            m, info = fit_tree(cfg_full(), lib, hp, d, *split(noise_df, noise_y, d, lib))
            self.assertEqual(info['stop_reason'], 'patience', lib)
            self.assertFalse(info['hit_cap'])
            self.assertEqual(info['n_rounds_run'] - info['best_n_trees'], 50, lib)

    def test_truncation_matches_best_model_and_fixed_refit(self):
        df, y, d = toy()
        for lib in TREES:
            hp = grid(cfg_full(), lib)[-1]
            xf, yf, xe, ye = split(df, y, d, lib)
            m, info = fit_tree(cfg_full(), lib, hp, d, xf, yf, xe, ye)
            self.assertEqual(m.num_trees(), info['best_n_trees'], lib)
            ref, rinfo = fit_tree(cfg_full(), lib, hp, d, xf, yf, n_trees=info['best_n_trees'])
            self.assertFalse(rinfo['eval_set'])
            self.assertEqual(rinfo['mode'], 'fixed_trees')
            self.assertEqual(ref.num_trees(), info['best_n_trees'])
            np.testing.assert_array_equal(ref.predict(xe), m.predict(xe), err_msg=lib)

    def test_fixed_refit_count_and_learning_rate(self):
        df, y, d = toy()
        for lib in TREES:
            hp = dict(grid(cfg_full(), lib)[0], learning_rate=0.03)
            m, info = fit_tree(cfg_full(), lib, hp, d, d.frame(df, lib), y, n_trees=37)
            self.assertEqual(m.num_trees(), 37, lib)
            self.assertEqual(info['learning_rate'], 0.03)

    def test_both_or_neither_mode_rejected(self):
        df, y, d = toy()
        with self.assertRaises(ValueError):
            fit_tree(cfg_full(), 'lgbm', grid(cfg_full(), 'lgbm')[0], d, d.frame(df, 'lgbm'), y)


class Categories(unittest.TestCase):
    def test_outside_fixed_set_raises(self):
        df, y, d = toy()
        for lib in TREES:
            bad = df.copy()
            bad.loc[5, 'dow'] = 5
            with self.assertRaisesRegex(ValueError, 'dow'):
                d.frame(bad, lib)
            bad = df.copy()
            bad.loc[5, 'cluster_id'] = '12'
            with self.assertRaisesRegex(ValueError, 'cluster_id'):
                d.frame(bad, lib)

    def test_empty_level_allowed_and_recorded(self):
        df, y, d = toy()
        self.assertEqual(d.empty_levels(df)['cluster_id'], ['3'])
        self.assertEqual(d.empty_levels(df)['dow'], [])
        for lib in TREES:
            fit_tree(cfg_full(), lib, grid(cfg_full(), lib)[-1], d, *split(df, y, d, lib))

    def test_catboost_threshold_guard(self):
        df, y, d = toy()
        big = tree_design_for(['a', 'cluster_id'], df.dtypes, [str(i) for i in range(11)] + ['unassigned'])
        with self.assertRaisesRegex(ValueError, 'one_hot_max_size'):
            fit_tree(cfg_full(), 'catboost', grid(cfg_full(), 'catboost')[-1], big, *split(df, y, big, 'catboost'))

    def test_native_categorical_not_numeric(self):
        df, y, d = toy()
        f = d.frame(df, 'lgbm')
        self.assertEqual(str(f.cluster_id.dtype), 'category')
        self.assertEqual(list(f.cluster_id.cat.categories), LEVELS)
        self.assertEqual(list(f.dow.cat.categories), ['0', '1', '2', '3', '4'])
        self.assertEqual(d.frame(df, 'catboost').cluster_id.dtype, object)

    def test_save_reload_and_subset_prediction(self):
        df, y, d = toy()
        for lib in TREES:
            xf, yf, xe, ye = split(df, y, d, lib)
            m, _ = fit_tree(cfg_full(), lib, grid(cfg_full(), lib)[-1], d, xf, yf, xe, ye)
            p = m.predict(xe)
            with tempfile.TemporaryDirectory() as tmp:
                m.save(Path(tmp) / 'm')
                r = TreeModel.load(Path(tmp) / 'm')
                np.testing.assert_array_equal(r.predict(xe), p, err_msg=lib)
                self.assertEqual(r.structure_hash(), m.structure_hash())
            # rows with only some categories present predict exactly as within the full frame
            sub = df[2000:].reset_index(drop=True)
            only = (sub.cluster_id == '2').to_numpy()
            np.testing.assert_array_equal(m.predict(d.frame(sub[only], lib)), p[only], err_msg=lib)

    def test_repeat_fit_identical(self):
        df, y, d = toy()
        for lib in TREES:
            a, _ = fit_tree(cfg_full(), lib, grid(cfg_full(), lib)[0], d, *split(df, y, d, lib))
            b, _ = fit_tree(cfg_full(), lib, grid(cfg_full(), lib)[0], d, *split(df, y, d, lib))
            self.assertEqual(a.structure_hash(), b.structure_hash(), lib)


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.base = Path(cls.tmp) / 'base'
        cls.pert = Path(cls.tmp) / 'pert'
        mh.build(cls.base, n=6)
        mh.build(cls.pert, n=6, perturb_from=TEST_START)
        shutil.copy(EXP / 'daily_v1.toml', Path(cls.tmp) / 'daily_v1.toml')
        cls.cfg_path = Path(cls.tmp) / 'trees.toml'
        cls.cfg_path.write_text('extends = "daily_v1.toml"\nrun_kind = "partial"\n[scope]\n'
                                'models = ["ols", "xgb"]\nphase = "official_selection"\nperiods = ["train", "valid"]\n')
        cls.lin_path = Path(cls.tmp) / 'lin.toml'
        cls.lin_path.write_text(cls.cfg_path.read_text().replace('["ols", "xgb"]', '["ols", "ridge"]'))
        cls.cfg = load_config(cls.cfg_path)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def context(self, root):
        fdir = feature_dir(root)
        daily, _ = load_daily(fdir, 'NYSE', TEST_START, daily_columns(self.cfg))
        prof, _ = load_profiles(fdir, TEST_START, self.cfg['clustering']['profiles'])
        return MarketContext(self.cfg, daily, prof, 'NYSE', '2022-04-01', '2025-01-01', {})

    def test_same_columns_across_families_and_es_rows(self):
        ctx = self.context(self.base)
        score = (ctx.rows.period == 'valid').to_numpy()
        lin = fit_daily(ctx, 'D2', 3, 'ols', [{}], score)
        tr = fit_daily(ctx, 'D2', 3, 'xgb', grid(self.cfg, 'xgb')[-1:], score, es_mask=score)
        self.assertEqual(lin['column_hash'], tr['column_hash'])
        self.assertEqual(tr['fits'][0]['info']['mode'], 'early_stopping')
        with self.assertRaisesRegex(ValueError, 'overlap'):
            tree_inputs(ctx, 'D2', 3, 'xgb', score, es_mask=np.ones(len(score), bool))
        ref = fit_daily(ctx, 'D2', 3, 'xgb', grid(self.cfg, 'xgb')[-1:], score,
                        n_trees=[tr['fits'][0]['info']['best_n_trees']])
        np.testing.assert_array_equal(ref['fits'][0]['pred'], tr['fits'][0]['pred'])

    def test_partial_run_with_trees_isolated_from_test_rows(self):
        lines = []
        ra = run_partial(self.cfg_path, self.base, Path(self.tmp) / 'oa', allow_dirty=True, git=GIT, log=lines.append,
                         calibration=False)
        rb = run_partial(self.cfg_path, self.pert, Path(self.tmp) / 'ob', allow_dirty=True, git=GIT, log=QUIET,
                         calibration=False)
        for name in ['metrics.csv', 'early_stopping.csv', 'increments.csv']:
            a, b = pd.read_csv(ra / name), pd.read_csv(rb / name)
            a, b = (x.drop(columns=[c for c in ['seconds'] if c in x]) for x in (a, b))
            pd.testing.assert_frame_equal(a, b, obj=name)
        sel = json.loads((ra / 'selection.json').read_text())['markets']['NYSE']
        self.assertEqual(set(sel['by_family']), {'linear', 'xgb'})
        es = pd.read_csv(ra / 'early_stopping.csv')
        self.assertEqual(len(es), 2 * 6 * 6)                            # markets x (D1, D3, D2xK4) x xgb grid
        self.assertTrue(set(es.stop_reason) <= {'patience', 'max_rounds'})
        self.assertTrue((es.hit_cap == (es.stop_reason == 'max_rounds')).all())
        self.assertIn('树模型早停记录', (ra / 'report.md').read_text())
        self.assertIn('早停乐观偏差', (ra / 'report.md').read_text())
        run = json.loads((ra / 'run.json').read_text())
        self.assertEqual(run['environment']['tree_threads'], 10)
        self.assertIn('xgboost', run['versions'])
        # progress: plan first, then only counts and timings
        self.assertTrue(any(line.startswith('plan: ') for line in lines[:3]))
        self.assert_no_metrics(lines, ra)

    def assert_no_metrics(self, lines, run_dir):
        banned = ['rmse', 'mae', 'r2', 'best_n_trees', 'n_rounds', 'stop_reason', 'hit_cap', 'patience', 'E*', 'K*']
        text = '\n'.join(lines).lower()
        for b in banned:
            self.assertNotIn(b.lower(), text, b)
        for line in (run_dir / 'progress.jsonl').read_text().splitlines():
            rec = json.loads(line)
            self.assertLessEqual(set(rec), {'time', 'unit', 'family', 'market', 'seconds', 'resumed', 'done', 'total',
                                            'elapsed_s', 'remaining_est_s'})

    def test_resume_after_interruption(self):
        oa, ob = Path(self.tmp) / 'ra', Path(self.tmp) / 'rb'
        full = run_partial(self.lin_path, self.base, oa, allow_dirty=True, git=GIT, log=QUIET, calibration=False)
        with self.assertRaises(Interrupted):
            run_partial(self.lin_path, self.base, ob, allow_dirty=True, git=GIT, log=QUIET, calibration=False,
                        _interrupt_after=7)
        lines = []
        resumed = run_partial(self.lin_path, self.base, ob, allow_dirty=True, git=GIT, log=lines.append,
                              calibration=False)
        self.assertTrue(any('resuming' in x for x in lines))
        self.assertGreaterEqual(sum('(resumed)' in x for x in lines), 7)
        for f in sorted((full / 'predictions').glob('*.parquet')):
            pd.testing.assert_frame_equal(pd.read_parquet(f), pd.read_parquet(resumed / 'predictions' / f.name))
        for name in ['metrics.csv', 'increments.csv', 'selection.json', 'cluster_sizes.csv']:
            if name.endswith('.json'):
                self.assertEqual((full / name).read_text(), (resumed / name).read_text())
            else:
                a, b = pd.read_csv(full / name), pd.read_csv(resumed / name)
                pd.testing.assert_frame_equal(a.drop(columns=['seconds'], errors='ignore'),
                                              b.drop(columns=['seconds'], errors='ignore'), obj=name)
        self.assertFalse((resumed / 'units').exists())


class ProgressMath(unittest.TestCase):
    def test_remaining_uses_family_correction(self):
        units = [Unit('a', 'lgbm', 'X', 20, 10), Unit('b', 'lgbm', 'X', 20, 10), Unit('c', 'xgb', 'X', 0, 0)]
        lines = []
        with tempfile.TemporaryDirectory() as tmp:
            clock = iter([0.0, 5.0, 25.0])
            p = Progress(units, Path(tmp) / 'p.jsonl', lines.append, clock=lambda: next(clock))
            p.start()
            self.assertIn('median ~0m20s', lines[0])
            p.done('a', 20.0)                       # twice the estimate -> lgbm factor 2; xgb uncalibrated: mean
            self.assertAlmostEqual(p.remaining(), 10 * 2 + 20.0)
            p.done('b', 20.0)
            self.assertAlmostEqual(p.remaining(), 20.0)


if __name__ == '__main__':
    unittest.main()
