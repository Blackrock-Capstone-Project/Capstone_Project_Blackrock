"""Supplementary forecast evaluation of the closing-auction volume models (post hoc, pre-test rows only).

What this module does
  * Re-scores the saved walk-forward out-of-sample predictions (2023Q3-2025Q2, date < test_start) of the full runs
    6a5519f0661f (XGBoost) and 6a10738df5d2 (CatBoost). These are predictions of the ROLLING SELECTION PROCEDURE: the
    configuration can change at each anchor (NYSE 2024Q1-Q2 used D1Y); they are not the frozen final model.
  * Adds two baselines that were not saved row by row for the folds - HAR and linear D1 (OLS) - by refitting them on
    exactly the walk-forward windows [train_start, fold start). Only rows with date < test_start are read.
  * Never reads test-period rows and never calls evaluate-test. Test-period numbers in the report are copied from the
    published test summaries of each run (or derived from them algebraically, e.g. R2 from two RMSEs on one sample).

Pre-specified conventions (fixed before any new number was computed, documented in the README)
  * Target space: y = log1p(V), V = listing-venue closing-cross shares. Volume-space prediction V_hat = expm1(p),
    with p < 0 clipped to V_hat = 0 and counted (expm1 of a log forecast is not the conditional mean of V).
  * Ratio metrics use rows with V > 0 only; rows with V == 0 are counted and excluded from those denominators.
  * Accurate: |V_hat - V| / V <= 0.20; rough: <= 0.50; severe over-estimate: (V_hat - V) / V > 0.50 (exploratory
    thresholds, not literature or desk standards). Hypothetical participation = 0.05 V_hat / V; "> 6%" <=> ratio > 1.2.
  * Daily cross-sectional Spearman IC: average ranks for ties; a session needs >= MIN_IC_N valid rows and
    non-constant predicted and realised series, otherwise the session is skipped and counted.
  * Block bootstrap: circular moving blocks of whole sessions (all stocks of a drawn session kept), model and
    baseline resampled with the same draws; block lengths BLOCK_LENGTHS, main BLOCK_MAIN, B draws, fixed seed.
"""
import argparse
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .data import feature_dir, manifest, sample_hash
from .evaluate import dm_nw, nw_bandwidth
from .experiment import ROOT, git_state, sha256_file
from .io import read_json, write_csv, write_json
from .partial import now

MIN_IC_N = 30
ACCURATE, ROUGH, SEVERE_OVER = 0.20, 0.50, 0.50
ORDER_SHARE, PART_LIMIT = 0.05, 0.06
EPS = 1e-9                          # boundary tolerance for float round trips (log1p/expm1), fixed in advance
SMALL_V = 100                       # sensitivity only: rows with V < 100 shares, defined before computing
BLOCK_LENGTHS = (5, 10, 20)
BLOCK_MAIN = 10
N_BOOT = 2000
SEED = 20261203
RUNS = {'xgb': '6a5519f0661f', 'cat': '6a10738df5d2'}
PRIMARY = 'xgb_selected'
BASELINES = ['ma22', 'har', 'ols_D1']


# ---------------------------------------------------------------- volume space and ratio metrics

def to_volume(p):
    """expm1 of a log1p forecast; negative values clipped to 0. Returns (volume, n_clipped)."""
    v = np.expm1(np.asarray(p, float))
    neg = v < 0
    return np.where(neg, 0.0, v), int(neg.sum())


def ratio_metrics(y, p):
    """Success rates and hypothetical participation on rows with realised volume > 0 (y in log1p space)."""
    v = np.expm1(np.asarray(y, float))
    vh, clipped = to_volume(p)
    ok = np.isfinite(v) & np.isfinite(vh) & (v > 0)
    n_all = len(v)
    rel = (vh[ok] - v[ok]) / v[ok]
    a = np.abs(rel)
    part = ORDER_SHARE * vh[ok] / v[ok]
    n = int(ok.sum())
    out = dict(n_rows=n_all, n_valid=n, n_zero_or_invalid_actual=int(n_all - n), n_pred_clipped=clipped,
               coverage=n / n_all if n_all else float('nan'))
    for name, mask in [('accurate_20', a <= ACCURATE + EPS), ('rough_50', a <= ROUGH + EPS),
                       ('severe_over_50', rel > SEVERE_OVER + EPS), ('severe_under_50', rel < -SEVERE_OVER - EPS),
                       ('part_over_6pct', part > PART_LIMIT * (1 + EPS))]:
        k = int(mask.sum())
        out[f'{name}_n'] = k
        out[f'{name}_rate'] = k / n if n else float('nan')
    for q in (5, 25, 50, 75, 95):
        out[f'part_p{q}'] = float(np.percentile(part, q)) if n else float('nan')
    out['part_mean'] = float(part.mean()) if n else float('nan')
    return out


