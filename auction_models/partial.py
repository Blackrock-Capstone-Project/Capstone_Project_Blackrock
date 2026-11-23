"""Partial experiment (design M10): baselines + linear family, fitted on T, scored on V; never loads S.

run_partial  -> Data/experiments/partial/<run_id>/ (console shows progress and timing only, never metrics)
view         -> records the first time validation metrics are looked at (viewing.json, written once), prints them
publish      -> copies summary files (no row-level products) to results/partial-<run_id>/
"""
import importlib.metadata
import platform
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from . import cluster as clu
from .data import feature_dir, load_daily, load_profiles, manifest, sample_hash
from .evaluate import dm_nw, grouped, metrics
from .experiment import ROOT, config_hash, expand, git_state, load_config, public, require_clean, run_id
from .io import read_json, write_csv, write_json
from .models import LINEAR, baseline_prediction, grid, hp_id
from .pipeline import MarketContext, fit_daily, fit_har
from .selection import select

LABEL = '基准与线性模型初步验证结果'
PACKAGES = ['numpy', 'pandas', 'scikit-learn', 'scipy', 'pyarrow']
READ_METHOD = ('daily/<market>/<year>.parquet: files starting on/after test_start are not opened; other files are '
               'read with pyarrow filters [date < test_start], so test rows are dropped before any pandas frame exists '
               '(a straddling file is still physically read). profiles.parquet: pyarrow filter month < month(test_start). '
               'After reading, max(date) < test_start is asserted.')
PUBLISH = ['README.md', 'PARTIAL.md', 'LIMITATIONS.md', 'report.md', 'run.json', 'config_resolved.json', 'viewing.json',
           'samples.csv', 'features.json', 'metrics.csv', 'scores_all.csv', 'selection.json', 'k_selection.csv',
           'increments.csv', 'groups.csv', 'coefficients.csv', 'cluster_coverage.csv', 'cluster_coverage_summary.csv',
           'cluster_sizes.csv', 'timing.json']
PUBLISH_DIRS = {'cluster_diagnostics': ('.json', '.csv'), 'preprocess': ('.json',), 'cluster': ('artifact.json',)}


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def daily_columns(cfg):
    cols = list(cfg['feature_sets']['core']) + list(cfg['sample']['core_required'])
    for v in cfg['baselines'].values():
        cols += v if isinstance(v, list) else [v]
    return list(dict.fromkeys(cols))


def versions():
    out = {'python': sys.version.split()[0], 'platform': platform.platform()}
    for p in PACKAGES:
        try:
            out[p] = importlib.metadata.version(p)
        except importlib.metadata.PackageNotFoundError:
            out[p] = None
    return out


def spec_id(exp, k, model, hp):
    return '_'.join(x for x in [exp, f'K{k}' if k else '', model, hp] if x)


