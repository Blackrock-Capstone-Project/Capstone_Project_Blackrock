"""Full two-stage run (design M11): annual features, anchors, walk-forward isolation, g_b timing rules, freeze and the
single test evaluation. Synthetic data; a reduced grid (one structure point, one learning rate, K = 3) keeps it fast.
"""
import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from auction_models.data import feature_dir, load_intraday
from auction_models.experiment import ConfigError, ROOT, expand, load_config
from auction_models.full import (anchor_for, decide_schedule, evaluate_test, fold_name, quarter_folds,
                                 require_out_of_sample, run_full, verify_frozen)
from auction_models.seasonal import ANNUAL, add_annual, annual_position
from tests import model_helpers as mh

EXP = ROOT / 'experiments'
GIT = dict(commit='0' * 40, dirty=False)
QUIET = lambda *a: None  # noqa: E731


def small_cfgs():
    cfg = load_config(EXP / 'daily_v2.toml')
    cfg = copy.deepcopy(cfg)
    cfg['clustering']['k_candidates'] = [3]
    cfg['clustering']['n_init'] = 2
    cfg['models']['xgb']['grid'] = [{'max_depth': 3, 'min_child_weight': 10}]
    cfg['trees'].update(learning_rate=[0.1], max_rounds=[1000], patience=[50], threads=2)
    icfg = copy.deepcopy(load_config(EXP / 'intraday_v2.toml'))
    icfg['models']['lgbm']['grid'] = [{'num_leaves': 7, 'min_child_samples': 50}]
    icfg['models']['lgbm']['threads'] = 2
    return cfg, icfg


def build(root, **kw):
    mh.build(root, n=10, intraday=True, **kw)
    return Path(root)


