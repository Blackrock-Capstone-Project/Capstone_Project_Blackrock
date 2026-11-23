"""Baselines and model families behind one interface.

Implemented in this batch: naive_last, ma22, har (baselines) and OLS / Ridge / Lasso (linear family).
Tree families (lgbm, xgb, catboost) are registered in the configuration but not implemented yet; asking for one
raises NotImplementedError instead of silently skipping it.
"""
import warnings

import numpy as np
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import Lasso, LinearRegression, Ridge

LINEAR = ('ols', 'ridge', 'lasso')
TREES = ('lgbm', 'xgb', 'catboost')


def grid(cfg, model):
    """Hyperparameter points for a model family, in configuration order."""
    spec = cfg['models'][model]
    if model == 'ols':
        return [{}]
    if model in ('ridge', 'lasso'):
        return [{'alpha': float(a)} for a in spec['alpha']]
    raise NotImplementedError(f'model family {model!r} is not implemented in this batch')


def hp_id(hp):
    return ','.join(f'{k}={v:g}' if isinstance(v, float) else f'{k}={v}' for k, v in sorted(hp.items())) or 'default'


def make(model, hp):
    if model == 'ols':
        return LinearRegression()
    if model == 'ridge':
        return Ridge(alpha=hp['alpha'], solver='cholesky')
    if model == 'lasso':
        return Lasso(alpha=hp['alpha'], max_iter=20000, tol=1e-6, selection='cyclic', precompute=True)
    raise NotImplementedError(f'model family {model!r} is not implemented in this batch')


def fit_linear(model, hp, x, y):
    """Fit; returns (estimator, info) with convergence warnings recorded rather than hidden."""
    est = make(model, hp)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always', ConvergenceWarning)
        est.fit(x, y)
    info = dict(converged=not any(issubclass(w.category, ConvergenceWarning) for w in caught))
    if model == 'lasso':
        info['n_iter'] = int(est.n_iter_)
        info['nonzero'] = int(np.count_nonzero(est.coef_))
    return est, info


def coefficients(est, names):
    return dict(intercept=float(est.intercept_), **{n: float(c) for n, c in zip(names, est.coef_)})


def baseline_prediction(name, df, cfg):
    """naive_last and ma22 are fixed transforms of one feature (log space)."""
    col = cfg['baselines'][name]
    return df[col].to_numpy(float)