def run_partial(config_path, data_dir=None, out_root=None, allow_dirty=False, git=None, log=print):
    t_run = time.perf_counter()
    started = now()
    data_dir = Path(data_dir or ROOT / 'Data')
    fdir = feature_dir(data_dir)
    man = manifest(fdir)
    cfg = load_config(config_path, fdir / 'feature_dictionary.csv')
    if cfg['run_kind'] != 'partial':
        raise ValueError('run_partial needs a partial configuration (extends + run_kind = "partial")')
    if cfg['feature_version'] != man['feature_version']:
        raise ValueError(f"config expects {cfg['feature_version']}, features are {man['feature_version']}")
    models = cfg['scope']['models']
    bad = [m for m in models if m not in LINEAR]
    if bad:
        raise NotImplementedError(f'model families not implemented in this batch: {bad}')
    state = git if git is not None else git_state()
    if not allow_dirty:
        require_clean(state)
    rid = run_id(cfg, man['fingerprint'], state['commit'])
    out_root = Path(out_root or data_dir / 'experiments')
    run_dir = out_root / 'partial' / rid
    if run_dir.exists():
        raise FileExistsError(f'{run_dir} exists; a run_id is written once')
    tmp = out_root / 'partial' / f'.tmp-{rid}'
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    log(f'partial run {rid} -> {run_dir}')

    split, ccfg, seed = cfg['split'], cfg['clustering'], cfg['seed']
    end = split['test_start']
    ks = [int(k) for k in ccfg['k_candidates']]
    experiments = [e['id'] for e in cfg['experiment']]
    provenance = dict(feature_version=man['feature_version'], feature_fingerprint=man['fingerprint'],
                      profile_spec=man['config'].get('profile'), run_id=rid, run_kind='partial')
    t0 = time.perf_counter()
    profiles, plog = load_profiles(fdir, end, ccfg['profiles'])
    timing = dict(load_profiles_s=time.perf_counter() - t0, markets={})
    read_log = dict(method=READ_METHOD, profiles=plog)
    rec = {n: [] for n in ['scores', 'samples', 'coverage', 'groups', 'coefs', 'increments', 'sizes', 'k_sel']}
    features, selections = {}, {}

    for market in cfg['markets']:
        tm = dict(fits=[])
        t0 = time.perf_counter()
        daily, read_log[market] = load_daily(fdir, market, end, daily_columns(cfg))
        ctx = MarketContext(cfg, daily, profiles, market, split['train_start'], split['valid_start'], provenance)
        del daily
        rows = ctx.rows
        if not set(rows.period) <= {'train', 'valid'} or rows.date.max() >= end:
            raise AssertionError('test-period rows reached the evaluation sample')
        tm['load_and_prepare_s'] = time.perf_counter() - t0
        log(f'  {market}: {len(rows)} sample rows loaded ({tm["load_and_prepare_s"]:.1f}s)')
        fit = ctx.fit_rows
        score = (rows.period == 'valid').to_numpy()
        for per in ['train', 'valid']:
            r = rows[rows.period == per]
            rec['samples'].append(dict(run_kind='partial', market=market, period=per, stage='daily', n_rows=len(r),
                                       n_securities=r.security_id.nunique(), date_min=r.date.min(),
                                       date_max=r.date.max(), sample_hash=sample_hash(r)))
        valid = rows.loc[score].reset_index(drop=True)
        y = valid.y.to_numpy(float)
        ybar = float(rows.loc[fit].y.mean())
        vhash = sample_hash(valid)
        preds, coefs = {}, {}

        def add(exp, k, model, hp, pred, **extra):
            preds[(exp, k, model, hp)] = pred
            rec['scores'].append(dict(run_kind='partial', market=market, experiment=exp, K=k, model=model, hp_id=hp,
                                      **metrics(y, pred, ybar), sample_hash=vhash, **extra))

        for b in ['naive_last', 'ma22']:
            add('baseline', None, b, 'default', baseline_prediction(b, valid, cfg))
        t0 = time.perf_counter()
        har = fit_har(ctx, score)
        add('baseline', None, 'har', 'default', har['pred'], converged=har['info']['converged'],
            seconds=time.perf_counter() - t0)
        coefs[('baseline', None, 'har', 'default')] = har['coef']
        write_json(tmp / 'preprocess' / market / 'baseline_har.json', dict(columns=har['columns'], design=har['design']))

        for exp in experiments:
            cols = expand(cfg, exp)
            for k in (ks if 'cluster_id' in cols else [None]):
                design_written = False
                for model in models:
                    t0 = time.perf_counter()
                    res = fit_daily(ctx, exp, k, model, grid(cfg, model), score)
                    f = features.setdefault(exp, dict(columns=res['columns'], column_hash=res['column_hash'],
                                                      models={}))
                    if f['column_hash'] != res['column_hash']:
                        raise AssertionError(f'{exp}: column list differs across models')
                    f['models'][model] = res['column_hash']
                    if not design_written:
                        write_json(tmp / 'preprocess' / market / f'{exp}{f"_K{k}" if k else ""}.json',
                                   dict(experiment=exp, K=k, fit_window=list(ctx.window), columns=res['columns'],
                                        column_hash=res['column_hash'], design=res['design']))
                        design_written = True
                    for fr in res['fits']:
                        h = hp_id(fr['hp'])
                        add(exp, k, model, h, fr['pred'], converged=fr['info']['converged'], seconds=fr['seconds'],
                            lasso_nonzero=fr['info'].get('nonzero'))
                        coefs[(exp, k, model, h)] = fr['coef']
                    tm['fits'].append(dict(experiment=exp, K=k, model=model, seconds=time.perf_counter() - t0))
                    log(f'    {market} {exp}{f" K={k}" if k else ""} {model}: {len(res["fits"])} fit(s), '
                        f'{time.perf_counter() - t0:.1f}s')

        scores = pd.DataFrame([r for r in rec['scores'] if r['market'] == market and r['experiment'] != 'baseline'])
        scores['K'] = scores.K.astype('float')
        sel = select(scores[['experiment', 'model', 'K', 'hp_id', 'rmse']], cfg)
        sel.update(market=market, scope='linear family only (OLS/Ridge/Lasso); provisional; not the overall '
                                         'configuration C_final', run_kind='partial', sample_hash_valid=vhash)
        selections[market] = sel
        for kk, r in sel['K']['R'].items():
            rec['k_sel'].append(dict(run_kind='partial', market=market, K=kk, R_K=r, limit=sel['K']['limit'],
                                     within_tolerance=r <= sel['K']['limit'], K_star=sel['K']['K_star']))
        best = {(b['experiment'], None if pd.isna(b['K']) else int(b['K']), b['model']): b['hp_id']
                for b in sel['best_hyperparameters']}
        k_star = sel['K']['K_star']

        # coefficients of the best grid point per (experiment, K, model) and HAR
        for (exp, k, model), h in list(best.items()) + [(('baseline', None, 'har'), 'default')]:
            for term, v in coefs[(exp, k, model, h)].items():
                rec['coefs'].append(dict(run_kind='partial', market=market, experiment=exp, K=k, model=model,
                                         hp_id=h, term=term, coef_standardized=v))

        # clustering artifacts, assignments (row-level, not published) and diagnostics
        t0 = time.perf_counter()
        months_window = profiles[(profiles.month >= split['train_start'][:7]) & (profiles.month < end[:7])]
        cid_star = None
        win = f'{ctx.window[0]}_{ctx.window[1]}'
        write_json(tmp / 'cluster_diagnostics' / f'{market}_profile_structure.json',
                   clu.profile_structure(ctx.transform, ctx.fit_sample))
        for k in ks:
            cm = ctx.cluster_model(k)
            months = cm.assign_months(months_window)
            cdir = tmp / 'cluster' / market / win / f'K{k}'
            write_json(cdir / 'artifact.json', cm.artifact)
            tm.setdefault('kmeans_fit_s', {})[f'K{k}'] = cm.seconds
            months.to_parquet(cdir / 'assignments.parquet', index=False)
            cid = np.asarray(clu.assign_rows(cm, ctx.lookup)).astype(str)
            if k == k_star:
                cid_star = cid[score]
            rows_train = rows.loc[fit, ['date', 'logmcap_lag1']].assign(cluster_id=cid[fit])
            diag, cross = clu.diagnostics(cm, ctx.fit_sample, months, rows_train, [seed + i for i in range(5)])
            write_json(tmp / 'cluster_diagnostics' / f'{market}_K{k}.json', diag | dict(market=market, K=k))
            write_csv(tmp / 'cluster_diagnostics' / f'{market}_K{k}_mcap_quintile_crosstab.csv', cross.reset_index())
            for c in range(k):
                rec['sizes'].append(dict(run_kind='partial', market=market, K=k, cluster_id=str(c),
                                         fit_security_months=int(cm.sizes[c]), train_rows=int((cid[fit] == str(c)).sum()),
                                         valid_rows=int((cid[score] == str(c)).sum()),
                                         linear_reference=str(c) == cm.reference,
                                         **{f'center_{n}': cm.artifact['centers_winsorized'][c][i]
                                            for i, n in enumerate(ctx.cols)}))
            rec['sizes'].append(dict(run_kind='partial', market=market, K=k, cluster_id=clu.UNASSIGNED,
                                     fit_security_months=0, train_rows=int((cid[fit] == clu.UNASSIGNED).sum()),
                                     valid_rows=int((cid[score] == clu.UNASSIGNED).sum()), linear_reference=False))
        tm['clustering_and_diagnostics_s'] = time.perf_counter() - t0
        cov = rows.groupby(['period', rows.date.str[:7].rename('month'), 'profile_lookup']).size().rename('rows')
        cov = cov.reset_index()
        cov['share_of_month'] = cov.rows / cov.groupby(['period', 'month']).rows.transform('sum')
        rec['coverage'] += [dict(run_kind='partial', market=market, **r) for r in cov.to_dict('records')]

        # grouped errors on V
        groups = dict(mcap_quintile=clu.mcap_quintile(valid).astype(str).to_numpy(),
                      calendar=np.where(valid.month_end.to_numpy(bool), 'month_end', 'ordinary'),
                      **{f'cluster_K{k_star}': cid_star})
        specs = [('baseline', None, b, 'default') for b in ['naive_last', 'ma22', 'har']]
        specs += [(e, k, m, h) for (e, k, m), h in best.items()]
        for s in specs:
            for gname, g in groups.items():
                for r in grouped(y, preds[s], g).to_dict('records'):
                    rec['groups'].append(dict(run_kind='partial', market=market, experiment=s[0], K=s[1], model=s[2],
                                              hp_id=s[3], group_type=gname, **r))

        # increments vs MA22 and vs parent (D1, same model family), with DM-NW (interpretation only)
        def m_of(s):
            return metrics(y, preds[s], ybar)
        ma22 = ('baseline', None, 'ma22', 'default')
        mm = m_of(ma22)
        dates = valid.date.to_numpy()
        e_ma = preds[ma22] - y
        for s in specs:
            if s == ma22:
                continue
            exp, k, model, h = s
            ms = m_of(s)
            row = dict(run_kind='partial', market=market, experiment=exp, K=k, model=model, hp_id=h, rmse=ms['rmse'],
                       d_rmse_vs_ma22=ms['rmse'] - mm['rmse'], d_mae_vs_ma22=ms['mae'] - mm['mae'],
                       d_r2_oos_vs_ma22=ms['r2_oos'] - mm['r2_oos'])
            dm = dm_nw(dates, preds[s] - y, e_ma)
            row.update(dm_vs_ma22_stat=dm['stat'], dm_vs_ma22_p=dm['p_value'], nw_bandwidth=dm['bandwidth'],
                       n_sessions=dm['T'])
            if exp in ('D2', 'D3'):
                parent = ('D1', None, model, best[('D1', None, model)])
                mp = m_of(parent)
                dp = dm_nw(dates, preds[s] - y, preds[parent] - y)
                row.update(parent='D1', parent_hp_id=parent[3], d_rmse_vs_parent=ms['rmse'] - mp['rmse'],
                           d_mae_vs_parent=ms['mae'] - mp['mae'], d_r2_oos_vs_parent=ms['r2_oos'] - mp['r2_oos'],
                           dm_vs_parent_stat=dp['stat'], dm_vs_parent_p=dp['p_value'],
                           dm_vs_parent_ci95_low=dp['ci95'][0], dm_vs_parent_ci95_high=dp['ci95'][1],
                           same_sample_hash=True)
            rec['increments'].append(row)

        pred_frame = valid[['security_id', 'date', 'y']].copy()
        for s, p in preds.items():
            pred_frame[spec_id(s[0], s[1], s[2], s[3])] = p
        (tmp / 'predictions').mkdir(exist_ok=True)
        pred_frame.to_parquet(tmp / 'predictions' / f'{market}.parquet', index=False)
        timing['markets'][market] = dict(load_and_prepare_s=tm['load_and_prepare_s'],
                                         clustering_and_diagnostics_s=tm['clustering_and_diagnostics_s'],
                                         kmeans_fit_s=tm['kmeans_fit_s'],
                                         model_fits_s=sum(f['seconds'] for f in tm['fits']), fits=tm['fits'])
        del ctx, rows, valid, preds

    timing['total_s'] = time.perf_counter() - t_run
    write_outputs(tmp, cfg, rid, man, state, started, read_log, rec, features, selections, timing)
    tmp.rename(run_dir)
    log(f'done in {timing["total_s"]:.1f}s; metrics not shown. Run `python -m auction_models view {run_dir}` to '
        'record the first viewing and print them.')
    return run_dir


