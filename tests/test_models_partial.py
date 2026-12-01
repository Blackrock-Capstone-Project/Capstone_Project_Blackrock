"""auction_models: configuration inheritance, data restriction, preprocessing, clustering, selection, partial run."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from auction_models import cluster as clu
from auction_models.data import feature_dir, load_daily, load_profiles
from auction_models.evaluate import dm_nw, metrics, nw_bandwidth
from auction_models.experiment import ConfigError, ROOT, load_config, run_id
from auction_models.partial import LEGACY, publish, revise, run_partial, view
from auction_models.pipeline import MarketContext, fit_daily
from auction_models.preprocess import LinearDesign
from auction_models.selection import first_in_order, select, smallest_k
from tests import model_helpers as mh

EXP = ROOT / 'experiments'
GIT = dict(commit='0' * 40, dirty=False)
TEST_START = '2025-07-01'


def write(tmp, name, text):
    p = Path(tmp) / name
    p.write_text(text)
    return p


def child(tmp, body):
    shutil.copy(EXP / 'daily_v1.toml', Path(tmp) / 'daily_v1.toml')
    return write(tmp, 'child.toml', 'extends = "daily_v1.toml"\nrun_kind = "partial"\n' + body)


SCOPE = '[scope]\nmodels = ["ols", "ridge", "lasso"]\nphase = "official_selection"\nperiods = ["train", "valid"]\n'


class Config(unittest.TestCase):
    def test_partial_inherits_full_config(self):
        full = load_config(EXP / 'daily_v1.toml')
        part = load_config(EXP / 'daily_v1_prelim.toml')
        self.assertEqual(part['run_kind'], 'partial')
        self.assertEqual(part['scope']['models'], ['ols', 'ridge', 'lasso'])
        for k in ['feature_sets', 'experiment', 'clustering', 'split', 'selection', 'models', 'seed', 'baselines']:
            self.assertEqual(part[k], full[k])

    def test_override_of_definition_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = child(tmp, SCOPE + '[clustering]\nk_candidates = [3, 5]\n')
            with self.assertRaisesRegex(ConfigError, 'clustering'):
                load_config(p)

    def test_models_must_be_subset(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = child(tmp, SCOPE.replace('"lasso"]', '"lasso", "svm"]'))
            with self.assertRaisesRegex(ConfigError, 'subset'):
                load_config(p)

    def test_periods_cannot_include_test(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = child(tmp, SCOPE.replace('"valid"]', '"valid", "test"]'))
            with self.assertRaisesRegex(ConfigError, 'periods'):
                load_config(p)

    def test_run_id_distinct_from_full(self):
        full = load_config(EXP / 'daily_v1.toml')
        part = load_config(EXP / 'daily_v1_prelim.toml')
        self.assertNotEqual(run_id(full, 'fp', 'c'), run_id(part, 'fp', 'c'))

    def test_wrong_stage_and_unknown_column(self):
        from auction_features.dictionary import feature_dictionary
        d = feature_dictionary()
        with tempfile.TemporaryDirectory() as tmp:
            text = (EXP / 'daily_v1.toml').read_text()
            p = write(tmp, 'a.toml', text.replace('"quarter_end", "opex"]\ncluster', '"quarter_end", "opex", "q_b"]\ncluster'))
            with self.assertRaisesRegex(ConfigError, 'q_b'):
                load_config(p, d)
            p = write(tmp, 'b.toml', text.replace('"quarter_end", "opex"]\ncluster', '"quarter_end", "opex", "zz"]\ncluster'))
            with self.assertRaisesRegex(ConfigError, 'zz'):
                load_config(p, d)
        load_config(EXP / 'daily_v1.toml', d)


class Synthetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.base = Path(cls.tmp) / 'base'
        cls.pert = Path(cls.tmp) / 'pert'
        mh.build(cls.base)
        mh.build(cls.pert, perturb_from=TEST_START)
        cls.cfg = load_config(EXP / 'daily_v1_prelim.toml')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def context(self, root, market='NYSE', end=TEST_START, fit_end='2025-01-01'):
        fdir = feature_dir(root)
        from auction_models.partial import daily_columns
        daily, log = load_daily(fdir, market, end, daily_columns(self.cfg) + ['extra_unlisted'])
        prof, _ = load_profiles(fdir, end, self.cfg['clustering']['profiles'])
        return MarketContext(self.cfg, daily, prof, market, '2022-04-01', fit_end, {}), log

    # -------- data restriction
    def test_read_filter(self):
        fdir = feature_dir(self.base)
        daily, log = load_daily(fdir, 'NYSE', TEST_START, ['a_last'])
        self.assertLess(daily.date.max(), TEST_START)
        opened = {Path(r['file']).stem: r['opened'] for r in log}
        self.assertFalse(opened['2026'])
        self.assertTrue(opened['2025'])

    # -------- preprocessing / design
    def test_unlisted_column_ignored(self):
        ctx, _ = self.context(self.base)
        score = (ctx.rows.period == 'valid').to_numpy()
        a = fit_daily(ctx, 'D1', None, 'ridge', [{'alpha': 1.0}], score)['fits'][0]['pred']
        ctx.rows['extra_unlisted'] = np.random.default_rng(5).normal(size=len(ctx.rows)) * 100
        ctx.rows['brand_new'] = 1.0
        b = fit_daily(ctx, 'D1', None, 'ridge', [{'alpha': 1.0}], score)['fits'][0]['pred']
        np.testing.assert_array_equal(a, b)

    def test_category_absent_in_fit_rows(self):
        df = pd.DataFrame({'x': [1.0, 2, 3, 4], 'cluster_id': pd.Categorical(['0', '0', '2', 'unassigned'],
                                                                            categories=clu.levels(3))})
        d = LinearDesign(numeric=['x'], categorical={'cluster_id': (clu.levels(3), '0')}).fit(df.iloc[:2])
        self.assertEqual(d.names, ['x', 'cluster_id=1', 'cluster_id=2', 'cluster_id=unassigned'])
        self.assertEqual(d.transform(df).shape, (4, 4))

    # -------- clustering
    def test_window_isolation(self):
        a, _ = self.context(self.base)
        # perturb every daily row and profile from the fit-window end on, in a separate build
        tmp = Path(self.tmp) / 'pert_b'
        if not tmp.exists():
            mh.build(tmp, perturb_from='2025-01-01')
        c, _ = self.context(tmp)
        for k in [3, 5]:
            art_a = {k2: v for k2, v in a.cluster_model(k).artifact.items()}
            art_c = {k2: v for k2, v in c.cluster_model(k).artifact.items()}
            self.assertEqual(json.dumps(art_a, default=str), json.dumps(art_c, default=str))

    def test_assignment_constant_within_month_and_unassigned_rules(self):
        ctx, _ = self.context(self.base, market='NASDAQ')
        cid, _ = ctx.with_clusters(5)
        r = ctx.rows.assign(cluster_id=np.asarray(cid).astype(str), month=ctx.rows.date.str[:7])
        self.assertTrue((r.groupby(['security_id', 'month']).cluster_id.nunique() == 1).all())
        self.assertEqual(list(cid.categories), clu.levels(5))
        t = r[r.security_id == mh.TRANSFER]
        june = t[(t.date >= mh.TRANSFER_DATE) & (t.month == '2024-06')]
        self.assertTrue(len(june) > 0 and (june.cluster_id == 'unassigned').all())
        self.assertTrue((t[t.month == '2024-12'].cluster_id != 'unassigned').all())
        late = r[(r.security_id == mh.LATE) & (r.month == '2024-03')]
        self.assertTrue(len(late) > 0 and (late.cluster_id == 'unassigned').all())   # still in the sample

    def test_repeated_fit_identical(self):
        a, _ = self.context(self.base)
        b, _ = self.context(self.base)
        self.assertEqual(json.dumps(a.cluster_model(8).artifact), json.dumps(b.cluster_model(8).artifact))
        cl = a.cluster_model(8).centers[:, 0]
        self.assertTrue((np.diff(cl) >= 0).all())

    # -------- partial run end to end
    def test_partial_run(self):
        out_a = Path(self.tmp) / 'out_a'
        out_b = Path(self.tmp) / 'out_b'
        quiet = lambda *a: None  # noqa: E731
        ra = run_partial(EXP / 'daily_v1_prelim.toml', self.base, out_a, allow_dirty=True, git=GIT, log=quiet)
        rb = run_partial(EXP / 'daily_v1_prelim.toml', self.pert, out_b, allow_dirty=True, git=GIT, log=quiet)
        # identical except for the feature fingerprint of the synthetic builds (same seed): compare contents
        for name in ['metrics.csv', 'selection.json', 'samples.csv', 'increments.csv', 'cluster_sizes.csv',
                     'coefficients.csv', 'groups.csv', 'cluster_coverage.csv']:
            self.assertEqual((ra / name).read_text(), (rb / name).read_text(), name)
        no_time = lambda d: pd.read_csv(d / 'scores_all.csv').drop(columns='seconds')  # noqa: E731
        pd.testing.assert_frame_equal(no_time(ra), no_time(rb))
        for m in ['NYSE', 'NASDAQ']:
            pd.testing.assert_frame_equal(pd.read_parquet(ra / 'predictions' / f'{m}.parquet'),
                                          pd.read_parquet(rb / 'predictions' / f'{m}.parquet'))
        for p in sorted((ra / 'cluster').rglob('artifact.json')):
            self.assertEqual(p.read_text(), (rb / p.relative_to(ra)).read_text())
        sc = pd.read_csv(ra / 'scores_all.csv')
        self.assertEqual(sc.groupby('market').sample_hash.nunique().max(), 1)      # D1/D2/D3/baselines share rows
        self.assertTrue((sc.run_kind == 'partial').all())
        feats = json.loads((ra / 'features.json').read_text())['experiments']
        for e in feats.values():
            self.assertEqual(set(e['models'].values()), {e['column_hash']})
        self.assertEqual(len(sc[sc.experiment == 'D2']), 2 * 4 * (1 + 5 + 4))
        self.assertTrue((ra / 'PARTIAL.md').exists())
        self.assertEqual(ra.parent.name, 'partial')
        with self.assertRaises(FileExistsError):
            run_partial(EXP / 'daily_v1_prelim.toml', self.base, out_a, allow_dirty=True, git=GIT, log=quiet)
        with self.assertRaises(ValueError):
            publish(ra, Path(self.tmp) / 'results', log=quiet)          # view first
        nv = publish(ra, Path(self.tmp) / 'results_nv', log=quiet, require_viewing=False)
        self.assertFalse((nv / 'viewing.json').exists() or (ra / 'viewing.json').exists())
        self.assertIn('未记录', (nv / 'README.md').read_text())
        self.assertNotIn('viewing.json', (nv / 'LIMITATIONS.md').read_text())
        v1 = view(ra, log=quiet)
        v2 = view(ra, log=quiet)
        self.assertEqual(v1['first_viewed_at'], v2['first_viewed_at'])
        dest = publish(ra, Path(self.tmp) / 'results', log=quiet)
        self.assertFalse(list(dest.rglob('*.parquet')))
        self.assertTrue((dest / 'README.md').exists() and (dest / 'viewing.json').exists())
        # R2 vs MA22: MA22 row is 0 and the value equals 1 - SSE/SSE_MA22 from the predictions
        met = pd.read_csv(ra / 'metrics.csv')
        for m in ['NYSE', 'NASDAQ']:
            P = pd.read_parquet(ra / 'predictions' / f'{m}.parquet')
            ma = ((P['baseline_ma22_default'] - P.y) ** 2).sum()
            har = ((P['baseline_har_default'] - P.y) ** 2).sum()
            mm = met[met.market == m].set_index('model')
            self.assertEqual(mm.loc['ma22', 'r2_oos_vs_ma22'], 0.0)
            self.assertAlmostEqual(mm.loc['har', 'r2_oos_vs_ma22'], 1 - har / ma, places=9)
        self.assertNotIn('r2_oos', met.columns)

        # a legacy-schema run revised without refitting matches the native output
        legacy = Path(self.tmp) / 'legacy' / ra.name
        shutil.copytree(ra, legacy)
        inv = {v: k for k, v in LEGACY.items()}
        for f in ['scores_all.csv', 'metrics.csv', 'increments.csv']:
            df = pd.read_csv(legacy / f).drop(columns=['sse', 'r2_oos_vs_ma22'], errors='ignore').rename(columns=inv)
            df.to_csv(legacy / f, index=False, float_format='%.10g')
        before = {f: (legacy / f).read_bytes() for f in ['scores_all.csv', 'metrics.csv', 'increments.csv']}
        rev = revise(legacy, git=GIT, log=quiet)
        for f, b in before.items():
            self.assertEqual((legacy / f).read_bytes(), b)                  # originals untouched
        for f in ['scores_all.csv', 'metrics.csv', 'increments.csv']:
            a = pd.read_csv(ra / f)
            r = pd.read_csv(rev / f)
            self.assertEqual(sorted(a.columns), sorted(r.columns), f)
            pd.testing.assert_frame_equal(a[sorted(a.columns)], r[sorted(a.columns)], check_exact=False, rtol=1e-8)
        rep = (rev / 'report.md').read_text()
        self.assertIn('验证集检验的性质：探索性', rep)
        self.assertIn('R²_OOS（相对 MA22）', rep)
        self.assertIn('K（只在 D2 内部比较）', rep)
        dest = publish(legacy, Path(self.tmp) / 'results2', log=quiet)
        self.assertTrue((dest / 'REVISION.md').exists())
        self.assertIn('r2_oos_vs_ma22', (dest / 'metrics.csv').read_text())

    def test_dirty_tree_refused(self):
        with self.assertRaises(ConfigError):
            run_partial(EXP / 'daily_v1_prelim.toml', self.base, Path(self.tmp) / 'out_d',
                        git=dict(commit='x', dirty=True), log=lambda *a: None)


class Selection(unittest.TestCase):
    def test_smallest_k(self):
        k, lim = smallest_k({3: 0.5030, 5: 0.5010, 8: 0.5000, 10: 0.5004}, 0.005)
        self.assertEqual(k, 5)

    def test_experiment_order(self):
        e, cand, lim = first_in_order({'D1': 0.5020, 'D3': 0.5000, 'D2': 0.4990}, ['D1', 'D3', 'D2'], 0.005)
        self.assertAlmostEqual(lim, 0.501495)
        self.assertEqual((e, cand), ('D3', ['D3', 'D2']))

    def test_select_full_rule(self):
        cfg = load_config(EXP / 'daily_v1.toml')
        rows = []
        for m, base in [('ols', 0.0), ('ridge', -0.0001)]:
            rows.append(('D1', m, np.nan, 'a', 0.5020 + base))
            rows.append(('D3', m, np.nan, 'a', 0.5030 + base))
            for k, r in {3: 0.5030, 5: 0.5010, 8: 0.5000, 10: 0.5004}.items():
                rows.append(('D2', m, float(k), 'a', r + base))
                rows.append(('D2', m, float(k), 'b', r + 0.01))
        s = select(pd.DataFrame(rows, columns=['experiment', 'model', 'K', 'hp_id', 'rmse']), cfg)
        self.assertEqual(s['K']['K_star'], 5)
        self.assertEqual(s['experiment']['E_star'], 'D1')       # 0.5019 <= 1.005 * 0.5009
        self.assertEqual(s['model']['model'], 'ridge')


class Evaluate(unittest.TestCase):
    def test_bandwidth_and_dm(self):
        self.assertEqual(nw_bandwidth(124), 4)
        rng = np.random.default_rng(0)
        dates = np.repeat(np.arange(100), 50)
        e = rng.normal(size=5000)
        r = dm_nw(dates, e, e)
        self.assertEqual(r['mean_diff'], 0.0)
        m = metrics([1.0, 2.0, 3.0], [1.0, 2.0, 3.0], 0.0)
        self.assertEqual((m['rmse'], m['r2_oos_trainmean']), (0.0, 1.0))


if __name__ == '__main__':
    unittest.main()