def error_metrics(y, p, p_base=None):
    y, p = np.asarray(y, float), np.asarray(p, float)
    e = p - y
    ae = np.abs(e)
    v = np.expm1(y)
    vh, _ = to_volume(p)
    out = dict(n=len(y), rmse_log=float(np.sqrt(np.mean(e ** 2))), mae_log=float(ae.mean()),
               mean_error_log=float(e.mean()), median_error_log=float(np.median(e)),
               abs_err_p50=float(np.percentile(ae, 50)), abs_err_p90=float(np.percentile(ae, 90)),
               abs_err_p99=float(np.percentile(ae, 99)), mae_shares=float(np.abs(vh - v).mean()),
               median_abs_err_shares=float(np.median(np.abs(vh - v))), mean_error_shares=float((vh - v).mean()))
    if p_base is not None:
        out.update(oos_comparison(y, p, p_base))
    return out


def oos_comparison(y, p, p_base):
    """R2_OOS = 1 - SSE_model / SSE_base on one common sample; relative RMSE / MAE changes in percent."""
    y, p, b = (np.asarray(a, float) for a in (y, p, p_base))
    sse, sse_b = float(((p - y) ** 2).sum()), float(((b - y) ** 2).sum())
    mae, mae_b = float(np.abs(p - y).mean()), float(np.abs(b - y).mean())
    return dict(r2_oos=1 - sse / sse_b if sse_b > 0 else float('nan'),
                rmse_pct_change=(math.sqrt(sse / sse_b) - 1) * 100 if sse_b > 0 else float('nan'),
                mae_pct_change=(mae / mae_b - 1) * 100 if mae_b > 0 else float('nan'))


# ---------------------------------------------------------------- rank IC

def daily_rank_ic(dates, pred, real, min_n=MIN_IC_N):
    """Per-session Spearman correlation (average ranks for ties). Returns a frame indexed by date with columns
    n, ic, status in {'ok', 'too_few', 'constant'}; ic is NaN unless status == 'ok'."""
    df = pd.DataFrame({'d': np.asarray(dates), 'p': np.asarray(pred, float), 'r': np.asarray(real, float)})
    df = df[np.isfinite(df.p) & np.isfinite(df.r)]
    g = df.groupby('d', sort=True)
    df['rp'] = g.p.rank(method='average')
    df['rr'] = g.r.rank(method='average')
    out = []
    for d, s in df.groupby('d', sort=True):
        n = len(s)
        if n < min_n:
            out.append((d, n, np.nan, 'too_few'))
            continue
        a, b = s.rp.to_numpy() - s.rp.mean(), s.rr.to_numpy() - s.rr.mean()
        den = math.sqrt(float(a @ a) * float(b @ b))
        if den == 0:
            out.append((d, n, np.nan, 'constant'))
            continue
        out.append((d, n, float(a @ b) / den, 'ok'))
    return pd.DataFrame(out, columns=['date', 'n', 'ic', 'status']).set_index('date')


def nw_mean_test(x):
    """Mean of a daily series with a Newey-West standard error (same bandwidth rule as dm_nw); two-sided p."""
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    t = len(x)
    lag = nw_bandwidth(t)
    u = x - x.mean()
    lrv = float(u @ u) / t
    for j in range(1, lag + 1):
        lrv += 2 * (1 - j / (lag + 1)) * float(u[j:] @ u[:-j]) / t
    se = math.sqrt(lrv / t) if lrv > 0 else float('nan')
    stat = x.mean() / se if se and se > 0 else float('nan')
    p = math.erfc(abs(stat) / math.sqrt(2)) if np.isfinite(stat) else float('nan')
    return dict(T=t, mean=float(x.mean()), se=se, stat=float(stat), p_value=p, bandwidth=lag)