def write_outputs(tmp, cfg, rid, man, state, started, read_log, rec, features, selections, timing):
    write_json(tmp / 'config_resolved.json', dict(config=public(cfg), config_hash=config_hash(cfg),
                                                  sources=cfg['_sources']))
    write_json(tmp / 'run.json', dict(
        run_id=rid, run_kind='partial', label=LABEL, title=cfg.get('title'), scope=cfg['scope'],
        started=started, finished=now(), git=state, feature_version=man['feature_version'],
        feature_fingerprint=man['fingerprint'], seed=cfg['seed'], versions=versions(), read_log=read_log,
        not_run=['tree models (lgbm, xgb, catboost)', 'rolling-origin anchors', 'walk-forward yD_hat',
                 'intraday g_b', 'T∪V refit', 'test-set evaluation']))
    (tmp / 'PARTIAL.md').write_text(
        f'# PARTIAL RUN — {LABEL}\n\nrun_kind = partial, run_id = {rid}\n\n'
        '本目录是部分实验：只含基准（naive_last、MA22、HAR）与线性模型（OLS、Ridge、Lasso），在训练集 T 拟合、'
        '验证集 V 比较。不含树模型、历史锚点、walk-forward、盘中模型与测试集；K* 与 E* 为线性模型族内的暂定结果，'
        '不是全部模型的最终选择。不得与完整实验的 run_id 混用。\n')
    for name, key in [('samples.csv', 'samples'), ('scores_all.csv', 'scores'), ('groups.csv', 'groups'),
                      ('coefficients.csv', 'coefs'), ('increments.csv', 'increments'),
                      ('cluster_coverage.csv', 'coverage'), ('cluster_sizes.csv', 'sizes'),
                      ('k_selection.csv', 'k_sel')]:
        write_csv(tmp / name, pd.DataFrame(rec[key]))
    scores = pd.DataFrame(rec['scores'])
    write_csv(tmp / 'metrics.csv', best_metrics(scores, selections))
    cov = pd.DataFrame(rec['coverage'])
    summ = cov.groupby(['market', 'period', 'profile_lookup']).rows.sum().rename('rows').reset_index()
    summ['share'] = summ.rows / summ.groupby(['market', 'period']).rows.transform('sum')
    write_csv(tmp / 'cluster_coverage_summary.csv', summ.assign(run_kind='partial'))
    write_json(tmp / 'features.json', dict(run_kind='partial', experiments=features, baselines=cfg['baselines']))
    write_json(tmp / 'selection.json', dict(run_kind='partial', label=LABEL, markets=selections))
    write_json(tmp / 'timing.json', timing | dict(machine=platform.machine(), processor=platform.processor()))
    (tmp / 'report.md').write_text(report_md(tmp))
    (tmp / 'LIMITATIONS.md').write_text(limitations_md(tmp))


