import unittest
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from auction_models.diagnostics import compare_reproduction, profile_retest
from auction_models.experiment import sha256_file
from auction_models.io import write_json
from auction_models.full import grouped_increments


class TestProfileRetest(unittest.TestCase):
    def test_disjoint_windows_and_same_market_interval(self):
        dates = pd.bdate_range('2022-01-03', '2023-02-28')
        rows = []
        for month in ['2022-02', '2022-08', '2022-09', '2022-10']:
            for i in range(4):
                rows.append(dict(security_id=str(i), month=month, market='NYSE',
                                 interval_id=2 if i == 3 and month != '2022-02' else 1,
                                 profile_status='ok', pf_lshare=i, pf_dev_std=i * 2, pf_dev_ac1=-i))
        out = profile_retest(pd.DataFrame(rows), dates, '2022-01-01', '2023-01-01')
        first = out[(out.month == '2022-02') & (out.profile == 'pf_lshare')].iloc[0]
        self.assertGreaterEqual(first.session_lag, 126)
        self.assertEqual(first.later_month, '2022-08')
        self.assertEqual(first.n_pairs, 3)
        self.assertTrue(np.isclose(first.correlation, 1.0))
        self.assertTrue((out.session_lag >= 126).all())

    def test_end_and_invalid_profiles(self):
        dates = pd.bdate_range('2022-01-03', '2023-02-28')
        base = dict(security_id='a', market='NYSE', interval_id=1, profile_status='ok',
                    pf_lshare=1., pf_dev_std=2., pf_dev_ac1=0.)
        rows = [dict(base, month='2022-01'), dict(base, month='2022-08', profile_status='bad'),
                dict(base, month='2023-01')]
        out = profile_retest(pd.DataFrame(rows), dates, '2022-01-01', '2023-01-01')
        self.assertTrue(out.empty)

    def test_paired_increments_and_cluster_choice(self):
        frame = pd.DataFrame(dict(security_id=['a', 'b', 'c', 'd'], date=['2024-01-31'] * 4,
                                  y=[1., 1., 1., 1.], a_ma22=[3.] * 4,
                                  logmcap_lag1=[1., 2., 3., 4.], d_ma22=[1.] * 4,
                                  month_end=[True, True, False, False]))
        preds = {'D1': np.array([2.] * 4), 'D2': np.array([1.5] * 4), 'D3': np.array([1.5] * 4)}
        specs = {'D2': dict(experiment='D2', K=5), 'D3': dict(experiment='D3', K=None)}
        clusters = {3: ['0', '0', '1', '1'], 5: ['0', '1', '2', '3']}
        out = pd.DataFrame(grouped_increments(frame, preds, 'D1', specs, clusters, 3, {'market': 'NYSE'}))
        d3 = out[(out.model == 'D3') & (out.group_type == 'cluster')]
        self.assertEqual(set(d3.cluster_K), {3})
        self.assertEqual(set(d3.n), {2})
        self.assertTrue(np.allclose(d3.delta_rmse, -0.5))
        self.assertTrue(np.allclose(d3.delta_mae, -0.5))
        self.assertTrue(np.allclose(d3.delta_r2_oos, 0.1875))
        self.assertEqual(len(out[(out.model == 'D2') & (out.group_type == 'cluster')]), 4)

    def test_reproduction_separates_timing_from_model_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            roots = [Path(tmp) / 'first', Path(tmp) / 'repeat']
            for i, root in enumerate(roots):
                (root / 'selection').mkdir(parents=True)
                (root / 'final').mkdir()
                write_json(root / 'run.json', dict(run_id='same', feature_fingerprint='fp', versions={},
                                                   environment={}, git=dict(commit='abc', dirty=False)))
                write_json(root / 'selection' / 'a.json', {'NYSE': {'seconds': i, 'winner': 'D1'}})
                (root / 'final' / 'model').write_text('model' + str(i))
                names = ['selection/a.json', 'final/model']
                write_json(root / 'freeze.json', {'files': {n: sha256_file(root / n) for n in names}})
            result = compare_reproduction(*roots)
            self.assertEqual(result['timing_metadata_only'], ['selection/a.json'])
            self.assertEqual(result['substantive_or_unclassified_differences'], ['final/model'])