def ic_summary(ic):
    ok = ic[ic.status == 'ok'].ic
    return dict(sessions=len(ic), sessions_valid=int(len(ok)), sessions_too_few=int((ic.status == 'too_few').sum()),
                sessions_constant=int((ic.status == 'constant').sum()), mean=float(ok.mean()),
                median=float(ok.median()), std=float(ok.std(ddof=1)), share_positive=float((ok > 0).mean()))


# ---------------------------------------------------------------- session block bootstrap

def block_indices(t, length, n_boot, rng):
    """Circular moving-block draws over t ordered sessions; returns (n_boot, t) session indices."""
    nb = int(math.ceil(t / length))
    starts = rng.integers(0, t, size=(n_boot, nb))
    idx = (starts[:, :, None] + np.arange(length)[None, None, :]) % t
    return idx.reshape(n_boot, -1)[:, :t]


def session_stats(dates, y, preds):
    """Per-session sufficient statistics: n, SSE and SAE per prediction (sessions sorted)."""
    df = pd.DataFrame({'d': np.asarray(dates)})
    y = np.asarray(y, float)
    for k, p in preds.items():
        e = np.asarray(p, float) - y
        df[f'sse_{k}'] = e ** 2
        df[f'sae_{k}'] = np.abs(e)
    g = df.groupby('d', sort=True)
    out = g.sum()
    out['n'] = g.size()
    return out


def bootstrap(stats, ic, pairs, length, n_boot=N_BOOT, seed=SEED):
    """Paired session-block bootstrap. stats: session_stats frame; ic: {name: Series of daily IC on the same session
    index (NaN = invalid session)}; pairs: [(model, base)]. Same draws for every model and baseline. Returns rows with
    point estimates and 2.5/97.5 percentiles for RMSE / MAE % change, R2_OOS and the mean-IC difference, plus the
    model's own mean IC."""
    rng = np.random.default_rng(seed)
    t = len(stats)
    idx = block_indices(t, length, n_boot, rng)
    w = np.stack([np.bincount(r, minlength=t) for r in idx]).astype(float)     # (B, t) session multiplicities
    rows = []
    for m, b in pairs:
        sse_m, sse_b = w @ stats[f'sse_{m}'].to_numpy(float), w @ stats[f'sse_{b}'].to_numpy(float)
        sae_m, sae_b = w @ stats[f'sae_{m}'].to_numpy(float), w @ stats[f'sae_{b}'].to_numpy(float)
        draws = dict(rmse_pct_change=(np.sqrt(sse_m / sse_b) - 1) * 100, mae_pct_change=(sae_m / sae_b - 1) * 100,
                     r2_oos=1 - sse_m / sse_b)
        point = dict(rmse_pct_change=(math.sqrt(stats[f'sse_{m}'].sum() / stats[f'sse_{b}'].sum()) - 1) * 100,
                     mae_pct_change=(stats[f'sae_{m}'].sum() / stats[f'sae_{b}'].sum() - 1) * 100,
                     r2_oos=1 - stats[f'sse_{m}'].sum() / stats[f'sse_{b}'].sum())
        for key, (im, ib) in ic.items():
            a = im.reindex(stats.index).to_numpy(float) if im is not None else None
            c = ib.reindex(stats.index).to_numpy(float) if ib is not None else None
            if a is not None:
                va = np.isfinite(a)
                draws[f'{key}_mean_model'] = (w[:, va] @ a[va]) / w[:, va].sum(axis=1)
                point[f'{key}_mean_model'] = float(np.nanmean(a))
            if a is not None and c is not None:
                both = np.isfinite(a) & np.isfinite(c)
                diff = a[both] - c[both]
                draws[f'{key}_diff'] = (w[:, both] @ diff) / w[:, both].sum(axis=1)
                point[f'{key}_diff'] = float(diff.mean())
        for stat, d in draws.items():
            rows.append(dict(model=m, baseline=b, statistic=stat, block_length=length, n_boot=n_boot, seed=seed,
                             estimate=point[stat], ci_low=float(np.percentile(d, 2.5)),
                             ci_high=float(np.percentile(d, 97.5)), boot_se=float(d.std(ddof=1)),
                             share_draws_below_zero=float((d < 0).mean())))
    return rows


# ---------------------------------------------------------------- calibration and multiple testing