def best_metrics(scores, selections):
    """Baselines plus the best grid point per (market, experiment, K, model), with differences vs MA22 and D1."""
    keep = []
    for market, sel in selections.items():
        best = {(b['experiment'], None if pd.isna(b['K']) else int(b['K']), b['model']): b['hp_id']
                for b in sel['best_hyperparameters']}
        s = scores[scores.market == market]
        for _, r in s.iterrows():
            k = None if pd.isna(r.K) else int(r.K)
            if r.experiment == 'baseline' or best.get((r.experiment, k, r.model)) == r.hp_id:
                keep.append(r)
    m = pd.DataFrame(keep).reset_index(drop=True)
    ma = m[(m.experiment == 'baseline') & (m.model == 'ma22')].set_index('market')
    for c in ['rmse', 'mae', 'r2_oos']:
        m[f'd_{c}_vs_ma22'] = m[c] - m.market.map(ma[c])
    d1 = m[m.experiment == 'D1'].set_index(['market', 'model'])
    for c in ['rmse', 'mae', 'r2_oos']:
        par = [d1[c].get((mk, md), np.nan) if e in ('D2', 'D3') else np.nan
               for mk, md, e in zip(m.market, m.model, m.experiment)]
        m[f'd_{c}_vs_D1'] = m[c] - np.array(par, float)
    m['selected_linear_provisional'] = False
    for market, sel in selections.items():
        w = sel['model']
        e = sel['experiment']['E_star']
        hit = (m.market == market) & (m.experiment == e) & (m.model == w['model']) & (m.hp_id == w['hp_id'])
        if e == 'D2':
            hit &= m.K == w['K']
        m.loc[hit, 'selected_linear_provisional'] = True
    order = {'baseline': 0, 'D1': 1, 'D3': 2, 'D2': 3}
    m['_o'] = m.experiment.map(order)
    m = m.sort_values(['market', '_o', 'K', 'model'], kind='mergesort').drop(columns='_o')
    return m.drop(columns=[c for c in ['seconds'] if c in m])