class AnnualFeatures(unittest.TestCase):
    def test_year_boundary_and_leap_year(self):
        f = annual_position(['2024-01-01', '2024-02-29', '2024-12-31', '2025-01-01', '2025-01-02', '2025-12-31'])
        self.assertEqual(f[0], 0.0)
        self.assertAlmostEqual(f[1], 59 / 366)
        self.assertAlmostEqual(f[2], 365 / 366)
        self.assertEqual(f[3], 0.0)
        self.assertAlmostEqual(f[4], 1 / 365)
        self.assertAlmostEqual(f[5], 364 / 365)
        frame = add_annual(pd.DataFrame(dict(date=['2024-12-31', '2025-01-02', '2025-06-02', '2025-06-04'])))
        pts = frame[ANNUAL].to_numpy()
        across = np.linalg.norm(pts[0] - pts[1])           # Dec 31 -> Jan 2 (two calendar days)
        inside = np.linalg.norm(pts[2] - pts[3])           # Jun 2 -> Jun 4 (two calendar days)
        self.assertAlmostEqual(across, inside, places=3)
        self.assertTrue(np.allclose((pts ** 2).sum(axis=1), 1.0))

    def test_depends_on_date_only(self):
        a = add_annual(pd.DataFrame(dict(date=['2023-03-15', '2023-09-15'], y=[1.0, 2.0])))
        b = add_annual(pd.DataFrame(dict(date=['2023-03-15', '2023-09-15'], y=[9.0, -4.0])))
        self.assertTrue(np.array_equal(a[ANNUAL].to_numpy(), b[ANNUAL].to_numpy()))

    def test_config(self):
        cfg = load_config(EXP / 'daily_v2.toml', ROOT / 'Data' / 'features' / 'current' / 'feature_dictionary.csv') \
            if (ROOT / 'Data' / 'features' / 'current').exists() else load_config(EXP / 'daily_v2.toml')
        self.assertEqual(expand(cfg, 'D1Y'), expand(cfg, 'D1') + ANNUAL)
        self.assertEqual(cfg['selection']['experiment_order'], ['D1', 'D3', 'D2', 'D1Y'])
        self.assertEqual(cfg['family']['selection'], ['xgb'])
        self.assertNotIn('catboost', cfg['models'])
        self.assertNotIn('lgbm', cfg['models'])
        # v1 is unchanged
        v1 = load_config(EXP / 'daily_v1.toml')
        self.assertEqual(v1['selection']['experiment_order'], ['D1', 'D3', 'D2'])
        self.assertIn('catboost', v1['models'])

    def test_bad_annual_set_rejected(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            text = (EXP / 'daily_v2.toml').read_text().replace('annual = ["yr_sin", "yr_cos"]', 'annual = ["yr_sin"]')
            (tmp / 'c.toml').write_text(text)
            with self.assertRaises(ConfigError):
                load_config(tmp / 'c.toml')
        finally:
            shutil.rmtree(tmp)


class ScheduleRules(unittest.TestCase):
    def test_projection_example(self):
        cfg = load_config(EXP / 'daily_v2.toml')
        n = {'2023-07-01': 100, '2024-01-01': 100, '2024-07-01': 100, '2025-01-01': 100, '2025-07-01': 50}
        s = decide_schedule(cfg, 3 * 3600, n)              # 3h x 4.5 = 13.5h > 12h
        self.assertAlmostEqual(s['projected_s'], 13.5 * 3600)
        self.assertEqual(s['schedule'], 'annual')
        self.assertEqual(s['anchors'], ['2023-07-01', '2024-07-01', '2025-07-01'])
        self.assertEqual(decide_schedule(cfg, 3600, n)['schedule'], 'semiannual')

    def test_folds_and_anchors(self):
        cfg = load_config(EXP / 'daily_v2.toml')
        folds = quarter_folds(cfg)
        self.assertEqual(len(folds), 8)
        self.assertEqual(fold_name(folds[0][0]), '2023Q3')
        semi = cfg['rolling_origin']['anchors'][:-1]
        self.assertEqual(anchor_for('2024-04-01', semi), '2024-01-01')
        self.assertEqual(anchor_for('2023-10-01', semi), '2023-07-01')
        annual = ['2023-07-01', '2024-07-01']
        self.assertEqual(anchor_for('2024-04-01', annual), '2023-07-01')

    def test_d1y_selected_only_when_alone_within_tolerance(self):
        from auction_models.selection import select
        cfg = load_config(EXP / 'daily_v2.toml')
        def scores(r):
            rows = [dict(experiment=e, model='xgb', K=np.nan, hp_id='a', grid_index=0, rmse=v)
                    for e, v in r.items() if e != 'D2']
            rows += [dict(experiment='D2', model='xgb', K=float(k), hp_id='a', grid_index=0, rmse=r['D2'])
                     for k in [3, 5, 8, 10]]
            return pd.DataFrame(rows)
        s = select(scores(dict(D1=0.500, D3=0.4990, D2=0.4995, D1Y=0.490)), cfg)
        self.assertEqual(s['experiment']['E_star'], 'D1Y')
        self.assertIn('年度', s['experiment']['retention'])
        s = select(scores(dict(D1=0.4920, D3=0.4990, D2=0.4995, D1Y=0.490)), cfg)   # D1 within 0.5% of D1Y
        self.assertEqual(s['experiment']['E_star'], 'D1')

    def test_in_sample_yd_hat_rejected(self):
        f = pd.DataFrame(dict(date=['2024-03-29', '2024-04-01'], train_cutoff=['2024-04-01', '2024-04-01']))
        with self.assertRaises(ValueError):
            require_out_of_sample(f)
        require_out_of_sample(f.iloc[1:])


class IntradayAvailability(unittest.TestCase):
    def test_checkpoint_reads_only_its_rows(self):
        a, b = tempfile.mkdtemp(), tempfile.mkdtemp()
        try:
            build(a)
            build(b, perturb_after_checkpoint='10:00')
            fa, _ = load_intraday(feature_dir(Path(a)), 'NYSE', '10:00', '2023-07-01', '2025-07-01')
            fb, _ = load_intraday(feature_dir(Path(b)), 'NYSE', '10:00', '2023-07-01', '2025-07-01')
            pd.testing.assert_frame_equal(fa, fb)
            self.assertEqual(set(fa.checkpoint), {'10:00'})
            gb, _ = load_intraday(feature_dir(Path(b)), 'NYSE', '12:00', '2023-07-01', '2025-07-01')
            self.assertFalse(np.allclose(gb.q_b.fillna(0), load_intraday(
                feature_dir(Path(a)), 'NYSE', '12:00', '2023-07-01', '2025-07-01')[0].q_b.fillna(0)))
        finally:
            shutil.rmtree(a)
            shutil.rmtree(b)


class FullRun(unittest.TestCase):
    """One base run plus two perturbed runs (test period; from 2024-04-01)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.cfg, cls.icfg = small_cfgs()

        def go(name, **kw):
            root = build(cls.tmp / name, **kw)
            return run_full(cls.cfg, cls.icfg, data_dir=root, git=GIT, log=QUIET)
        cls.base = go('base')
        cls.ptest = go('ptest', perturb_from='2025-07-01')
        cls.pq2 = go('pq2', perturb_from='2024-04-01')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    @staticmethod
    def yhat(run, market):
        return pd.read_parquet(run / 'folds' / f'yhat_{market}.parquet')

    def test_run_never_reads_test_period(self):
        fb = json.loads((self.base / 'freeze.json').read_text())['files']
        fp = json.loads((self.ptest / 'freeze.json').read_text())['files']
        models = [f for f in fb if not f.startswith('selection/')]     # selection files carry wall times
        self.assertTrue(any(f.endswith('_xgb.json') for f in models))  # saved XGBoost models are compared
        self.assertTrue(any(f.endswith('lgbm.txt') for f in models))
        for f in models:
            self.assertEqual(fb[f], fp[f], f)
        for m in ['NYSE', 'NASDAQ']:
            pd.testing.assert_frame_equal(self.yhat(self.base, m), self.yhat(self.ptest, m))
        run = json.loads((self.base / 'run.json').read_text())
        self.assertFalse(run['test_period_read'])
        for log in run['read_log']['daily'].values():
            self.assertFalse(any(r['file'].endswith('2026.parquet') and r['opened'] for r in log))

    def test_fold_isolation_and_config_before_fold(self):
        for m in ['NYSE', 'NASDAQ']:
            a, b = self.yhat(self.base, m), self.yhat(self.pq2, m)
            early = lambda f: f[f.date < '2024-04-01'].reset_index(drop=True)  # noqa: E731
            pd.testing.assert_frame_equal(early(a), early(b))
            late = lambda f: f[f.date >= '2024-04-01'].reset_index(drop=True)  # noqa: E731
            self.assertFalse(late(a).equals(late(b)))                # the perturbation does reach later folds
            self.assertTrue((a.anchor <= a.train_cutoff).all())
            self.assertTrue((a.date >= a.train_cutoff).all())
            q2 = a[a.fold == '2024Q2']
            self.assertEqual(set(q2.anchor), {'2024-01-01'})
            self.assertEqual(set(q2.train_cutoff), {'2024-04-01'})
            for c in ['anchor', 'config_id', 'experiment', 'model', 'K', 'fit_start', 'train_cutoff', 'fold',
                      'cluster_artifact_id']:
                self.assertIn(c, a.columns)

    def test_xgboost_only_and_same_samples(self):
        sc = pd.read_csv(self.base / 'anchor_scores.csv')
        self.assertEqual(set(sc.model), {'xgb'})
        self.assertEqual(sc.groupby(['anchor', 'market']).sample_hash.nunique().max(), 1)   # D1, D1Y, D2, D3
        self.assertEqual(set(sc.experiment), {'D1', 'D2', 'D3', 'D1Y'})
        tm = json.loads((self.base / 'timing.json').read_text())
        self.assertEqual(tm['models_trained']['daily_catboost'], 0)
        self.assertEqual(tm['models_trained']['daily_lightgbm'], 0)
        self.assertGreater(tm['models_trained']['daily_xgboost'], 0)
        sel = json.loads((self.base / 'selection' / '2025-07-01.json').read_text())
        for m, rec in sel.items():
            self.assertEqual(rec['config']['model'], 'xgb')
            self.assertEqual(rec['family'], ['xgb'])
            self.assertTrue(rec['controls'])                            # linear controls reported
            self.assertTrue(all(c['role'].startswith('control') for c in rec['controls']))
        self.assertTrue((self.base / 'selection' / 'schedule.json').exists())

    def test_gb_records(self):
        gb = json.loads((self.base / 'gb' / 'gb.json').read_text())
        self.assertEqual(len(gb), 12)
        for rec in gb.values():
            self.assertIn(rec['selected'], ('linear', 'lgbm'))
            self.assertEqual(set(rec['valid_rmse']), {'B0', 'B1', 'linear', 'lgbm'})
            self.assertGreater(rec['n_train'], 0)

    def test_single_test_evaluation(self):
        run = self.tmp / 'evalcopy'
        shutil.copytree(self.base, run)
        root = self.tmp / 'base'
        tdir = evaluate_test(run, data_dir=root, git=GIT, log=QUIET)
        gb = pd.read_csv(tdir / 'test_gb.csv')
        self.assertEqual(len(gb), 12)
        self.assertTrue((gb.n > 0).all())
        tm = pd.read_csv(tdir / 'test_metrics.csv')
        self.assertEqual(tm.groupby('market').sample_hash.nunique().max(), 1)
        self.assertEqual(int(tm.c_final.sum()), 2)
        groups = pd.read_csv(tdir / 'test_groups_gb.csv')
        self.assertTrue({'month', 'quarter', 'mcap_quintile', 'activity_quintile', 'extreme_volume_expost'}
                        <= set(groups.group_type))
        with self.assertRaises(FileExistsError):
            evaluate_test(run, data_dir=root, git=GIT, log=QUIET)

    def test_tampering_detected(self):
        run = self.tmp / 'tamper'
        shutil.copytree(self.base, run)
        f = next((run / 'gb').rglob('lgbm.txt'))
        f.write_text(f.read_text() + '\n')
        with self.assertRaises(AssertionError):
            verify_frozen(run)


if __name__ == '__main__':
    unittest.main()


class CatBoostComparisonRun(unittest.TestCase):
    """Design M12: the same full procedure with CatBoost as the only daily family (daily_v2_catboost.toml)."""

    def test_config_differs_only_in_family(self):
        xg, cb = load_config(EXP / 'daily_v2.toml'), load_config(EXP / 'daily_v2_catboost.toml')
        self.assertEqual(cb['family']['selection'], ['catboost'])
        self.assertNotIn('xgb', cb['models'])
        self.assertEqual(cb['models']['catboost'], load_config(EXP / 'daily_v1.toml')['models']['catboost'])
        strip = lambda c: {k: v for k, v in c.items() if k not in ('family', 'models', 'scope', '_sources')}  # noqa: E731
        self.assertEqual(strip(xg), strip(cb))
        self.assertEqual({k: v for k, v in xg['models'].items() if k != 'xgb'},
                         {k: v for k, v in cb['models'].items() if k != 'catboost'})
        self.assertIn('AFTER the test evaluation', cb['family']['disclosure'])
        ix, ic = load_config(EXP / 'intraday_v2.toml'), load_config(EXP / 'intraday_v2_catboost.toml')
        self.assertEqual({k: v for k, v in ix.items() if k not in ('upstream', '_sources')},
                         {k: v for k, v in ic.items() if k not in ('upstream', '_sources')})

    def test_catboost_only_run_and_test_evaluation(self):
        cfg = copy.deepcopy(load_config(EXP / 'daily_v2_catboost.toml'))
        cfg['clustering']['k_candidates'] = [3]
        cfg['clustering']['n_init'] = 2
        cfg['models']['catboost']['grid'] = [{'depth': 3, 'l2_leaf_reg': 3}]
        cfg['trees'].update(learning_rate=[0.1], max_rounds=[200], patience=[20], threads=2)
        _, icfg = small_cfgs()
        icfg['upstream'] = 'daily_v2_catboost.toml'
        tmp = Path(tempfile.mkdtemp())
        try:
            root = build(tmp / 'cb')
            run = run_full(cfg, icfg, data_dir=root, git=GIT, log=QUIET)
            sc = pd.read_csv(run / 'anchor_scores.csv')
            self.assertEqual(set(sc.model), {'catboost'})
            tm = json.loads((run / 'timing.json').read_text())
            self.assertEqual(tm['models_trained']['daily_xgboost'], 0)
            self.assertEqual(tm['models_trained']['daily_lightgbm'], 0)
            self.assertGreater(tm['models_trained']['daily_catboost'], 0)
            models = [f for f in json.loads((run / 'freeze.json').read_text())['files'] if '/final/' in '/' + f]
            self.assertTrue(any(f.endswith('_catboost.cbm') for f in models))
            self.assertFalse(any(f.endswith('_xgb.json') for f in models))
            for m in ['NYSE', 'NASDAQ']:
                self.assertEqual(set(pd.read_parquet(run / 'folds' / f'yhat_{m}.parquet').model), {'catboost'})
            self.assertEqual(json.loads((run / 'run.json').read_text())['disclosure'], cfg['family']['disclosure'])
            tdir = evaluate_test(run, data_dir=root, git=GIT, log=QUIET)
            inc = pd.read_csv(tdir / 'test_increments.csv')
            self.assertTrue((inc.model.str.contains('catboost') | inc.model.str.startswith('D')).all())
            self.assertIn('D1Y_catboost', set(inc.model))
            self.assertIn('CatBoost comparison run', (tdir / 'report_test.md').read_text())
        finally:
            shutil.rmtree(tmp)