def mincer_zarnowitz(dates, y, p):
    """y = a + b p by pooled OLS; Driscoll-Kraay covariance (session sums of scores, Bartlett kernel with the
    dm_nw bandwidth rule). Wald test of a = 0, b = 1 (2 df)."""
    from scipy import stats as st
    y, p = np.asarray(y, float), np.asarray(p, float)
    x = np.column_stack([np.ones_like(p), p])
    xtx = x.T @ x
    beta = np.linalg.solve(xtx, x.T @ y)
    e = y - x @ beta
    h = pd.DataFrame(x * e[:, None]).groupby(np.asarray(dates), sort=True).sum().to_numpy()
    t = len(h)
    lag = nw_bandwidth(t)
    s = h.T @ h
    for j in range(1, lag + 1):
        g = h[j:].T @ h[:-j]
        s += (1 - j / (lag + 1)) * (g + g.T)
    inv = np.linalg.inv(xtx)
    cov = inv @ s @ inv
    r = beta - np.array([0.0, 1.0])
    wald = float(r @ np.linalg.solve(cov, r))
    se = np.sqrt(np.diag(cov))
    return dict(n=len(y), sessions=t, bandwidth=lag, alpha=float(beta[0]), beta=float(beta[1]), se_alpha=float(se[0]),
                se_beta=float(se[1]), t_beta_eq_1=float((beta[1] - 1) / se[1]), wald_a0_b1=wald,
                wald_p=float(st.chi2.sf(wald, 2)))


def holm(pvalues):
    """Holm step-down adjusted p-values (same order as input)."""
    p = np.asarray(pvalues, float)
    m = len(p)
    order = np.argsort(p, kind='mergesort')
    adj = np.empty(m)
    run = 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, (m - i) * p[k]))
        adj[k] = run
    return adj


# ---------------------------------------------------------------- data: saved walk-forward predictions + baselines

def load_walkforward(data_dir, market):
    """Common walk-forward sample of one market with every prediction column. Asserts identical rows across runs."""
    base = None
    for tag, rid in RUNS.items():
        d = Path(data_dir) / 'experiments' / rid / 'folds'
        sel = pd.read_parquet(d / f'yhat_{market}.parquet')
        comp = pd.read_parquet(d / f'comparison_{market}.parquet', columns=['security_id', 'date', 'role', 'yD_hat'])
        keep = sel[['security_id', 'date', 'market', 'y', 'a_ma22', 'logmcap_lag1', 'd_ma22', 'fold', 'anchor',
                    'experiment']].rename(columns={'experiment': f'{tag}_selected_experiment'})
        keep[f'{tag}_selected'] = sel.yD_hat.to_numpy(float)
        for role in ['D1', 'D1Y']:
            c = comp[comp.role == f'comparison_{role}'][['security_id', 'date', 'yD_hat']]
            keep = keep.merge(c.rename(columns={'yD_hat': f'{tag}_{role}'}), on=['security_id', 'date'], how='left',
                              validate='one_to_one')
        if base is None:
            base = keep
        else:
            cols = [c for c in keep.columns if c.startswith(f'{tag}_')]
            m = base.merge(keep[['security_id', 'date', 'y'] + cols], on=['security_id', 'date'], how='outer',
                           validate='one_to_one', indicator=True, suffixes=('', '_other'))
            if (m._merge != 'both').any() or not np.allclose(m.y, m.y_other):
                raise AssertionError('walk-forward rows differ between the XGBoost and CatBoost runs')
            base = m.drop(columns=['_merge', 'y_other'])
    return base.sort_values(['date', 'security_id'], kind='mergesort').reset_index(drop=True)