def _fmt(v, d=4):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return ''
    return f'{v:.{d}f}' if isinstance(v, (float, np.floating)) else str(v)


def report_md(d):
    d = Path(d)
    run = read_json(d / 'run.json')
    met = pd.read_csv(d / 'metrics.csv')
    sel = read_json(d / 'selection.json')['markets']
    inc = pd.read_csv(d / 'increments.csv')
    cov = pd.read_csv(d / 'cluster_coverage_summary.csv')
    smp = pd.read_csv(d / 'samples.csv')
    L = [f'# {LABEL}（部分实验）', '',
         f'- run_id `{run["run_id"]}`，run_kind = partial；git `{run["git"]["commit"]}`；特征 {run["feature_version"]} '
         f'`{run["feature_fingerprint"][:16]}`',
         '- 范围：NYSE、Nasdaq 分别建模；基准 naive_last、MA22、HAR；D1/D3 × OLS/Ridge/Lasso；D2 × K∈{3,5,8,10} × '
         'OLS/Ridge/Lasso。训练集 T=[2022-04-01, 2025-01-01) 拟合，验证集 V=[2025-01-01, 2025-07-01) 比较。',
         '- 未运行：树模型、历史锚点、walk-forward、盘中模型、T∪V 重训、测试集。本报告不含测试集成绩，'
         '不宣称全部模型中的最终胜者。', '- 指标为 log 空间（y = log1p(V^A)）；R²_OOS 以训练窗口均值为基准。', '']
    L += ['## 样本', '', '| 市场 | 期间 | 行数 | 证券数 | 样本哈希（前 16 位） |', '|---|---|---:|---:|---|']
    for r in smp.itertuples():
        L.append(f'| {r.market} | {r.period} | {r.n_rows} | {r.n_securities} | `{r.sample_hash[:16]}` |')
    for market, s in sel.items():
        m = met[met.market == market]
        L += ['', f'## {market}', '', '### 验证集指标（每个实验 × K × 模型取验证 RMSE 最优超参数）', '',
              '| 实验 | K | 模型 | 超参数 | RMSE | MAE | R²_OOS | ΔRMSE vs MA22 | ΔRMSE vs D1 |',
              '|---|---|---|---|---:|---:|---:|---:|---:|']
        for r in m.itertuples():
            L.append(f'| {r.experiment} | {"" if pd.isna(r.K) else int(r.K)} | {r.model} | {r.hp_id} | '
                     f'{_fmt(r.rmse)} | {_fmt(r.mae)} | {_fmt(r.r2_oos)} | {_fmt(r.d_rmse_vs_ma22)} | '
                     f'{_fmt(r.d_rmse_vs_D1)} |')
        L += ['', '### 线性模型族内暂定选择（预注册规则，τ = 0.5%）', '',
              f'- R(K)：' + '，'.join(f'K={k}: {_fmt(v)}' for k, v in s['K']['R'].items()) +
              f'；上限 {_fmt(s["K"]["limit"])} → **K* = {s["K"]["K_star"]}**',
              f'- R(E)：' + '，'.join(f'{e}: {_fmt(v)}' for e, v in s['experiment']['R'].items()) +
              f'；上限 {_fmt(s["experiment"]["limit"])}；候选 {s["experiment"]["candidates"]} → '
              f'**E* = {s["experiment"]["E_star"]}**（{s["experiment"]["retention"]}）',
              f'- E* 内最优线性模型：{s["model"]["model"]} {s["model"]["hp_id"]}（RMSE {_fmt(s["model"]["rmse"])}）',
              '- 以上为线性模型族内的暂定结果；树模型运行后按同一规则在全部模型上重新执行。', '',
              '### 增量与 DM-NW（只作解释）', '',
              '| 实验 | K | 模型 | ΔRMSE vs D1 | DM 统计量 | p | ΔRMSE vs MA22 |', '|---|---|---|---:|---:|---:|---:|']
        for r in inc[(inc.market == market) & inc.experiment.isin(['D2', 'D3'])].itertuples():
            L.append(f'| {r.experiment} | {"" if pd.isna(r.K) else int(r.K)} | {r.model} | {_fmt(r.d_rmse_vs_parent, 5)} | '
                     f'{_fmt(r.dm_vs_parent_stat, 2)} | {_fmt(r.dm_vs_parent_p, 3)} | {_fmt(r.d_rmse_vs_ma22, 5)} |')
        c = cov[cov.market == market]
        L += ['', '### 画像可用性（行级，评估样本）', '', '| 期间 | 状态 | 行数 | 占比 |', '|---|---|---:|---:|']
        for r in c.itertuples():
            L.append(f'| {r.period} | {r.profile_lookup} | {r.rows} | {_fmt(r.share, 4)} |')
    L += ['', '## 严格性边界', '',
          '- 由构造保证：预处理、聚类与模型参数只用 T 拟合；V 只用于打分与线性模型族内选择；测试集的行在读取时即被过滤，'
          '未被拟合、打分或展示。读取方式：' + READ_METHOD,
          '- 未由构造保证：候选空间与定义（特征列表、窗口 22/126、画像阈值、K∈{3,5,8,10}、τ=0.5%、网格、选择规则）'
          '是在看过全期数据摘要后设计的，已在运行前提交；A1 拆股公告可得性假设；`research_included_pit` 以当日标签存在为条件、'
          '暂缓证券与 `tpci` 为全窗口判定；数据为下载快照。',
          '- 训练集内的聚类指派属样本内拟合（早期行的簇参数受后期训练数据影响），不作为样本外证据。',
          '- DM-NW 与置信区间只作解释；V 约 6 个月，检验功效有限，"不显著"不等于"等效"。',
          '- 首次查看验证指标的时间见 `viewing.json`；此后候选空间如有修改须另开 change 并披露。', '']
    return '\n'.join(L) + '\n'


