"""`fit_daily`: the single daily fitting entry (preprocessing + clustering + model) for one market and window.

The model input matrix is built only from the configured columns of the experiment (`experiment.expand`);
other columns of the frame are never read.
"""
import time

import numpy as np

from . import cluster as clu
from .data import evaluation_sample
from .experiment import column_hash, expand
from .models import coefficients, fit_linear
from .preprocess import design_for


class MarketContext:
    """Evaluation rows of one market for a fit window [fit_start, fit_end), with K-independent profile lookup."""

    def __init__(self, cfg, daily, profiles, market, fit_start, fit_end, provenance):
        self.cfg, self.market, self.window = cfg, market, (fit_start, fit_end)
        ccfg = cfg['clustering']
        self.cols = list(ccfg['profiles'])
        if self.cols[0] != ccfg['label_order']:
            raise ValueError('the first clustering profile must be the label_order column')
        self.provenance = provenance
        self.rows = evaluation_sample(daily[daily.market == market], cfg)
        self.fit_rows = (self.rows.date >= fit_start).to_numpy() & (self.rows.date < fit_end).to_numpy()
        self.profiles = profiles
        self.fit_sample = clu.fit_sample(profiles, daily, market, fit_start, fit_end, self.cols)
        self.transform = clu.ProfileTransform(self.cols, ccfg['winsor']).fit(self.fit_sample)
        self.lookup = clu.lookup(self.rows, profiles, self.cols)
        wins = self.transform.winsorize(self.lookup)
        for c in self.cols:                                  # D3 inputs: same frozen winsorize as D2, NaN if unusable
            self.rows[c] = wins[c].to_numpy()
        self.rows['profile_lookup'] = self.lookup.profile_lookup.to_numpy()
        self.rows['pf_unavailable'] = self.rows.profile_lookup.to_numpy() != 'assigned'
        self._clusters = {}

    def cluster_model(self, k):
        if k not in self._clusters:
            ccfg = self.cfg['clustering']
            t0 = time.perf_counter()
            m = clu.ClusterModel(self.market, self.window, k, self.transform, self.fit_sample, self.cfg['seed'],
                                 ccfg['n_init'], self.provenance)
            m.seconds = time.perf_counter() - t0
            self._clusters[k] = m
        return self._clusters[k]

    def with_clusters(self, k):
        m = self.cluster_model(k)
        return clu.assign_rows(m, self.lookup), m


def fit_daily(ctx, experiment_id, k, model, hps, score_mask):
    """Fit preprocessing and `model` at each hyperparameter point on the context's fit rows.

    Returns dict(columns, column_hash, design, fits=[dict(hp, pred, info, coef)]) with predictions on
    rows where `score_mask` is True. Clustering parameters come from the frozen fit-window artifact.
    """
    cols = expand(ctx.cfg, experiment_id)
    frame = ctx.rows
    levels = ref = None
    if 'cluster_id' in cols:
        if k is None:
            raise ValueError(f'{experiment_id} needs K')
        cid, cm = ctx.with_clusters(k)
        frame = frame.assign(cluster_id=cid)
        levels, ref = clu.levels(k), cm.reference
    impute = [c for c in cols if c in ctx.cols]
    design = design_for(cols, frame.dtypes, levels, ref, impute, 'pf_unavailable')
    train = frame.loc[ctx.fit_rows]
    design.fit(train)
    x_fit, y_fit = design.transform(train), train.y.to_numpy(float)
    x_score = design.transform(frame.loc[score_mask])
    fits = []
    for hp in hps:
        t0 = time.perf_counter()
        est, info = fit_linear(model, hp, x_fit, y_fit)
        fits.append(dict(hp=hp, pred=est.predict(x_score), info=info, coef=coefficients(est, design.names),
                         seconds=time.perf_counter() - t0))
    return dict(columns=cols, column_hash=column_hash(cols), design=design.to_dict(), fits=fits)


def fit_har(ctx, score_mask):
    """HAR baseline: OLS on the fixed baseline columns, fitted on the fit rows."""
    cols = ctx.cfg['baselines']['har']
    design = design_for(cols, ctx.rows.dtypes)
    train = ctx.rows.loc[ctx.fit_rows]
    design.fit(train)
    est, info = fit_linear('ols', {}, design.transform(train), train.y.to_numpy(float))
    return dict(columns=cols, design=design.to_dict(), pred=est.predict(design.transform(ctx.rows.loc[score_mask])),
                coef=coefficients(est, design.names), info=info)