def fit_fold_baselines(data_dir, out_path, log=print):
    """HAR and linear D1 (OLS) refit on [train_start, fold start) for every walk-forward fold; reads date < test_start
    only. Row-level output is local (Data/), never published."""
    from .full import Inputs, context, har_fit, linear_fit, load_configs, quarter_folds, fold_name
    fdir = feature_dir(Path(data_dir))
    cfg, icfg = load_configs(ROOT / 'experiments/daily_v2.toml', ROOT / 'experiments/intraday_v2.toml', fdir)
    end = cfg['split']['test_start']
    inputs = Inputs(cfg, icfg, fdir, end, icfg['schedule']['train'][0])
    for m, d in inputs.daily.items():
        if len(d) and d.date.max() >= end:
            raise AssertionError('test-period rows loaded')
    man = manifest(fdir)
    prov = dict(feature_version=man['feature_version'], feature_fingerprint=man['fingerprint'], run_kind='perf_eval')
    frames, meta = [], []
    for qs, qe in quarter_folds(cfg):
        for m in cfg['markets']:
            ctx = context(cfg, inputs, m, cfg['split']['train_start'], qs, qe, prov)
            rows = ctx.rows
            score = (rows.date >= qs).to_numpy()
            if (rows.loc[ctx.fit_rows].date >= qs).any() or rows.date.max() >= qe:
                raise AssertionError('fold window leak')
            sc = rows.loc[score]
            out = sc[['security_id', 'date', 'market', 'y']].copy()
            est, design, _ = har_fit(ctx)
            out['har'] = est.predict(design.transform(sc))
            est, design, info = linear_fit(ctx, 'D1', 'ols', {})
            out['ols_D1'] = est.predict(design.transform(sc))
            out['fold'] = fold_name(qs)
            frames.append(out)
            meta.append(dict(market=m, fold=fold_name(qs), fit_start=cfg['split']['train_start'], train_cutoff=qs,
                             n_fit_rows=int(ctx.fit_rows.sum()), n_pred_rows=int(score.sum())))
            log(f'  baselines {fold_name(qs)} {m}: fit {int(ctx.fit_rows.sum())}, predict {int(score.sum())}')
    df = pd.concat(frames, ignore_index=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out_path, index=False)
    max_read = max(d.date.max() for d in inputs.daily.values())
    write_json(out_path.with_suffix('.json'), dict(created=now(), folds=meta, read_log=inputs.read_log,
                                                    max_date_read=max_read, test_start=end, git=git_state(),
                                                    feature_fingerprint=man['fingerprint']))
    return df


def assemble(data_dir, baselines):
    frames = {}
    for m in ['NYSE', 'NASDAQ']:
        wf = load_walkforward(data_dir, m)
        b = baselines[baselines.market == m][['security_id', 'date', 'y', 'har', 'ols_D1']]
        x = wf.merge(b, on=['security_id', 'date'], how='outer', validate='one_to_one', indicator=True,
                     suffixes=('', '_b'))
        if (x._merge != 'both').any() or not np.allclose(x.y, x.y_b):
            raise AssertionError(f'{m}: refit baseline rows do not match the saved walk-forward rows')
        x = x.drop(columns=['_merge', 'y_b'])
        x['ma22'] = x.a_ma22
        frames[m] = x.sort_values(['date', 'security_id'], kind='mergesort').reset_index(drop=True)
    return frames


PRED_COLS = ['xgb_selected', 'xgb_D1', 'xgb_D1Y', 'cat_selected', 'cat_D1', 'ols_D1', 'har', 'ma22']


# ---------------------------------------------------------------- analysis