def limitations_md(d):
    d = Path(d)
    sc = pd.read_csv(d / 'scores_all.csv')
    nonconv = sc[(sc.model == 'lasso') & (sc.converged == False)]  # noqa: E712
    L = ['# 已知限制（部分实验）', '',
         '1. 只含基准与线性模型族。K* 与 E* 是线性模型族内按预注册规则得到的暂定结果，不是官方 C_final，'
         '不代表全部模型中的胜者；树模型运行后按同一规则在全部模型上重新执行，结论可能改变。',
         '2. 只做单次 T→V 比较：未运行历史锚点、walk-forward、盘中 g_b、T∪V 重训与测试集评估。',
         '3. 线性模型只能利用画像与簇的截距/加性平移，不能利用交互（如 `pf_dev_std` 调节偏离可信度）；'
         'D2/D3 在线性模型族下无增益时，只能说明在该市场、线性模型族与样本下画像未提供额外预测价值。',
         '4. V 约 6 个月，DM-NW 检验功效有限；p 值不参与选择，"不显著"不写成"等效"。',
         '5. 训练集行的簇指派与 D3 画像预处理参数在 T 上拟合，训练期内属样本内；验证期为冻结参数下的样本外。',
         '6. 诊断缺项：画像重测可靠性、`pf_dev_ac1`/`pf_dollar_auc` 的诊断相关、树模型重要性（gain/SHAP）本批未计算；'
         '线性重要性以标准化系数给出（coefficients.csv）。',
         '7. 测试集隔离方式：' + READ_METHOD + ' 不为避免物理读取而重构存储。',
         '8. 与后续完整实验的对照：在相同特征输入、相同解析后父配置、相同代码与依赖版本下，完整实验应复现本批相同单元格；'
         '代码或依赖版本不同时不承诺逐位一致，只报告差异及原因。',
         '9. 严格性边界见 report.md：候选空间在看过全期数据摘要后设计；A1 假设；`research_included_pit` 当日标签条件；数据快照。',
         f'10. Lasso 未收敛的网格点：{len(nonconv)} 个' + (
             '（' + '；'.join(f'{r.market} {r.experiment}{"" if pd.isna(r.K) else f" K={int(r.K)}"} {r.hp_id}'
                             for r in nonconv.itertuples()) + '）' if len(nonconv) else '。'),
         '11. 首次查看验证指标的实际时间记录在 viewing.json。', '']
    return '\n'.join(L) + '\n'


