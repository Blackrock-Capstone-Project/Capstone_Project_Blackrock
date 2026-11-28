"""Baselines and model families behind one interface.

Baselines naive_last, ma22, har; linear family OLS / Ridge / Lasso; tree families LightGBM, XGBoost, CatBoost.

Tree rules (design M7b): the grid is structure x learning rate; max_rounds and patience come from [trees] (scaled by
1/lr). Two fit modes: early stopping on given inner-validation rows (selection), or a fixed number of trees without
an eval set (refits). `best_n_trees` is always the number of trees used (1-based) - LightGBM best_iteration is
1-based, XGBoost best_iteration and CatBoost get_best_iteration() are 0-based. Every early-stopped fit records
n_rounds_run, best_n_trees, stop_reason (patience | max_rounds) and hit_cap = (stop_reason == max_rounds).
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
    if model in TREES:
        return [dict(s, learning_rate=float(lr)) for s in spec['grid'] for lr in cfg['trees']['learning_rate']]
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


# ---------------------------------------------------------------- tree families

import hashlib
import json
import tempfile
from pathlib import Path


def rounds(cfg, lr):
    """(max_rounds, patience) registered for a learning rate."""
    t = cfg['trees']
    i = [float(x) for x in t['learning_rate']].index(float(lr))
    return int(t['max_rounds'][i]), int(t['patience'][i])


def stop_reason(n_rounds_run, best_n_trees, patience):
    """'patience' when the fit stopped because `patience` rounds passed without improvement, else 'max_rounds'.

    Reaching max_rounds while the best round is less than `patience` rounds back is a cap hit even when the best
    round is not the last one (e.g. 2000 run, best 1950, patience 100).
    """
    return 'patience' if n_rounds_run - best_n_trees >= patience else 'max_rounds'


def _structure(hp):
    return {k: v for k, v in hp.items() if k != 'learning_rate'}


class TreeModel:
    """A fitted tree model truncated to `n_trees`; predicts from a TreeDesign frame of the same library."""

    def __init__(self, library, est, n_trees, cat_features):
        self.library, self.est, self.n_trees, self.cat_features = library, est, int(n_trees), list(cat_features)

    def predict(self, x):
        if self.library == 'lgbm':
            return self.est.predict(x, num_iteration=self.n_trees)
        if self.library == 'xgb':
            import xgboost as xgb
            return self.est.predict(xgb.DMatrix(x, enable_categorical=True), iteration_range=(0, self.n_trees))
        from catboost import Pool
        return self.est.predict(Pool(x, cat_features=self.cat_features))

    def num_trees(self):
        if self.library == 'lgbm':
            return int(self.est.num_trees())
        if self.library == 'xgb':
            return int(self.est.num_boosted_rounds())
        return int(self.est.tree_count_)

    SUFFIX = {'lgbm': '.txt', 'xgb': '.json', 'catboost': '.cbm'}

    def save(self, stem):
        """Write <stem><suffix> plus <stem>.meta.json; returns the model file path."""
        stem = Path(stem)
        stem.parent.mkdir(parents=True, exist_ok=True)
        path = stem.parent / (stem.name + self.SUFFIX[self.library])
        if self.library == 'lgbm':
            self.est.save_model(str(path), num_iteration=self.n_trees)
        else:
            self.est.save_model(str(path))
        (stem.parent / (stem.name + '.meta.json')).write_text(json.dumps(dict(
            library=self.library, n_trees=self.n_trees, cat_features=self.cat_features)))
        return path

    @classmethod
    def load(cls, stem):
        stem = Path(stem)
        meta = json.loads((stem.parent / (stem.name + '.meta.json')).read_text())
        lib = meta['library']
        path = str(stem.parent / (stem.name + cls.SUFFIX[lib]))
        if lib == 'lgbm':
            import lightgbm as lgb
            est = lgb.Booster(model_file=path)
        elif lib == 'xgb':
            import xgboost as xgb
            est = xgb.Booster()
            est.load_model(path)
        else:
            from catboost import CatBoostRegressor
            est = CatBoostRegressor()
            est.load_model(path)
        return cls(lib, est, meta['n_trees'], meta['cat_features'])

    def structure_hash(self):
        """sha256 of the model's tree structure exported as JSON (determinism checks)."""
        if self.library == 'lgbm':
            text = json.dumps(self.est.dump_model(num_iteration=self.n_trees), sort_keys=True)
        elif self.library == 'xgb':
            text = bytes(self.est.save_raw(raw_format='json')).decode()
        else:
            with tempfile.TemporaryDirectory() as tmp:
                f = Path(tmp) / 'm.json'
                self.est.save_model(str(f), format='json')
                m = json.loads(f.read_text())
                text = json.dumps({k: m[k] for k in ('oblivious_trees', 'features_info', 'scale_and_bias') if k in m},
                                  sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()

    def importance(self, names):
        """Gain importance (lgbm gain, xgb total_gain); CatBoost PredictionValuesChange."""
        if self.library == 'lgbm':
            v = self.est.feature_importance(importance_type='gain', iteration=self.n_trees)
            return dict(type='gain', values={n: float(x) for n, x in zip(names, v)})
        if self.library == 'xgb':
            s = self.est.get_score(importance_type='total_gain')
            return dict(type='total_gain', values={n: float(s.get(n, 0.0)) for n in names})
        v = self.est.get_feature_importance()
        return dict(type='PredictionValuesChange', values={n: float(x) for n, x in zip(names, v)})


def tree_params(cfg, model, hp):
    t, p, seed = cfg['trees'], cfg['models'][model]['params'], int(cfg['seed'])
    s, lr = _structure(hp), float(hp['learning_rate'])
    if model == 'lgbm':
        return dict(objective='regression', metric='rmse', learning_rate=lr, num_threads=t['threads'], seed=seed,
                    deterministic=bool(p['deterministic']), force_row_wise=bool(p['force_row_wise']),
                    force_col_wise=bool(p['force_col_wise']), verbosity=-1, **s)
    if model == 'xgb':
        return dict(objective='reg:squarederror', eval_metric='rmse', learning_rate=lr, nthread=t['threads'],
                    seed=seed, tree_method=p['tree_method'], **s)
    return dict(loss_function='RMSE', eval_metric='RMSE', learning_rate=lr, thread_count=t['threads'],
                random_seed=seed, one_hot_max_size=int(p['one_hot_max_size']), boosting_type=p['boosting_type'],
                allow_writing_files=False, verbose=False, **s)


def check_catboost_onehot(cfg, design):
    """Every categorical feature must fit within one_hot_max_size, so CatBoost one-hot encodes it (no Ctr)."""
    limit = int(cfg['models']['catboost']['params']['one_hot_max_size'])
    for c, levels in design.categorical.items():
        if len(levels) > limit:
            raise ValueError(f'catboost: {c} has {len(levels)} categories > one_hot_max_size={limit}; '
                             'it would fall back to target statistics (Ctr)')


def fit_tree(cfg, model, hp, design, x_fit, y_fit, x_es=None, y_es=None, n_trees=None):
    """Early-stopping fit on (x_es, y_es), or a fixed-`n_trees` fit without an eval set. Returns (TreeModel, info)."""
    if (x_es is None) == (n_trees is None):
        raise ValueError('give either early-stopping rows or a fixed n_trees, not both')
    lr = float(hp['learning_rate'])
    max_rounds, patience = rounds(cfg, lr)
    params = tree_params(cfg, model, hp)
    cats = design.cat_features()
    info = dict(learning_rate=lr, max_rounds=max_rounds, patience=patience,
                mode='early_stopping' if n_trees is None else 'fixed_trees', eval_set=n_trees is None)
    if model == 'lgbm':
        import lightgbm as lgb
        dfit = lgb.Dataset(x_fit, y_fit, categorical_feature=cats or 'auto', free_raw_data=True)
        if n_trees is None:
            seen = dict(n=0)

            def record(env):
                seen['n'] = env.iteration + 1
            record.order = 10        # before early_stopping (order 30) can stop training
            est = lgb.train(params, dfit, num_boost_round=max_rounds,
                            valid_sets=[lgb.Dataset(x_es, y_es, categorical_feature=cats or 'auto', reference=dfit)],
                            callbacks=[record, lgb.early_stopping(patience, first_metric_only=True, verbose=False)])
            best, run = int(est.best_iteration), int(seen['n'])
        else:
            est = lgb.train(params, dfit, num_boost_round=int(n_trees))
            best = run = int(n_trees)
    elif model == 'xgb':
        import xgboost as xgb
        dfit = xgb.DMatrix(x_fit, y_fit, enable_categorical=True)
        if n_trees is None:
            est = xgb.train(params, dfit, num_boost_round=max_rounds,
                            evals=[(xgb.DMatrix(x_es, y_es, enable_categorical=True), 'inner_valid')],
                            early_stopping_rounds=patience, verbose_eval=False)
            run, best = int(est.num_boosted_rounds()), int(est.best_iteration) + 1
            est = est[:best]                                   # keep exactly the best_n_trees layers
        else:
            est = xgb.train(params, dfit, num_boost_round=int(n_trees))
            best = run = int(n_trees)
    elif model == 'catboost':
        from catboost import CatBoostRegressor, Pool
        check_catboost_onehot(cfg, design)
        if n_trees is None:
            est = CatBoostRegressor(iterations=max_rounds, od_type='Iter', od_wait=patience, use_best_model=True,
                                    **params)
            est.fit(Pool(x_fit, y_fit, cat_features=cats), eval_set=Pool(x_es, y_es, cat_features=cats))
            run = len(est.get_evals_result()['validation']['RMSE'])
            best = int(est.get_best_iteration()) + 1
        else:
            est = CatBoostRegressor(iterations=int(n_trees), **params)
            est.fit(Pool(x_fit, y_fit, cat_features=cats))
            best = run = int(n_trees)
    else:
        raise ValueError(f'not a tree family: {model}')
    tm = TreeModel(model, est, best, cats)
    if tm.num_trees() != best:
        raise AssertionError(f'{model}: model holds {tm.num_trees()} trees, expected best_n_trees={best}')
    if n_trees is None:
        reason = stop_reason(run, best, patience)
        info.update(n_rounds_run=run, best_n_trees=best, stop_reason=reason, hit_cap=reason == 'max_rounds')
    else:
        info.update(n_rounds_run=run, best_n_trees=best, stop_reason='fixed', hit_cap=False)
    return tm, info