def analyse(frames, n_boot=N_BOOT, log=print):
    from .full import group_labels
    res = {k: [] for k in ['accuracy', 'ratio', 'ic', 'ic_daily_tests', 'dm', 'bootstrap', 'mz', 'groups', 'folds']}
    for m, f in frames.items():
        dates, y = f.date.to_numpy(), f.y.to_numpy(float)
        if not np.isfinite(f[PRED_COLS].to_numpy(float)).all():
            raise AssertionError('non-finite prediction in the common sample')
        common = dict(market=m, period=f'{f.date.min()}..{f.date.max()}', sessions=f.date.nunique(),
                      sample_hash=sample_hash(f[['security_id', 'date', 'market', 'y']]))
        for k in PRED_COLS:
            row = dict(common, prediction=k, **error_metrics(y, f[k]))
            for b in BASELINES:
                if b != k:
                    c = oos_comparison(y, f[k], f[b])
                    row.update({f'{s}_vs_{b}': v for s, v in c.items()})
            res['accuracy'].append(row)
            res['ratio'].append(dict(common, prediction=k, **ratio_metrics(y, f[k]), n_small_actual_lt100=int(
                (np.expm1(y) < SMALL_V).sum())))
            big = np.expm1(y) >= SMALL_V
            res['ratio'].append(dict(common, prediction=k, sensitivity='actual >= 100 shares',
                                     **ratio_metrics(y[big], f[k].to_numpy()[big])))
        # IC: level and abnormal (relative to the ex-ante MA22 log level)
        ab_real = y - f.a_ma22.to_numpy(float)
        ics = {}
        for k in PRED_COLS:
            lev = daily_rank_ic(dates, f[k], y)
            res['ic'].append(dict(common, prediction=k, ic_type='level', **ic_summary(lev)))
            ics[('level', k)] = lev.ic.where(lev.status == 'ok')
            res['ic_daily_tests'].append(dict(market=m, prediction=k, ic_type='level', test='mean IC = 0',
                                              **nw_mean_test(ics[('level', k)].to_numpy())))
            if k == 'ma22':
                res['ic'].append(dict(common, prediction=k, ic_type='abnormal', note='undefined: MA22 - MA22 = 0'))
                continue
            ab = daily_rank_ic(dates, f[k].to_numpy(float) - f.a_ma22.to_numpy(float), ab_real)
            res['ic'].append(dict(common, prediction=k, ic_type='abnormal', **ic_summary(ab)))
            ics[('abnormal', k)] = ab.ic.where(ab.status == 'ok')
            res['ic_daily_tests'].append(dict(market=m, prediction=k, ic_type='abnormal', test='mean IC = 0',
                                              **nw_mean_test(ics[('abnormal', k)].to_numpy())))
        for k in ['xgb_selected', 'cat_selected', 'xgb_D1Y']:
            for b in ['har', 'ols_D1', 'xgb_D1'] if k != 'xgb_selected' else ['har', 'ols_D1']:
                if k == b:
                    continue
                for t in ['level', 'abnormal']:
                    d = (ics[(t, k)] - ics[(t, b)]).to_numpy()
                    res['ic_daily_tests'].append(dict(market=m, prediction=k, baseline=b, ic_type=t,
                                                      test='mean IC difference = 0', **nw_mean_test(d)))
        # DM (squared loss, two-sided, session-mean loss differential, Newey-West)
        dm_pairs = [(PRIMARY, b, 'primary') for b in BASELINES] + [
            ('cat_selected', 'xgb_selected', 'secondary'), ('xgb_D1Y', 'xgb_D1', 'secondary'),
            ('xgb_D1', 'ols_D1', 'secondary'), ('har', 'ma22', 'secondary'), ('ols_D1', 'har', 'secondary')]
        for a, b, fam in dm_pairs:
            for loss in ['squared', 'absolute']:
                ea, eb = f[a].to_numpy(float) - y, f[b].to_numpy(float) - y
                if loss == 'absolute':
                    ea, eb = np.sqrt(np.abs(ea)), np.sqrt(np.abs(eb))    # dm_nw squares: |e| loss
                r = dm_nw(dates, ea, eb)
                res['dm'].append(dict(market=m, model=a, baseline=b, family=fam, loss=loss, sessions=r['T'],
                                      bandwidth=r['bandwidth'], mean_loss_diff=r['mean_diff'], se=r['se'],
                                      stat=r['stat'], p_two_sided=r['p_value'], ci95_loss_diff_low=r['ci95'][0],
                                      ci95_loss_diff_high=r['ci95'][1]))
        # bootstrap
        stats = session_stats(dates, y, {k: f[k] for k in PRED_COLS})
        pairs = [(PRIMARY, b) for b in BASELINES] + [('cat_selected', 'xgb_selected'), ('xgb_D1Y', 'xgb_D1')]
        for L in BLOCK_LENGTHS:
            for a, b in pairs:
                ic_in = {'ic_level': (ics[('level', a)], ics[('level', b)]),
                         'ic_abnormal': (ics.get(('abnormal', a)), ics.get(('abnormal', b)))}
                for r in bootstrap(stats, ic_in, [(a, b)], L, n_boot=n_boot):
                    res['bootstrap'].append(dict(market=m, **r))
            log(f'  bootstrap {m} L={L} done')
        # Mincer-Zarnowitz (log space)
        for k in PRED_COLS:
            res['mz'].append(dict(market=m, prediction=k, **mincer_zarnowitz(dates, y, f[k])))
        # groups (pre-open per-session quintiles, calendar month, fold)
        lab = group_labels(f)
        for g in ['mcap_quintile', 'activity_quintile', 'month', 'fold']:
            key = f.fold if g == 'fold' else lab[g]
            for gl, idx in f.groupby(key.to_numpy()).groups.items():
                s = f.loc[idx]
                yy = s.y.to_numpy(float)
                row = dict(market=m, group_type=g, group=gl, n=len(s), sessions=s.date.nunique())
                for k in [PRIMARY, 'cat_selected', 'ols_D1', 'har', 'ma22']:
                    row[f'rmse_{k}'] = float(np.sqrt(np.mean((s[k].to_numpy(float) - yy) ** 2)))
                    row[f'mean_error_{k}'] = float((s[k].to_numpy(float) - yy).mean())
                for b in BASELINES:
                    row[f'rmse_pct_{PRIMARY}_vs_{b}'] = (row[f'rmse_{PRIMARY}'] / row[f'rmse_{b}'] - 1) * 100
                rr = ratio_metrics(yy, s[PRIMARY])
                row['accurate_20_rate'] = rr['accurate_20_rate']
                row['part_over_6pct_rate'] = rr['part_over_6pct_rate']
                res['groups' if g != 'fold' else 'folds'].append(row)
    out = {k: pd.DataFrame(v) for k, v in res.items()}
    dm = out['dm']
    for loss in ['squared', 'absolute']:
        sel = (dm.family == 'primary') & (dm.loss == loss)
        dm.loc[sel, 'p_holm_primary_family'] = holm(dm.loc[sel, 'p_two_sided'].to_numpy())
    return out