def view(run_dir, log=print):
    run_dir = Path(run_dir)
    vpath = run_dir / 'viewing.json'
    if vpath.exists():
        v = read_json(vpath)
    else:
        v = dict(run_id=run_dir.name, run_kind='partial', first_viewed_at=now(),
                 note='first time the validation metrics of this run were displayed (auction_models view)')
        write_json(vpath, v)
    log(f'first viewed at {v["first_viewed_at"]}')
    log((run_dir / 'report.md').read_text())
    return v


def publish(run_dir, results_root=None, log=print):
    run_dir = Path(run_dir)
    if not (run_dir / 'viewing.json').exists():
        raise ValueError('run `view` first so the first viewing time is recorded before publishing')
    run = read_json(run_dir / 'run.json')
    if run.get('run_kind') != 'partial':
        raise ValueError('not a partial run')
    dest = Path(results_root or ROOT / 'results') / f'partial-{run["run_id"]}'
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    files = []
    for name in PUBLISH:
        if name == 'README.md':
            continue
        shutil.copy2(run_dir / name, dest / name)
        files.append(name)
    for sub, suffixes in PUBLISH_DIRS.items():
        for p in sorted((run_dir / sub).rglob('*')):
            if p.is_file() and p.name.endswith(suffixes):
                rel = p.relative_to(run_dir)
                (dest / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dest / rel)
                files.append(str(rel))
    if any(f.endswith(('.parquet', '.feather')) for f in files):
        raise AssertionError('row-level products must not be published')
    (dest / 'README.md').write_text(readme_md(run, read_json(run_dir / 'viewing.json'), files))
    log(f'published {len(files) + 1} files to {dest}')
    return dest


