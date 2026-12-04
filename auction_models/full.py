"""Full two-stage run (design M11.3): anchors -> schedule -> walk-forward yD_hat -> T∪V final daily refit -> g_b ->
freeze; then a separate, single test evaluation.

run_full       -> Data/experiments/<run_id>/ ; reads only rows with date < test_start (daily, profiles, intraday),
                  prints progress and timing only, never metrics. Every saved model and artifact is hashed in
                  freeze.json.
view_full      -> records the first time this run's validation results are displayed (viewing.json, written once).
evaluate_test  -> test/ ; refuses to run twice; verifies the frozen hashes and the rebuilt clustering parameters,
                  then reads the test period once and scores the saved models.
publish_full   -> results/full-<run_id>/ (summary files only; no row-level products).

Daily family: one tree library per run, set by [family].selection in the daily config, at every anchor, fold and
final refit: XGBoost in daily_v2.toml (design M11.1), CatBoost in daily_v2_catboost.toml (design M12, a comparison run
registered after the XGBoost test evaluation). Baselines and the linear D1 controls are reported, never selected.
"""
import hashlib
import json
import math
import pickle
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .data import feature_dir, load_daily, load_intraday, load_profiles, manifest, sample_hash
from .evaluate import dm_nw
from .experiment import (ROOT, canonical, config_hash, expand, git_state, load_config, public, require_clean,
                         run_id as make_run_id, sha256_file)
from .io import clean, read_json, write_csv, write_json
from .models import LINEAR, TreeModel, coefficients, fit_linear, grid, hp_id
from .partial import daily_columns, environment, experiment_ks, now, spec_id, versions
from .pipeline import MarketContext, fit_tree_point, tree_inputs
from .preprocess import design_for
from .progress import Progress, Unit, UnitStore, hms
from .selection import select

DISCLOSURE = (
    'Direction change M11 (2026-12-01) was decided by the researcher AFTER viewing the partial validation results '
    '(ce8a17618d07, first viewed 2026-11-23 00:38:51 -05:00; 0a4cd62dcdd6, first viewing time not recorded). The '
    'daily family is XGBoost in both markets because of cross-market consistency, model intuition and the existing '
    'results; it is NOT the output of the pre-registered "lowest validation RMSE per market" rule (which picked '
    'CatBoost for NYSE in 0a4cd62dcdd6, with all three libraries within tolerance). CatBoost and LightGBM daily '
    'candidates were not trained in this run. D1Y (annual cycle) is a new experiment proposed after viewing partial '
    'results, not a pre-registered hypothesis; it is last in the experiment order. Run history: a first attempt '
    '(commit e1d1308) stopped at anchor 2024-01-01 because the selection code had no retention label for D1Y; the '
    'error message revealed that E* = D1Y for NYSE at that anchor before the run finished. The label was added '
    '(no rule changed) and the run restarted from scratch.')
EXCLUDED = ('Verified index-rebalance closes (S&P quarterly, Nasdaq-100 annual, Russell reconstitution, MSCI review) and '
            'XNYS half days are masked upstream and absent from every sample; no statement here, seasonal or '
            'otherwise, extends to those sessions.')
LIB_NAME = {'xgb': 'XGBoost', 'catboost': 'CatBoost', 'lgbm': 'LightGBM'}


def disclosure(cfg):
    """The disclosure registered with the daily config ([family].disclosure), else the M11 text."""
    return cfg.get('family', {}).get('disclosure', DISCLOSURE)


def family_name(cfg):
    return ' + '.join(LIB_NAME[m] for m in cfg['family']['selection'])


SEL_COLS = ['experiment', 'model', 'K', 'hp_id', 'grid_index', 'rmse']
TREE_INFO = ['learning_rate', 'n_rounds_run', 'best_n_trees', 'stop_reason', 'hit_cap']


# ---------------------------------------------------------------- calendar helpers

def add_months(date, n):
    return (pd.Timestamp(date) + pd.DateOffset(months=n)).strftime('%Y-%m-%d')


def quarter_folds(cfg):
    ro = cfg['rolling_origin']
    out, s = [], ro['first_fold']
    while s < ro['last_fold_end']:
        e = add_months(s, 3)
        out.append((s, e))
        s = e
    return out


def fold_name(start):
    ts = pd.Timestamp(start)
    return f'{ts.year}Q{(ts.month - 1) // 3 + 1}'


def anchor_for(q_start, anchors):
    """The latest anchor not after the fold start (its configuration used only data before the anchor)."""
    c = [a for a in anchors if a <= q_start]
    if not c:
        raise ValueError(f'no anchor on or before {q_start}')
    return max(c)


def inner_start(cfg, anchor):
    return add_months(anchor, -int(cfg['rolling_origin']['inner_valid_months']))


def projection(t1, n_rows):
    """Design M6: T1 x sum_k n_k / n_1 (n_rows ordered, first = first anchor)."""
    first = next(iter(n_rows.values()))
    return t1 * sum(n_rows.values()) / first


def decide_schedule(cfg, t1, n_rows):
    ro = cfg['rolling_origin']
    proj = projection(t1, n_rows)
    budget = float(ro['budget_hours']) * 3600
    annual = proj > budget
    return dict(first_anchor=ro['anchors'][0], T1_s=t1, n_k=n_rows, projected_s=proj, budget_s=budget,
                schedule='annual' if annual else 'semiannual',
                anchors=list(ro['fallback_anchors'] if annual else ro['anchors']), decided_at=now(),
                basis='measured first-anchor wall time and inner training row counts only; no selection result read')


def rmse(y, p):
    return float(np.sqrt(np.mean((np.asarray(p, float) - np.asarray(y, float)) ** 2)))