def main_table(out):
    acc, rat, ic, boot = out['accuracy'], out['ratio'], out['ic'], out['bootstrap']
    rat = rat[rat.sensitivity.isna()]
    rows = []
    for m in acc.market.unique():
        for k in [PRIMARY, 'cat_selected', 'ols_D1', 'har', 'ma22']:
            a = acc[(acc.market == m) & (acc.prediction == k)].iloc[0]
            r = rat[(rat.market == m) & (rat.prediction == k)].iloc[0]
            ab = ic[(ic.market == m) & (ic.prediction == k) & (ic.ic_type == 'abnormal')].iloc[0]
            row = dict(market=m, period=a.period, prediction=k, n=int(a.n), sessions=int(a.sessions),
                       rmse_log=a.rmse_log, mae_log=a.mae_log, mean_error_log=a.mean_error_log,
                       mae_shares=a.mae_shares)
            for b in BASELINES:
                row[f'r2_oos_vs_{b}'] = a.get(f'r2_oos_vs_{b}', np.nan)
                row[f'rmse_pct_vs_{b}'] = a.get(f'rmse_pct_change_vs_{b}', np.nan)
            row.update(accurate_20=r.accurate_20_rate, rough_50=r.rough_50_rate, severe_over_50=r.severe_over_50_rate,
                       part_over_6pct=r.part_over_6pct_rate, ratio_n=int(r.n_valid), ratio_coverage=r.coverage,
                       abnormal_ic_mean=ab.get('mean', np.nan), abnormal_ic_share_pos=ab.get('share_positive', np.nan))
            rows.append(row)
    mt = pd.DataFrame(rows)
    b = boot[(boot.block_length == BLOCK_MAIN) & (boot.model == PRIMARY)]
    for m in mt.market.unique():
        for base in BASELINES:
            s = b[(b.market == m) & (b.baseline == base) & (b.statistic == 'rmse_pct_change')]
            if len(s):
                sel = (mt.market == m) & (mt.prediction == PRIMARY)
                mt.loc[sel, f'rmse_pct_vs_{base}_ci95'] = f'[{s.ci_low.iloc[0]:.2f}, {s.ci_high.iloc[0]:.2f}]'
    return mt