DESCRIPTIONS = {
    'PARTIAL.md': '部分实验标记与范围说明',
    'LIMITATIONS.md': '已知限制',
    'report.md': '汇总报告（样本、验证指标、线性模型族内暂定选择、增量、画像可用性、严格性边界）',
    'run.json': 'run_id、git 提交、特征指纹、包版本、种子、读取过滤记录、未运行项',
    'config_resolved.json': '解析后配置（父配置 + scope）与源文件哈希',
    'viewing.json': '首次查看验证指标的实际时间',
    'samples.csv': '各市场 × 期间样本行数、证券数与样本哈希',
    'features.json': '各实验展开列清单与列清单哈希（各模型相同）',
    'metrics.csv': '基准与每个实验 × K × 模型的最优超参数验证指标（RMSE/MAE/R²_OOS 及相对 MA22、D1 的差）',
    'scores_all.csv': '全部网格点的验证指标（含收敛与耗时）',
    'selection.json': '线性模型族内按预注册规则的完整选择记录（超参数、R(K)、K*、R(E)、E*、模型）',
    'k_selection.csv': 'K 选择表',
    'increments.csv': '增量表：相对 MA22 与 D1 的差、DM-NW 统计量、p 值、置信区间',
    'groups.csv': '按市值五分位、月末/普通日、K* 簇的分组误差',
    'coefficients.csv': '最优超参数线性模型与 HAR 的标准化系数',
    'cluster_coverage.csv': '按月 × 画像状态的行数与占比（评估样本）',
    'cluster_coverage_summary.csv': '按期间 × 画像状态的覆盖汇总',
    'cluster_sizes.csv': '各 K 的簇规模（拟合证券-月、训练/验证行）与中心',
    'timing.json': '耗时（加载、聚类与诊断、每次拟合）',
}


def readme_md(run, viewing, files):
    L = [f'# {LABEL}（部分实验，run_kind = partial）', '',
         f'- run_id：`{run["run_id"]}`（目录名 `partial-{run["run_id"]}`；与后续完整实验 run_id 不同）',
         f'- 代码提交：`{run["git"]["commit"]}`；特征：{run["feature_version"]} `{run["feature_fingerprint"]}`',
         f'- 运行：{run["started"]} → {run["finished"]}；首次查看验证指标：{viewing["first_viewed_at"]}',
         '- 范围：NYSE、Nasdaq；naive_last、MA22、HAR；D1/D3 × OLS/Ridge/Lasso；D2 × K∈{3,5,8,10} × OLS/Ridge/Lasso；'
         'T 拟合、V 比较。',
         '- 未包含：测试集成绩、树模型、历史锚点、walk-forward、盘中模型。K*、E* 为线性模型族内暂定结果，'
         '不是全部模型中的最终胜者。',
         '- 行级产物（逐股票日预测、画像、指派表）只保存在本地 `Data/experiments/partial/<run_id>/`，不在本目录。', '',
         '## 文件', '']
    for f in ['README.md'] + files:
        desc = DESCRIPTIONS.get(f)
        if desc is None:
            desc = ('窗口级预处理参数（标准化、填补、编码）' if f.startswith('preprocess') else
                    '聚类 artifact（窗口、winsorize 与标准化参数、中心、规模、inertia、拟合数据哈希）' if f.startswith('cluster/')
                    else '聚类诊断（种子 ARI、轮廓、转移率、η²、市值交叉表、画像相关与特征值）'
                    if f.startswith('cluster_diagnostics') else '本文件')
        L.append(f'- `{f}`：{desc}')
    return '\n'.join(L) + '\n'