def short_hash(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- data access

class Inputs:
    """Daily, profile and intraday frames of the run, read with date < end (end = test_start in run_full)."""

    def __init__(self, cfg, icfg, fdir, end, intraday_start):
        self.cfg, self.icfg, self.fdir, self.end = cfg, icfg, fdir, end
        self.profiles, plog = load_profiles(fdir, end, cfg['clustering']['profiles'])
        self.read_log = dict(profiles=plog, daily={}, intraday={})
        cols = list(dict.fromkeys(daily_columns(cfg) + ['d_ma22']))
        self.daily = {}
        for m in cfg['markets']:
            d, self.read_log['daily'][m] = load_daily(fdir, m, end, cols)
            if len(d) and d.date.max() >= end:
                raise AssertionError('rows on or after the end date were loaded')
            self.daily[m] = d
        self.intraday_start = intraday_start

    def intraday(self, market, checkpoint, start=None, end=None):
        df, log = load_intraday(self.fdir, market, checkpoint, start or self.intraday_start, end or self.end)
        self.read_log['intraday'][f'{market}/{checkpoint}'] = log
        return df


def context(cfg, inputs, market, fit_start, fit_end, end, provenance):
    """MarketContext on rows with date < end only (profiles: month < month(end))."""
    d = inputs.daily[market]
    return MarketContext(cfg, d[d.date < end], inputs.profiles[inputs.profiles.month < end[:7]], market,
                         fit_start, fit_end, provenance)


# ---------------------------------------------------------------- anchors (selection within the daily family)

def linear_fit(ctx, experiment_id, model, hp):
    """Linear model on the context's fit rows; returns (estimator, design)."""
    cols = expand(ctx.cfg, experiment_id)
    if 'cluster_id' in cols:
        raise ValueError('linear controls are D1 only')
    impute = [c for c in cols if c in ctx.cols]
    design = design_for(cols, ctx.rows.dtypes, impute=impute, missing_source='pf_unavailable')
    train = ctx.rows.loc[ctx.fit_rows]
    design.fit(train)
    est, info = fit_linear(model, hp, design.transform(train), train.y.to_numpy(float))
    return est, design, info


def har_fit(ctx):
    cols = ctx.cfg['baselines']['har']
    design = design_for(cols, ctx.rows.dtypes)
    train = ctx.rows.loc[ctx.fit_rows]
    design.fit(train)
    est, info = fit_linear('ols', {}, design.transform(train), train.y.to_numpy(float))
    return est, design, info


def run_anchor(cfg, inputs, market, anchor, provenance, store, progress, official):
    split = cfg['split']
    fit_end = inner_start(cfg, anchor)
    t0 = time.perf_counter()
    ctx = context(cfg, inputs, market, split['train_start'], fit_end, anchor, provenance)
    rows = ctx.rows
    score = (rows.date >= fit_end).to_numpy()
    if rows.date.max() >= anchor or (rows.loc[ctx.fit_rows].date >= fit_end).any():
        raise AssertionError('anchor context holds rows on or after the anchor')
    valid = rows.loc[score]
    y = valid.y.to_numpy(float)
    vhash = sample_hash(valid)
    family = cfg['family']['selection']
    scores, best_pred = [], {}
    fits = dict(tree=0, linear=0)
    for exp, k in experiment_ks(cfg):
        inp = None
        for model in family:
            for gi, hp in enumerate(grid(cfg, model)):
                h = hp_id(hp)
                uid = f'anchor/{anchor}/{market}/{spec_id(exp, k, model, h)}'
                fr = store.get(uid)
                if fr is None:
                    if inp is None:
                        inp = tree_inputs(ctx, exp, k, model, score, es_mask=score)
                    fr = fit_tree_point(ctx, inp, model, hp)
                    fr.pop('model')
                    fr.update(column_hash=inp['column_hash'], columns=inp['columns'])
                    store.put(uid, fr)
                    progress.done(uid, fr['seconds'])
                    fits['tree'] += 1
                else:
                    progress.resumed(uid)
                r = dict(anchor=anchor, market=market, experiment=exp, model=model, K=k, hp_id=h, grid_index=gi,
                         rmse=rmse(y, fr['pred']), n=len(y), sample_hash=vhash, column_hash=fr['column_hash'],
                         seconds=fr['seconds'], **{c: fr['info'][c] for c in TREE_INFO})
                scores.append(r)
                best_pred[(exp, k, model, h)] = fr['pred']
        del inp
    sc = pd.DataFrame(scores)
    sc['K'] = sc.K.astype(float)
    sel = select(sc[SEL_COLS], cfg)
    specs = {}
    for b in sel['best_hyperparameters']:
        k = None if pd.isna(b['K']) else int(b['K'])
        row = sc[(sc.experiment == b['experiment']) & (sc.model == b['model']) & (sc.hp_id == b['hp_id']) &
                 ((sc.K == k) if k is not None else sc.K.isna())].iloc[0]
        hp = next(p for p in grid(cfg, b['model']) if hp_id(p) == b['hp_id'])
        specs[spec_id(b['experiment'], k, b['model'], None)] = dict(
            experiment=b['experiment'], K=k, model=b['model'], hp=hp, hp_id=b['hp_id'],
            best_n_trees=int(row.best_n_trees), learning_rate=float(row.learning_rate), valid_rmse=float(row.rmse))
    e_star, k_star = sel['experiment']['E_star'], sel['K']['K_star']
    win = specs[spec_id(e_star, k_star if e_star == 'D2' else None, sel['model']['model'], None)]
    conf = dict(win, anchor=anchor, market=market, config_hash=config_hash(cfg))
    conf['config_id'] = short_hash({k: conf[k] for k in ['anchor', 'market', 'experiment', 'K', 'model', 'hp',
                                                          'best_n_trees', 'config_hash']})
    # interpretation only: baselines on the inner validation rows, D1 vs D1Y at their best points
    base = {b: rmse(y, valid[cfg['baselines'][b]].to_numpy(float)) for b in ['naive_last', 'ma22']}
    comp = {}
    if 'D1Y' in [e['id'] for e in cfg['experiment']]:
        for model in family:
            a = specs[spec_id('D1Y', None, model, None)]
            b = specs[spec_id('D1', None, model, None)]
            pa, pb = best_pred[('D1Y', None, model, a['hp_id'])], best_pred[('D1', None, model, b['hp_id'])]
            dm = dm_nw(valid.date.to_numpy(), pa - y, pb - y)
            comp[model] = dict(rmse_D1=b['valid_rmse'], rmse_D1Y=a['valid_rmse'],
                               pct_change=(a['valid_rmse'] / b['valid_rmse'] - 1) * 100, dm_stat=dm['stat'],
                               dm_p=dm['p_value'], dm_ci95=dm['ci95'], sessions=dm['T'])
    controls, ctrl_models = [], {}
    if official:
        est, design, info = har_fit(ctx)
        fits['linear'] += 1
        controls.append(dict(model='har', experiment='baseline', hp_id='default',
                             rmse=rmse(y, est.predict(design.transform(valid)))))
        for model in cfg['family']['linear_controls']:
            best = None
            for gi, hp in enumerate(grid(cfg, model)):
                est, design, info = linear_fit(ctx, 'D1', model, hp)
                fits['linear'] += 1
                r = rmse(y, est.predict(design.transform(valid)))
                controls.append(dict(model=model, experiment='D1', hp_id=hp_id(hp), grid_index=gi, rmse=r,
                                     converged=info['converged']))
                if best is None or r < best[0]:
                    best = (r, hp)
            ctrl_models[model] = dict(hp=best[1], hp_id=hp_id(best[1]), valid_rmse=best[0])
        for c in controls:
            c.update(anchor=anchor, market=market, n=len(y), sample_hash=vhash, role='control (reported only)')
    rec = dict(anchor=anchor, market=market, official=official, family=family,
               not_trained=cfg['family'].get('not_trained', []), fit_window=[split['train_start'], fit_end],
               inner_valid=[fit_end, anchor], n_fit_rows=int(ctx.fit_rows.sum()), n_valid_rows=int(score.sum()),
               sample_hash_valid=vhash, selection=sel, config=conf, specs=specs, baselines_rmse=base,
               d1_vs_d1y=comp, controls=controls, linear_control_choice=ctrl_models, fits=fits,
               seconds=time.perf_counter() - t0, disclosure=disclosure(cfg))
    return rec, sc


# ---------------------------------------------------------------- walk-forward folds

def run_fold(cfg, inputs, market, q_start, q_end, spec, anchor, conf_id, provenance, role):
    """Refit preprocessing, clustering and the anchor's tree spec on [train_start, q_start) with the frozen
    number of trees (no eval set) and predict the fold's rows."""
    t0 = time.perf_counter()
    ctx = context(cfg, inputs, market, cfg['split']['train_start'], q_start, q_end, provenance)
    rows = ctx.rows
    score = (rows.date >= q_start).to_numpy()
    if rows.date.max() >= q_end or (rows.loc[ctx.fit_rows].date >= q_start).any():
        raise AssertionError('fold context holds rows on or after the fold end / fit rows after the fold start')
    inp = tree_inputs(ctx, spec['experiment'], spec['K'], spec['model'], score)
    fr = fit_tree_point(ctx, inp, spec['model'], spec['hp'], spec['best_n_trees'])
    cl = None
    if spec['K']:
        cl = short_hash(ctx.cluster_model(spec['K']).artifact)
    out = rows.loc[score, ['security_id', 'date', 'market', 'y', 'a_ma22', 'logmcap_lag1', 'd_ma22']].copy()
    out['yD_hat'] = fr['pred']
    out = out.assign(anchor=anchor, config_id=conf_id, experiment=spec['experiment'], model=spec['model'],
                     K=spec['K'] if spec['K'] else np.nan, fit_start=cfg['split']['train_start'],
                     train_cutoff=q_start, fold=fold_name(q_start), cluster_artifact_id=cl, role=role)
    meta = dict(market=market, fold=fold_name(q_start), role=role, anchor=anchor, config_id=conf_id,
                experiment=spec['experiment'], K=spec['K'], hp_id=spec['hp_id'], best_n_trees=spec['best_n_trees'],
                n_fit_rows=int(ctx.fit_rows.sum()), n_pred_rows=int(score.sum()), train_cutoff=q_start,
                n_trees_model=fr['model'].num_trees(), eval_set=fr['info']['eval_set'],
                seconds=time.perf_counter() - t0)
    return out.reset_index(drop=True), meta


# ---------------------------------------------------------------- final daily refit (T∪V)

def run_final(cfg, inputs, market, official, provenance, mdir):
    """Refit every official tree spec, the linear D1 controls and HAR on T∪V; save models and artifacts."""
    split = cfg['split']
    ctx = context(cfg, inputs, market, split['train_start'], split['test_start'], split['test_start'], provenance)
    any_score = np.zeros(len(ctx.rows), bool)
    any_score[:1] = True                                    # predictions are not used here
    saved, clusters = {}, {}
    for sid, spec in official['specs'].items():
        inp = tree_inputs(ctx, spec['experiment'], spec['K'], spec['model'], any_score)
        fr = fit_tree_point(ctx, inp, spec['model'], spec['hp'], spec['best_n_trees'])
        path = fr['model'].save(mdir / market / sid)
        saved[sid] = dict(spec, file=path.name, n_trees_model=fr['model'].num_trees(), column_hash=inp['column_hash'],
                          columns=inp['columns'])
        if spec['K'] and spec['K'] not in clusters:
            art = ctx.cluster_model(spec['K']).artifact
            write_json(mdir / market / f'cluster_K{spec["K"]}.json', art)
            clusters[spec['K']] = f'cluster_K{spec["K"]}.json'
    lin = {}
    for model, choice in official['linear_control_choice'].items():
        est, design, info = linear_fit(ctx, 'D1', model, choice['hp'])
        with open(mdir / market / f'linear_D1_{model}.pkl', 'wb') as fh:
            pickle.dump(dict(est=est, design=design), fh, protocol=pickle.HIGHEST_PROTOCOL)
        lin[model] = dict(choice, file=f'linear_D1_{model}.pkl', coef=coefficients(est, design.names))
    est, design, info = har_fit(ctx)
    with open(mdir / market / 'har.pkl', 'wb') as fh:
        pickle.dump(dict(est=est, design=design), fh, protocol=pickle.HIGHEST_PROTOCOL)
    write_json(mdir / market / 'profile_transform.json', dict(transform=ctx.transform.to_dict(),
                                                             fit_window=list(ctx.window),
                                                             n_fit_security_months=len(ctx.fit_sample)))
    return dict(market=market, fit_window=list(ctx.window), n_fit_rows=int(ctx.fit_rows.sum()),
                specs=saved, clusters=clusters, linear_controls=lin, har='har.pkl',
                c_final=spec_id(official['config']['experiment'],
                                official['config']['K'] if official['config']['experiment'] == 'D2' else None,
                                official['config']['model'], None))


# ---------------------------------------------------------------- intraday residual model g_b

def gb_sample(yhat, intr):
    """Daily rows with a yD_hat joined to one checkpoint's intraday row; q_b, mu_b and C_b present."""
    m = yhat.merge(intr[['security_id', 'date', 'market', 'C_b', 'mu_b', 'q_b']], on=['security_id', 'date'],
                   how='inner', suffixes=('', '_intraday'), validate='one_to_one')
    if (m.market != m.market_intraday).any():
        raise AssertionError('intraday row market differs from the daily row market')
    ok = np.isfinite(m[['q_b', 'mu_b', 'C_b', 'yD_hat']].to_numpy(float)).all(axis=1)
    return m.loc[ok].drop(columns='market_intraday').sort_values(['security_id', 'date'], kind='mergesort') \
        .reset_index(drop=True)


def require_out_of_sample(frame):
    """g_b never trains on a daily prediction produced by a fit that covered the row's date."""
    bad = frame.date.to_numpy() < frame.train_cutoff.to_numpy()
    if bad.any():
        raise ValueError(f'in-sample yD_hat in g_b data: {int(bad.sum())} rows have date < train_cutoff')


def gb_x(frame):
    return frame[['q_b', 'yD_hat']].to_numpy(float)


def gb_lgbm_params(icfg, hp):
    m = icfg['models']['lgbm']
    return dict(objective='regression', metric='rmse', learning_rate=float(m['learning_rate']),
                num_threads=int(m['threads']), seed=int(icfg['seed']), verbosity=-1,
                deterministic=bool(m['params']['deterministic']), force_row_wise=bool(m['params']['force_row_wise']),
                **hp)


def gb_fit_lgbm(icfg, hp, x, r, x_es=None, r_es=None, n_trees=None):
    import lightgbm as lgb
    params = gb_lgbm_params(icfg, hp)
    m = icfg['models']['lgbm']
    ds = lgb.Dataset(x, r, feature_name=['q_b', 'yD_hat'], free_raw_data=True)
    if n_trees is None:
        seen = dict(n=0)

        def record(env):
            seen['n'] = env.iteration + 1
        record.order = 10
        est = lgb.train(params, ds, num_boost_round=int(m['max_rounds']),
                        valid_sets=[lgb.Dataset(x_es, r_es, reference=ds)],
                        callbacks=[record, lgb.early_stopping(int(m['early_stopping']), verbose=False)])
        best, run = int(est.best_iteration), int(seen['n'])
        reason = 'patience' if run - best >= int(m['early_stopping']) else 'max_rounds'
        return est, dict(n_rounds_run=run, best_n_trees=best, stop_reason=reason, hit_cap=reason == 'max_rounds')
    est = lgb.train(params, ds, num_boost_round=int(n_trees))
    return est, dict(n_rounds_run=int(n_trees), best_n_trees=int(n_trees), stop_reason='fixed', hit_cap=False)


def gb_select(icfg, r_by_model):
    tau = float(icfg['selection']['tolerance'])
    lim = (1 + tau) * min(r_by_model.values())
    cand = [m for m in icfg['selection']['model_order'] if r_by_model[m] <= lim]
    return cand[0], cand, lim


def run_gb(icfg, frame, market, b, gdir):
    """Train on the train window, select on the valid window (LightGBM early stopping there too), refit on
    train ∪ valid with the frozen tree count, save. frame = gb_sample over [train start, valid end)."""
    sch = icfg['schedule']
    require_out_of_sample(frame)
    tr = frame[(frame.date >= sch['train'][0]) & (frame.date < sch['train'][1])]
    va = frame[(frame.date >= sch['valid'][0]) & (frame.date < sch['valid'][1])]
    fi = frame[(frame.date >= sch['final_fit'][0]) & (frame.date < sch['final_fit'][1])]
    r_tr, r_va = (tr.y - tr.yD_hat).to_numpy(float), (va.y - va.yD_hat).to_numpy(float)
    y_va, yh_va = va.y.to_numpy(float), va.yD_hat.to_numpy(float)
    from sklearn.linear_model import LinearRegression
    lin = LinearRegression().fit(gb_x(tr), r_tr)
    preds = dict(B0=yh_va, B1=yh_va + va.q_b.to_numpy(float), linear=yh_va + lin.predict(gb_x(va)))
    lg_scores, best = [], None
    for gi, hp in enumerate(icfg['models']['lgbm']['grid']):
        est, info = gb_fit_lgbm(icfg, hp, gb_x(tr), r_tr, gb_x(va), r_va)
        p = yh_va + est.predict(gb_x(va), num_iteration=info['best_n_trees'])
        r = rmse(y_va, p)
        lg_scores.append(dict(grid_index=gi, hp=hp, rmse=r, **info))
        if best is None or r < best[0]:
            best = (r, gi, hp, info, p)
    preds['lgbm'] = best[4]
    valid_rmse = {k: rmse(y_va, v) for k, v in preds.items()}
    chosen, cand, lim = gb_select(icfg, {'linear': valid_rmse['linear'], 'lgbm': valid_rmse['lgbm']})
    # final refit on train ∪ valid, frozen tree count, no eval set
    r_fi = (fi.y - fi.yD_hat).to_numpy(float)
    lin_f = LinearRegression().fit(gb_x(fi), r_fi)
    lg_f, _ = gb_fit_lgbm(icfg, best[2], gb_x(fi), r_fi, n_trees=best[3]['best_n_trees'])
    gdir.mkdir(parents=True, exist_ok=True)
    lg_f.save_model(str(gdir / 'lgbm.txt'), num_iteration=best[3]['best_n_trees'])
    lin_rec = dict(intercept=float(lin_f.intercept_), coef=dict(zip(['q_b', 'yD_hat'], map(float, lin_f.coef_))))
    write_json(gdir / 'linear.json', lin_rec)
    dm = {f'{m}_vs_{base}': dm_nw(va.date.to_numpy(), preds[m] - y_va, preds[base] - y_va)
          for m in ['linear', 'lgbm'] for base in ['B0', 'B1']}
    return dict(market=market, checkpoint=b, n_train=len(tr), n_valid=len(va), n_final=len(fi),
                sample_hash_train=sample_hash(tr), sample_hash_valid=sample_hash(va), valid_rmse=valid_rmse,
                selected=chosen, candidates=cand, limit=lim, lgbm_grid=lg_scores, lgbm_hp=best[2],
                lgbm_best_n_trees=best[3]['best_n_trees'], linear_train_coef=dict(
                    intercept=float(lin.intercept_), coef=dict(zip(['q_b', 'yD_hat'], map(float, lin.coef_)))),
                linear_final=lin_rec, dm_valid={k: dict(stat=v['stat'], p=v['p_value'], T=v['T']) for k, v in dm.items()},
                files=dict(lgbm='lgbm.txt', linear='linear.json'))


def gb_predict(gdir, rec, frame):
    import lightgbm as lgb
    yh = frame.yD_hat.to_numpy(float)
    lin = read_json(Path(gdir) / 'linear.json')
    p_lin = yh + lin['intercept'] + frame.q_b.to_numpy(float) * lin['coef']['q_b'] + yh * lin['coef']['yD_hat']
    est = lgb.Booster(model_file=str(Path(gdir) / 'lgbm.txt'))
    p_lg = yh + est.predict(gb_x(frame), num_iteration=rec['lgbm_best_n_trees'])
    out = dict(B0=yh, B1=yh + frame.q_b.to_numpy(float), linear=p_lin, lgbm=p_lg)
    out['selected'] = out[rec['selected']]
    return out


# ---------------------------------------------------------------- grouped errors (reporting only)

def group_labels(frame):
    """Grouping columns; quintiles are per-session cross-sections (pre-open logmcap_lag1 / d_ma22).
    extreme_volume is EX POST (realised y - a_ma22 in the session's top/bottom 5%) and is a reporting label only."""
    f = pd.DataFrame(index=frame.index)
    f['all'] = 'all'
    f['month'] = frame.date.str[:7]
    ts = pd.to_datetime(frame.date)
    f['quarter'] = ts.dt.year.astype(str) + 'Q' + ts.dt.quarter.astype(str)
    f['month_of_year'] = frame.date.str[5:7]
    for name, col in [('mcap_quintile', 'logmcap_lag1'), ('activity_quintile', 'd_ma22')]:
        pct = frame.groupby('date')[col].rank(pct=True, method='first')
        f[name] = 'Q' + np.clip(np.ceil(pct * 5), 1, 5).astype(int).astype(str)
    dev = frame.y - frame.a_ma22
    pct = dev.groupby(frame.date).rank(pct=True, method='first')
    f['extreme_volume_expost'] = np.where(pct > 0.95, 'top5pct', np.where(pct <= 0.05, 'bottom5pct', 'middle90pct'))
    return f


def grouped_errors(frame, preds, keys):
    labels = group_labels(frame)
    y = frame.y.to_numpy(float)
    out = []
    for name, p in preds.items():
        e = np.asarray(p, float) - y
        df = labels.assign(e=e)
        for g in labels.columns:
            agg = df.groupby(g).e.agg(n='size', rmse=lambda s: math.sqrt((s ** 2).mean()), mae=lambda s: s.abs().mean(),
                                      mean_error=lambda s: s.mean(), share_over=lambda s: (s > 0).mean())
            for lab, r in agg.iterrows():
                out.append(dict(keys, prediction=name, group_type=g, group=lab, **r.to_dict()))
    return out


def grouped_increments(frame, preds, d1, specs, clusters, k_star, keys):
    """Paired D2/D3 versus D1; group membership and sample are identical within each pair."""
    y = frame.y.to_numpy(float)
    ma = frame.a_ma22.to_numpy(float)
    cap = group_labels(frame)['mcap_quintile'].to_numpy()
    month_end = np.where(frame.month_end.to_numpy(bool), 'month_end', 'ordinary')
    rows = []
    for sid, spec in specs.items():
        if spec['experiment'] not in ('D2', 'D3'):
            continue
        k = int(spec['K']) if spec['experiment'] == 'D2' else int(k_star)
        groupings = {'mcap_quintile': cap, 'month_end': month_end, 'cluster': np.asarray(clusters[k]).astype(str)}
        a, b = np.asarray(preds[sid], float) - y, np.asarray(preds[d1], float) - y
        for group_type, labels in groupings.items():
            for label in sorted(set(labels)):
                mask = labels == label
                ra, rb = rmse(y[mask], preds[sid][mask]), rmse(y[mask], preds[d1][mask])
                mae_a, mae_b = np.mean(np.abs(a[mask])), np.mean(np.abs(b[mask]))
                ma_sse = np.sum((ma[mask] - y[mask]) ** 2)
                rows.append(dict(keys, model=sid, reference=d1, group_type=group_type, group=label,
                                 cluster_K=k if group_type == 'cluster' else None, n=int(mask.sum()),
                                 sample_hash=sample_hash(frame.loc[mask]), rmse=ra, rmse_reference=rb,
                                 delta_rmse=ra-rb, mae=mae_a, mae_reference=mae_b, delta_mae=mae_a-mae_b,
                                 delta_r2_oos=(np.sum(b[mask]**2)-np.sum(a[mask]**2))/ma_sse
                                 if ma_sse else None))
    return rows


# ---------------------------------------------------------------- orchestration

def load_configs(daily_path, intraday_path, fdir):
    cfg = load_config(daily_path, fdir / 'feature_dictionary.csv') if not isinstance(daily_path, dict) else daily_path
    icfg = load_config(intraday_path, fdir / 'feature_dictionary.csv') if not isinstance(intraday_path, dict) \
        else intraday_path
    if 'family' not in cfg:
        raise ValueError('run_full needs a daily config with a [family] table (design M11, daily_v2.toml)')
    return cfg, icfg


def full_identity(cfg, icfg):
    return dict(run_kind='full', daily=public(cfg), intraday=public(icfg))


def run_full(daily_path='experiments/daily_v2.toml', intraday_path='experiments/intraday_v2.toml', data_dir=None,
             out_root=None, allow_dirty=False, git=None, log=print):
    t_run = time.perf_counter()
    started = now()
    data_dir = Path(data_dir or ROOT / 'Data')
    fdir = feature_dir(data_dir)
    man = manifest(fdir)
    if isinstance(daily_path, (str, Path)) and not Path(daily_path).is_absolute():
        daily_path = ROOT / daily_path
    if isinstance(intraday_path, (str, Path)) and not Path(intraday_path).is_absolute():
        intraday_path = ROOT / intraday_path
    cfg, icfg = load_configs(daily_path, intraday_path, fdir)
    if cfg['feature_version'] != man['feature_version']:
        raise ValueError(f"config expects {cfg['feature_version']}, features are {man['feature_version']}")
    state = git if git is not None else git_state()
    if not allow_dirty:
        require_clean(state)
    rid = make_run_id(full_identity(cfg, icfg), man['fingerprint'], state['commit'])
    out_root = Path(out_root or data_dir / 'experiments')
    run_dir = out_root / rid
    if run_dir.exists():
        raise FileExistsError(f'{run_dir} exists; a run_id is written once')
    tmp = out_root / f'.tmp-{rid}'
    tmp.mkdir(parents=True, exist_ok=True)
    store = UnitStore(tmp / 'units', rid)
    split, ro = cfg['split'], cfg['rolling_origin']
    end = split['test_start']
    log(f'full run {rid} -> {run_dir} (reads date < {end} only; no metrics are printed)')
    provenance = dict(feature_version=man['feature_version'], feature_fingerprint=man['fingerprint'],
                      profile_spec=man['config'].get('profile'), run_id=rid, run_kind='full')
    inputs = Inputs(cfg, icfg, fdir, end, icfg['schedule']['train'][0])
    family = cfg['family']['selection']
    timing = dict(stages={}, family=family, fits=dict(tree_anchor=0, tree_fold=0, tree_final=0, linear=0, gb_linear=0,
                                                      gb_lgbm=0))
    n_hp = sum(len(grid(cfg, m)) for m in family)
    units = []
    for a in ro['anchors']:
        for m in cfg['markets']:
            for exp, k in experiment_ks(cfg):
                for model in family:
                    for hp in grid(cfg, model):
                        units.append(Unit(f'anchor/{a}/{m}/{spec_id(exp, k, model, hp_id(hp))}', model, m, 0, 0))
    progress = Progress(units, tmp / 'progress.jsonl', log)
    write_json(tmp / 'plan.json', dict(run_id=rid, run_kind='full', created=now(), n_anchor_units=len(units),
                                       grid_points_per_spec=n_hp, note='anchor units for the semiannual schedule; '
                                       'the annual fallback removes two anchors'))
    progress.start(header='anchors: ')

    # inner training rows per anchor (both markets) for the projection
    n_rows = {}
    for a in ro['anchors']:
        fe = inner_start(cfg, a)
        n = 0
        for m in cfg['markets']:
            d = inputs.daily[m]
            d = d[(d.market == m) & d.research_included_pit.to_numpy(bool) & (d.date >= split['train_start']) &
                  (d.date < fe)]
            n += int(d[cfg['sample']['core_required']].notna().all(axis=1).sum())
        n_rows[a] = n

    sel_dir = tmp / 'selection'
    anchors_done, scores_all = {}, []

    def do_anchor(a):
        t0 = time.perf_counter()
        for m in cfg['markets']:
            rec, sc = run_anchor(cfg, inputs, m, a, provenance, store, progress, official=(a == ro['official_anchor']))
            anchors_done[(a, m)] = rec
            scores_all.append(sc)
            timing['fits']['tree_anchor'] += rec['fits']['tree']
            timing['fits']['linear'] += rec['fits']['linear']
        write_json(sel_dir / f'{a}.json', {m: anchors_done[(a, m)] for m in cfg['markets']})
        return time.perf_counter() - t0

    first = ro['anchors'][0]
    sched_path = tmp / 'schedule.json'
    t1 = do_anchor(first)
    if sched_path.exists():                                     # resumed: keep the original decision
        schedule = read_json(sched_path)
    else:
        schedule = decide_schedule(cfg, t1, n_rows)
        write_json(sched_path, schedule)
    write_json(sel_dir / 'schedule.json', schedule)
    log(f'schedule: {schedule["schedule"]} (first anchor {hms(schedule["T1_s"])}, projected '
        f'{hms(schedule["projected_s"])}, budget {hms(schedule["budget_s"])})')
    anchors = schedule['anchors']
    if ro['official_anchor'] not in anchors:
        raise AssertionError('the official anchor must be in every schedule')
    for a in anchors[1:]:
        do_anchor(a)
    timing['stages']['anchors_s'] = time.perf_counter() - t_run

    # walk-forward folds: the yD_hat path (selected config) and the D1 / D1Y comparison path
    t0 = time.perf_counter()
    yhat, fold_meta, comp = {m: [] for m in cfg['markets']}, [], {m: [] for m in cfg['markets']}
    fold_anchors = [a for a in anchors if a != ro['official_anchor']]
    for qs, qe in quarter_folds(cfg):
        a = anchor_for(qs, fold_anchors)
        for m in cfg['markets']:
            rec = anchors_done[(a, m)]
            conf = rec['config']
            spec = rec['specs'][spec_id(conf['experiment'], conf['K'], conf['model'], None)]
            out, meta = run_fold(cfg, inputs, m, qs, qe, spec, a, conf['config_id'], provenance, 'selected')
            yhat[m].append(out)
            fold_meta.append(meta)
            timing['fits']['tree_fold'] += 1
            log(f'  fold {fold_name(qs)} {m} (anchor {a}) {meta["seconds"]:.1f}s')
            if 'D1Y' in [e['id'] for e in cfg['experiment']]:
                for exp in ['D1', 'D1Y']:
                    sp = rec['specs'][spec_id(exp, None, conf['model'], None)]
                    if spec_id(exp, None, conf['model'], None) == spec_id(conf['experiment'], conf['K'],
                                                                          conf['model'], None):
                        o, mt = out.copy(), dict(meta, role=f'comparison_{exp}')
                    else:
                        o, mt = run_fold(cfg, inputs, m, qs, qe, sp, a, short_hash([a, m, exp, sp['hp_id']]),
                                         provenance, f'comparison_{exp}')
                        timing['fits']['tree_fold'] += 1
                    comp[m].append(o.assign(role=f'comparison_{exp}'))
                    fold_meta.append(mt)
    timing['stages']['folds_s'] = time.perf_counter() - t0
    fdir_out = tmp / 'folds'
    fdir_out.mkdir(parents=True, exist_ok=True)
    yhat = {m: pd.concat(v, ignore_index=True) for m, v in yhat.items()}
    for m in cfg['markets']:
        yhat[m].to_parquet(fdir_out / f'yhat_{m}.parquet', index=False)
        if comp[m]:
            pd.concat(comp[m], ignore_index=True).to_parquet(fdir_out / f'comparison_{m}.parquet', index=False)
    write_csv(fdir_out / 'folds.csv', pd.DataFrame(fold_meta))

    # final daily refit on T∪V
    t0 = time.perf_counter()
    mdir = tmp / 'final'
    finals = {}
    for m in cfg['markets']:
        finals[m] = run_final(cfg, inputs, m, anchors_done[(ro['official_anchor'], m)], provenance, mdir)
        timing['fits']['tree_final'] += len(finals[m]['specs'])
        timing['fits']['linear'] += len(finals[m]['linear_controls']) + 1
        log(f'  final refit {m} ({len(finals[m]["specs"])} {family_name(cfg)} specs + linear controls + HAR)')
    write_json(mdir / 'final.json', finals)
    timing['stages']['final_s'] = time.perf_counter() - t0

    # g_b per market x checkpoint
    t0 = time.perf_counter()
    gbs = {}
    for m in cfg['markets']:
        for b in icfg['checkpoints']:
            intr = inputs.intraday(m, b)
            frame = gb_sample(yhat[m], intr)
            tag = b.replace(':', '')
            rec = run_gb(icfg, frame, m, b, tmp / 'gb' / m / tag)
            rec['sample_hash_final'] = sample_hash(frame[(frame.date >= icfg['schedule']['final_fit'][0]) &
                                                         (frame.date < icfg['schedule']['final_fit'][1])])
            gbs[f'{m}/{b}'] = rec
            timing['fits']['gb_linear'] += 2
            timing['fits']['gb_lgbm'] += len(icfg['models']['lgbm']['grid']) + 1
            log(f'  g_b {m} {b} done')
    write_json(tmp / 'gb' / 'gb.json', gbs)
    timing['stages']['gb_s'] = time.perf_counter() - t0

    # summaries (validation and walk-forward; written, not printed)
    sc = pd.concat(scores_all, ignore_index=True)
    write_csv(tmp / 'anchor_scores.csv', sc)
    write_validation_summaries(tmp, cfg, anchors_done, anchors, yhat, comp, gbs)
    timing['total_s'] = time.perf_counter() - t_run
    n_tree = timing['fits']['tree_anchor'] + timing['fits']['tree_fold'] + timing['fits']['tree_final']
    if len(family) != 1:
        raise AssertionError('per-library fit counts assume one daily tree family per run')
    timing['models_trained'] = {f'daily_{LIB_NAME[lib].lower()}': (n_tree if lib in family else 0)
                                for lib in ('xgb', 'catboost', 'lgbm')}
    timing['models_trained']['note'] = (f'daily family {family_name(cfg)}; not trained: '
                                        f'{", ".join(cfg["family"].get("not_trained", []))}')
    write_json(tmp / 'timing.json', timing)
    write_json(tmp / 'config_resolved.json', dict(daily=public(cfg), intraday=public(icfg),
                                                  daily_hash=config_hash(cfg), intraday_hash=config_hash(icfg),
                                                  sources=dict(daily=cfg.get('_sources'), intraday=icfg.get('_sources'))))
    write_json(tmp / 'run.json', dict(run_id=rid, run_kind='full', started=started, finished=now(), git=state,
                                      feature_version=man['feature_version'], feature_fingerprint=man['fingerprint'],
                                      versions=versions(), environment=environment(cfg), read_log=inputs.read_log,
                                      test_period_read=False, disclosure=disclosure(cfg), excluded_sessions=EXCLUDED))
    shutil.rmtree(tmp / 'units')
    freeze(tmp)
    (tmp / 'report.md').write_text(report_validation_md(tmp))
    tmp.rename(run_dir)
    log(f'done in {hms(timing["total_s"])}; metrics not shown. `python -m auction_models view-full {run_dir}` records '
        'the first viewing; `evaluate-test` scores the frozen models on the test period once.')
    return run_dir


FROZEN_GLOBS = ['final/**/*', 'gb/**/*', 'selection/*.json', 'folds/*.parquet', 'config_resolved.json']


def freeze(run_dir):
    run_dir = Path(run_dir)
    files = sorted({p for g in FROZEN_GLOBS for p in run_dir.glob(g) if p.is_file()})
    write_json(run_dir / 'freeze.json', dict(frozen_at=now(), files={str(p.relative_to(run_dir)): sha256_file(p)
                                                                     for p in files}))


def verify_frozen(run_dir):
    fr = read_json(Path(run_dir) / 'freeze.json')
    bad = [f for f, h in fr['files'].items() if sha256_file(Path(run_dir) / f) != h]
    if bad:
        raise AssertionError(f'frozen files changed: {bad[:5]}')
    return fr


# ---------------------------------------------------------------- validation summaries (pre-test)

def write_validation_summaries(d, cfg, anchors_done, anchors, yhat, comp, gbs):
    rows = []
    for (a, m), rec in anchors_done.items():
        if a not in anchors:
            continue
        s = rec['selection']
        rows.append(dict(anchor=a, market=m, official=rec['official'], n_fit_rows=rec['n_fit_rows'],
                         n_valid_rows=rec['n_valid_rows'], E_star=s['experiment']['E_star'],
                         K_star=s['K']['K_star'], candidates='|'.join(s['experiment']['candidates']),
                         config_id=rec['config']['config_id'], hp_id=rec['config']['hp_id'],
                         best_n_trees=rec['config']['best_n_trees'],
                         **{f'R_{e}': r for e, r in s['experiment']['R'].items()},
                         rmse_ma22=rec['baselines_rmse']['ma22'], rmse_naive_last=rec['baselines_rmse']['naive_last'],
                         **{f'd1y_{k}': v for k, v in rec['d1_vs_d1y'].get(rec['family'][0], {}).items()
                            if k != 'dm_ci95'}))
    write_csv(Path(d) / 'anchors_summary.csv', pd.DataFrame(rows))
    ctrl = [c for rec in anchors_done.values() for c in rec['controls']]
    if ctrl:
        write_csv(Path(d) / 'official_controls.csv', pd.DataFrame(ctrl))
    # walk-forward out-of-sample daily errors by fold and calendar month (before any test data)
    wf = []
    for m, f in yhat.items():
        paths = {'selected': f}
        if comp[m]:
            c = pd.concat(comp[m], ignore_index=True)
            for r in ['comparison_D1', 'comparison_D1Y']:
                paths[r] = c[c.role == r]
        for role, g in paths.items():
            e = g.yD_hat - g.y
            ma = g.a_ma22 - g.y
            for key, lab in [('fold', g.fold), ('month', g.date.str[:7]), ('month_of_year', g.date.str[5:7])]:
                agg = pd.DataFrame({'g': lab.to_numpy(), 'e': e.to_numpy(), 'ma': ma.to_numpy()}).groupby('g')
                for gname, x in agg:
                    wf.append(dict(market=m, role=role, group_type=key, group=gname, n=len(x),
                                   rmse=math.sqrt((x.e ** 2).mean()), rmse_ma22=math.sqrt((x.ma ** 2).mean()),
                                   mean_error=x.e.mean(), share_over=(x.e > 0).mean()))
    write_csv(Path(d) / 'walkforward_oos.csv', pd.DataFrame(wf))
    gv = []
    for key, r in gbs.items():
        base = dict(market=r['market'], checkpoint=r['checkpoint'], n_train=r['n_train'], n_valid=r['n_valid'],
                    selected=r['selected'], lgbm_best_n_trees=r['lgbm_best_n_trees'])
        gv.append(dict(base, **{f'rmse_{k}': v for k, v in r['valid_rmse'].items()}))
    write_csv(Path(d) / 'gb_valid.csv', pd.DataFrame(gv))


def _f(v, d=4):
    return '—' if v is None or (isinstance(v, float) and not np.isfinite(v)) else f'{v:.{d}f}'


def report_validation_md(d):
    d = Path(d)
    run = read_json(d / 'run.json')
    sch = read_json(d / 'selection' / 'schedule.json')
    an = pd.read_csv(d / 'anchors_summary.csv')
    tm = read_json(d / 'timing.json')
    gv = pd.read_csv(d / 'gb_valid.csv')
    fam = ' + '.join(LIB_NAME[m] for m in tm['family'])
    mt = tm['models_trained']
    L = [f'# 完整运行 {run["run_id"]}：选择、walk-forward 与 g_b（测试前）', '',
         '> ' + run['disclosure'], '', '> ' + EXCLUDED, '',
         f'- git {run["git"]["commit"][:12]}，特征 {run["feature_version"]} `{run["feature_fingerprint"][:16]}`',
         f'- 日程：{sch["schedule"]}（首锚点 {hms(sch["T1_s"])}，预计 {hms(sch["projected_s"])}，预算 '
         f'{hms(sch["budget_s"])}）；锚点 {", ".join(sch["anchors"])}',
         f'- 训练的模型：日频 {fam}（锚点 {tm["fits"]["tree_anchor"]}、折 {tm["fits"]["tree_fold"]}、最终 '
         f'{tm["fits"]["tree_final"]}），线性/HAR {tm["fits"]["linear"]} 次，g_b 线性 {tm["fits"]["gb_linear"]}、LightGBM '
         f'{tm["fits"]["gb_lgbm"]} 次；日频 XGBoost {mt["daily_xgboost"]} 次、CatBoost {mt["daily_catboost"]} 次、'
         f'LightGBM {mt["daily_lightgbm"]} 次',
         f'- 耗时：{hms(tm["total_s"])}（锚点 {hms(tm["stages"]["anchors_s"])}，折 {hms(tm["stages"]["folds_s"])}，'
         f'最终 {hms(tm["stages"]["final_s"])}，g_b {hms(tm["stages"]["gb_s"])}）', '',
         f'## 各锚点的选择（{fam} 内，内部验证 RMSE，log 空间）', '',
         '| 锚点 | 市场 | 拟合行 | E* | K* | 候选 | R(D1) | R(D3) | R(D2,K*) | R(D1Y) | D1Y vs D1 | MA22 |',
         '|---|---|---|---|---|---|---|---|---|---|---|---|']
    for r in an.itertuples():
        L.append(f'| {r.anchor} | {r.market} | {r.n_fit_rows} | {r.E_star} | {r.K_star} | {r.candidates} | '
                 f'{_f(r.R_D1)} | {_f(r.R_D3)} | {_f(r.R_D2)} | {_f(getattr(r, "R_D1Y", None))} | '
                 f'{_f(getattr(r, "d1y_pct_change", None), 2)}% (DM p {_f(getattr(r, "d1y_dm_p", None), 3)}) | '
                 f'{_f(r.rmse_ma22)} |')
    L += ['', '官方锚点 2025-07-01 = T→V；其余锚点只用锚点前数据。D1Y vs D1 为 RMSE 的相对变化（负为 D1Y 更好），'
          'DM-NW 只作解释。', '', '## g_b 验证（2025Q1–Q2，RMSE）', '',
          '| 市场 | 检查点 | n 训练 | n 验证 | B0 | B1 | I0-线性 | I0-LGBM | 选择 |', '|---|---|---|---|---|---|---|---|---|']
    for r in gv.itertuples():
        L.append(f'| {r.market} | {r.checkpoint} | {r.n_train} | {r.n_valid} | {_f(r.rmse_B0)} | {_f(r.rmse_B1)} | '
                 f'{_f(r.rmse_linear)} | {_f(r.rmse_lgbm)} | {r.selected} |')
    L += ['', '测试期尚未读取；`evaluate-test` 在冻结后执行一次。', '']
    return '\n'.join(L)


def view_full(run_dir, log=print):
    run_dir = Path(run_dir)
    vpath = run_dir / 'viewing.json'
    if vpath.exists():
        v = read_json(vpath)
    else:
        v = dict(run_id=run_dir.name, run_kind='full', first_viewed_at=now(),
                 note='first time the validation results of this full run were displayed (auction_models view-full)')
        write_json(vpath, v)
    log(f'first viewed at {v["first_viewed_at"]}')
    log((run_dir / 'report.md').read_text())
    return v


# ---------------------------------------------------------------- single test evaluation

def evaluate_test(run_dir, data_dir=None, allow_dirty=False, git=None, log=print):
    run_dir = Path(run_dir)
    tdir = run_dir / 'test'
    if tdir.exists():
        raise FileExistsError(f'{tdir} exists: the test period is evaluated once per run')
    fr = verify_frozen(run_dir)
    state = git if git is not None else git_state()
    if not allow_dirty:
        require_clean(state)
    started = now()
    t_run = time.perf_counter()
    data_dir = Path(data_dir or ROOT / 'Data')
    fdir = feature_dir(data_dir)
    man = manifest(fdir)
    run = read_json(run_dir / 'run.json')
    if man['fingerprint'] != run['feature_fingerprint']:
        raise ValueError('feature version differs from the frozen run')
    resolved = read_json(run_dir / 'config_resolved.json')
    cfg, icfg = resolved['daily'], resolved['intraday']
    split = cfg['split']
    ts = split['test_start']
    finals = read_json(run_dir / 'final' / 'final.json')
    gbs = read_json(run_dir / 'gb' / 'gb.json')
    provenance = dict(feature_version=man['feature_version'], feature_fingerprint=man['fingerprint'],
                      profile_spec=man['config'].get('profile'), run_id=run_dir.name, run_kind='full')
    tdir_tmp = run_dir / '.test-tmp'
    if tdir_tmp.exists():
        shutil.rmtree(tdir_tmp)
    tdir_tmp.mkdir()
    write_json(tdir_tmp / 'started.json', dict(started=started, git=state))
    profiles, _ = load_profiles(fdir, '9999-12-31', cfg['clustering']['profiles'])
    cols = list(dict.fromkeys(daily_columns(cfg) + ['d_ma22']))
    metrics_rows, inc_rows, groups, group_inc, gb_rows, gb_groups, checks = [], [], [], [], [], [], []
    for m in cfg['markets']:
        daily, _ = load_daily(fdir, m, '9999-12-31', cols)
        ctx = MarketContext(cfg, daily, profiles, m, split['train_start'], ts, provenance)
        del daily
        fin = finals[m]
        # rebuilt clustering parameters must equal the frozen artifacts
        tr = read_json(run_dir / 'final' / m / 'profile_transform.json')
        if canonical(clean(ctx.transform.to_dict())) != canonical(tr['transform']):
            raise AssertionError(f'{m}: rebuilt profile transform differs from the frozen one')
        for k, fname in fin['clusters'].items():
            art = read_json(run_dir / 'final' / m / fname)
            new = clean(ctx.cluster_model(int(k)).artifact)
            for key in ['fit_data_hash', 'centers_z', 'sizes']:
                if canonical(new[key]) != canonical(art[key]):
                    raise AssertionError(f'{m} K{k}: rebuilt {key} differs from the frozen artifact')
        checks.append(dict(market=m, transform_equal=True, clusters_equal=sorted(fin['clusters'])))
        rows = ctx.rows
        score = (rows.date >= ts).to_numpy()
        test = rows.loc[score].reset_index(drop=True)
        y = test.y.to_numpy(float)
        thash = sample_hash(test)
        preds = {'naive_last': test.a_last.to_numpy(float), 'ma22': test.a_ma22.to_numpy(float)}
        with open(run_dir / 'final' / m / 'har.pkl', 'rb') as fh:
            h = pickle.load(fh)
        preds['har'] = h['est'].predict(h['design'].transform(test))
        for model, rec in fin['linear_controls'].items():
            with open(run_dir / 'final' / m / rec['file'], 'rb') as fh:
                h = pickle.load(fh)
            preds[f'linear_D1_{model}'] = h['est'].predict(h['design'].transform(test))
        for sid, spec in fin['specs'].items():
            inp = tree_inputs(ctx, spec['experiment'], spec['K'], spec['model'], score)
            if inp['column_hash'] != spec['column_hash']:
                raise AssertionError(f'{m} {sid}: column list differs from the frozen model')
            tm = TreeModel.load(run_dir / 'final' / m / sid)
            if tm.num_trees() != spec['best_n_trees']:
                raise AssertionError(f'{m} {sid}: saved model has {tm.num_trees()} trees')
            preds[sid] = tm.predict(inp['x_score'])
        c_final = fin['c_final']
        sse_ma = float(((preds['ma22'] - y) ** 2).sum())
        for name, p in preds.items():
            e = p - y
            metrics_rows.append(dict(market=m, prediction=name, c_final=name == c_final, n=len(y),
                                     rmse=math.sqrt((e ** 2).mean()), mae=float(np.abs(e).mean()),
                                     mean_error=float(e.mean()), r2_oos_vs_ma22=1 - float((e ** 2).sum()) / sse_ma,
                                     sample_hash=thash))
        dates = test.date.to_numpy()
        lib = cfg['family']['selection'][0]
        d1, d1y = spec_id('D1', None, lib, None), spec_id('D1Y', None, lib, None)
        pairs = [(c_final, 'ma22'), (c_final, 'har')] + [(c_final, f'linear_D1_{x}') for x in fin['linear_controls']]
        if d1y in preds:
            pairs.append((d1y, d1))
        for sid in fin['specs']:
            if sid.startswith('D2') or sid.startswith('D3'):
                pairs.append((sid, d1))
        k_star = read_json(run_dir / 'selection' / f"{ts}.json")[m]['selection']['K']['K_star']
        ks = {int(s['K']) for s in fin['specs'].values() if s['experiment'] == 'D2'} | {int(k_star)}
        clusters = {k: np.asarray(ctx.with_clusters(k)[0])[score] for k in ks}
        group_inc += grouped_increments(test, preds, d1, fin['specs'], clusters, k_star,
                                        dict(market=m, stage='daily'))
        for a, b in pairs:
            dm = dm_nw(dates, preds[a] - y, preds[b] - y)
            ra, rb = math.sqrt(((preds[a] - y) ** 2).mean()), math.sqrt(((preds[b] - y) ** 2).mean())
            inc_rows.append(dict(market=m, model=a, reference=b, rmse=ra, rmse_reference=rb,
                                 pct_change=(ra / rb - 1) * 100, dm_stat=dm['stat'], dm_p=dm['p_value'],
                                 dm_ci95_low=dm['ci95'][0], dm_ci95_high=dm['ci95'][1], sessions=dm['T'],
                                 sample_hash=thash))
        groups += grouped_errors(test, {k: preds[k] for k in [c_final, 'ma22', 'har', d1, d1y] if k in preds},
                                 dict(market=m, stage='daily'))
        # intraday on the test period: yD_hat from the final C_final model
        yh = test[['security_id', 'date', 'market', 'y', 'a_ma22', 'logmcap_lag1', 'd_ma22']].copy()
        yh['yD_hat'] = preds[c_final]
        yh['train_cutoff'] = ts
        for b in icfg['checkpoints']:
            intr, _ = load_intraday(fdir, m, b, ts, '9999-12-31')
            frame = gb_sample(yh, intr)
            require_out_of_sample(frame)
            rec = gbs[f'{m}/{b}']
            gp = gb_predict(run_dir / 'gb' / m / b.replace(':', ''), rec, frame)
            yy = frame.y.to_numpy(float)
            fh = sample_hash(frame)
            r = {k: math.sqrt(((v - yy) ** 2).mean()) for k, v in gp.items()}
            row = dict(market=m, checkpoint=b, n=len(frame), sample_hash=fh, selected=rec['selected'],
                       **{f'rmse_{k}': v for k, v in r.items()},
                       **{f'mae_{k}': float(np.abs(v - yy).mean()) for k, v in gp.items()},
                       **{f'mean_error_{k}': float((v - yy).mean()) for k, v in gp.items()},
                       pct_selected_vs_B0=(r['selected'] / r['B0'] - 1) * 100,
                       pct_selected_vs_B1=(r['selected'] / r['B1'] - 1) * 100)
            for x in ['linear', 'lgbm', 'selected']:
                for base in ['B0', 'B1']:
                    dm = dm_nw(frame.date.to_numpy(), gp[x] - yy, gp[base] - yy)
                    row[f'dm_{x}_vs_{base}_stat'], row[f'dm_{x}_vs_{base}_p'] = dm['stat'], dm['p_value']
            gb_rows.append(row)
            gb_groups += grouped_errors(frame, {k: gp[k] for k in ['B0', 'B1', 'selected']},
                                        dict(market=m, stage='intraday', checkpoint=b))
            log(f'  test {m} {b} scored')
        del ctx, rows, test
    write_csv(tdir_tmp / 'test_metrics.csv', pd.DataFrame(metrics_rows))
    write_csv(tdir_tmp / 'test_increments.csv', pd.DataFrame(inc_rows))
    write_csv(tdir_tmp / 'test_groups_daily.csv', pd.DataFrame(groups))
    write_csv(tdir_tmp / 'test_group_increments.csv', pd.DataFrame(group_inc))
    write_csv(tdir_tmp / 'test_gb.csv', pd.DataFrame(gb_rows))
    write_csv(tdir_tmp / 'test_groups_gb.csv', pd.DataFrame(gb_groups))
    write_json(tdir_tmp / 'test_evaluation.json', dict(
        run_id=run_dir.name, started=started, finished=now(), git=state, frozen_at=fr['frozen_at'],
        frozen_files_verified=len(fr['files']), rebuilt_parameter_checks=checks,
        test_window=[ts, 'data end'], seconds=time.perf_counter() - t_run,
        disclosure=run['disclosure'],
        note='single evaluation of the frozen models; grouped results are descriptive and are not used to tune '
             'anything. extreme_volume_expost uses the realised outcome and is a reporting label only.',
        excluded_sessions=EXCLUDED))
    (tdir_tmp / 'report_test.md').write_text(report_test_md(run_dir, tdir_tmp))
    tdir_tmp.rename(tdir)
    log(f'test evaluation -> {tdir}')
    return tdir


def report_test_md(run_dir, tdir):
    tm = pd.read_csv(Path(tdir) / 'test_metrics.csv')
    ti = pd.read_csv(Path(tdir) / 'test_increments.csv')
    gb = pd.read_csv(Path(tdir) / 'test_gb.csv')
    run = read_json(Path(run_dir) / 'run.json')
    L = [f'# 测试集评估（一次）：{Path(run_dir).name}', '', '> ' + run['disclosure'], '', '> ' + EXCLUDED, '',
         '## 日频（测试期 2025-07-01 起；log 空间）', '',
         '| 市场 | 预测 | C_final | n | RMSE | MAE | 平均误差 | R²_OOS vs MA22 |', '|---|---|---|---|---|---|---|---|']
    for r in tm.itertuples():
        L.append(f'| {r.market} | {r.prediction} | {"✓" if r.c_final else ""} | {r.n} | {_f(r.rmse)} | {_f(r.mae)} | '
                 f'{_f(r.mean_error)} | {_f(r.r2_oos_vs_ma22)} |')
    L += ['', '| 市场 | 模型 | 参照 | RMSE 变化 % | DM 统计量 | p | 会话数 |', '|---|---|---|---|---|---|---|']
    for r in ti.itertuples():
        L.append(f'| {r.market} | {r.model} | {r.reference} | {_f(r.pct_change, 2)} | {_f(r.dm_stat, 2)} | '
                 f'{_f(r.dm_p, 3)} | {r.sessions} |')
    L += ['', '## 盘中修正（测试期；RMSE）', '',
          '| 市场 | 检查点 | n | B0 | B1 | I0-线性 | I0-LGBM | 所选 | 所选 vs B0 % | 所选 vs B1 % |',
          '|---|---|---|---|---|---|---|---|---|---|']
    for r in gb.itertuples():
        L.append(f'| {r.market} | {r.checkpoint} | {r.n} | {_f(r.rmse_B0)} | {_f(r.rmse_B1)} | {_f(r.rmse_linear)} | '
                 f'{_f(r.rmse_lgbm)} | {r.selected} | {_f(r.pct_selected_vs_B0, 2)} | {_f(r.pct_selected_vs_B1, 2)} |')
    L += ['', '分组结果见 `test_groups_daily.csv`、`test_groups_gb.csv`（mean_error > 0 为高估）；'
          'D2/D3 相对 D1 的分组差见 `test_group_increments.csv`。均只作描述，不用于调参。', '']
    return '\n'.join(L)


PUBLISH_FULL = ['report.md', 'run.json', 'config_resolved.json', 'timing.json', 'viewing.json', 'freeze.json',
                'anchors_summary.csv', 'anchor_scores.csv', 'official_controls.csv', 'walkforward_oos.csv',
                'gb_valid.csv', 'selection', 'folds/folds.csv', 'gb/gb.json', 'final/final.json', 'test']


def publish_full(run_dir, results_root=None, log=print):
    run_dir = Path(run_dir)
    dest = Path(results_root or ROOT / 'results') / f'full-{run_dir.name}'
    dest.mkdir(parents=True, exist_ok=True)
    for item in PUBLISH_FULL:
        src = run_dir / item
        if not src.exists():
            continue
        if src.is_dir():
            for p in src.rglob('*'):
                if p.is_file() and p.suffix in ('.json', '.csv', '.md'):
                    t = dest / p.relative_to(run_dir)
                    t.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, t)
        else:
            t = dest / item
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, t)
    log(f'published summaries -> {dest}')
    return dest