def cited_test(results_root):
    """Test-period rows copied from the published summaries; R2 vs HAR / linear derived from two RMSEs on one sample
    (same sample_hash), never from new reads."""
    rows = []
    for tag, rid in RUNS.items():
        d = Path(results_root) / f'full-{rid}' / 'test'
        tm = pd.read_csv(d / 'test_metrics.csv')
        inc = pd.read_csv(d / 'test_increments.csv')
        for m in tm.market.unique():
            t = tm[tm.market == m]
            if t.sample_hash.nunique() != 1:
                raise AssertionError('test metrics on different samples')
            c = t[t.c_final].iloc[0]
            for b in ['ma22', 'har', 'linear_D1_ols']:
                rb = t[t.prediction == b].iloc[0]
                dmr = inc[(inc.market == m) & (inc.model == c.prediction) & (inc.reference == b)]
                rows.append(dict(run=rid, family=tag, market=m, model=c.prediction, baseline=b, n=int(c.n),
                                 rmse_model=c.rmse, rmse_baseline=rb.rmse, mae_model=c.mae, mae_baseline=rb.mae,
                                 mean_error_model=c.mean_error,
                                 r2_oos_derived=1 - (c.rmse / rb.rmse) ** 2,
                                 rmse_pct_change=(c.rmse / rb.rmse - 1) * 100,
                                 mae_pct_change=(c.mae / rb.mae - 1) * 100,
                                 dm_stat=dmr.dm_stat.iloc[0] if len(dmr) else np.nan,
                                 dm_p=dmr.dm_p.iloc[0] if len(dmr) else np.nan,
                                 sessions=int(dmr.sessions.iloc[0]) if len(dmr) else np.nan,
                                 source=f'results/full-{rid}/test/test_metrics.csv, test_increments.csv'))
    return pd.DataFrame(rows)


def run(data_dir=None, results_root=None, out_dir=None, n_boot=N_BOOT, refit_baselines=False, log=print):
    data_dir = Path(data_dir or ROOT / 'Data')
    results_root = Path(results_root or ROOT / 'results')
    out_dir = Path(out_dir or results_root / f'full-{RUNS["xgb"]}' / 'supplement-evaluation')
    cache = data_dir / 'experiments' / 'supplement-evaluation' / 'fold_baselines.parquet'
    for rid in RUNS.values():                      # never touch frozen runs; verify they are intact
        from .full import verify_frozen
        verify_frozen(data_dir / 'experiments' / rid)
    if refit_baselines or not cache.exists():
        log('refitting HAR and linear D1 on the walk-forward windows (date < test_start only)')
        baselines = fit_fold_baselines(data_dir, cache, log)
    else:
        baselines = pd.read_parquet(cache)
    frames = assemble(data_dir, baselines)
    out = analyse(frames, n_boot=n_boot, log=log)
    out_dir.mkdir(parents=True, exist_ok=True)
    for k, v in out.items():
        write_csv(out_dir / f'{k}.csv', v)
    write_csv(out_dir / 'main_table.csv', main_table(out))
    write_csv(out_dir / 'test_period_cited.csv', cited_test(results_root))
    bl = read_json(cache.with_suffix('.json'))
    write_json(out_dir / 'provenance.json', dict(
        created=now(), git=git_state(), code_sha256={'auction_models/perf_eval.py': sha256_file(Path(__file__))},
        runs=RUNS, walkforward_source={r: f'Data/experiments/{r}/folds/' for r in
                                                                         RUNS.values()},
        baseline_refit=dict(file=str(cache.relative_to(data_dir.parent)), created=bl['created'],
                            max_date_read=bl['max_date_read'], test_start=bl['test_start'], folds=bl['folds'],
                            commit=bl['git'].get('commit'), dirty=bl['git'].get('dirty')),
        test_period_read=False, evaluate_test_called=False,
        conventions=dict(min_ic_n=MIN_IC_N, accurate=ACCURATE, rough=ROUGH, severe_over=SEVERE_OVER,
                         order_share=ORDER_SHARE, part_limit=PART_LIMIT, small_v_sensitivity=SMALL_V,
                         block_lengths=list(BLOCK_LENGTHS), block_main=BLOCK_MAIN, n_boot=n_boot, seed=SEED,
                         bootstrap='circular moving blocks of whole sessions; paired (same draws for all predictions)',
                         weights='each stock-day equal in pooled metrics; each valid session equal in IC means',
                         volume_space='V_hat = max(expm1(p), 0); V = expm1(y); ratio metrics on V > 0')))
    log(f'wrote {out_dir}')
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog='python -m auction_models.perf_eval')
    ap.add_argument('--data-dir', default=None)
    ap.add_argument('--out-dir', default=None)
    ap.add_argument('--n-boot', type=int, default=N_BOOT)
    ap.add_argument('--refit-baselines', action='store_true')
    a = ap.parse_args(argv)
    run(a.data_dir, out_dir=a.out_dir, n_boot=a.n_boot, refit_baselines=a.refit_baselines)


if __name__ == '__main__':
    main()
