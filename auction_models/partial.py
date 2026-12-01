"""Partial experiment (design M10): baselines + linear and/or tree families, fitted on T, scored on V; never loads S.

run_partial  -> Data/experiments/partial/<run_id>/ (console shows progress and timing only, never metrics;
                design M7c: plan.json, progress.jsonl, unit-level results under .tmp-<run_id>/units for resuming)
view         -> records the first time validation metrics are looked at (viewing.json, written once), prints them
revise       -> derives a revised summary from saved outputs without refitting (revisions/<name>/; originals untouched)
publish      -> copies summary files (latest revision if any; no row-level products) to results/partial-<run_id>/
"""
import hashlib
import importlib.metadata
import json
import os
import platform
import subprocess
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from . import cluster as clu
from .data import feature_dir, load_daily, load_profiles, manifest, sample_hash
from .evaluate import dm_nw, grouped, metrics, r2_vs, sse
from .experiment import ROOT, config_hash, expand, git_state, load_config, public, require_clean, run_id
from .io import read_json, write_csv, write_json
from .models import LINEAR, TREES, baseline_prediction, grid, hp_id, rounds
from .pipeline import MarketContext, fit_daily, fit_har, fit_tree_point, tree_inputs
from .progress import FAMILY, Interrupted, Progress, Unit, UnitStore, unit_cost
from .selection import select

LABEL = '基准与线性模型初步验证结果'
LABEL_TREES = '基准、线性与树模型 T→V 比较'
TREE_NAMES = {'lgbm': 'LightGBM', 'xgb': 'XGBoost', 'catboost': 'CatBoost'}
TREE_INFO = ['learning_rate', 'max_rounds', 'patience', 'n_rounds_run', 'best_n_trees', 'stop_reason', 'hit_cap']
PACKAGES = ['numpy', 'pandas', 'scikit-learn', 'scipy', 'pyarrow', 'lightgbm', 'xgboost', 'catboost', 'threadpoolctl']
READ_METHOD = ('daily/<market>/<year>.parquet: files starting on/after test_start are not opened; other files are '
               'read with pyarrow filters [date < test_start], so test rows are dropped before any pandas frame exists '
               '(a straddling file is still physically read). profiles.parquet: pyarrow filter month < month(test_start). '
               'After reading, max(date) < test_start is asserted.')
PUBLISH = ['README.md', 'PARTIAL.md', 'LIMITATIONS.md', 'report.md', 'run.json', 'config_resolved.json', 'viewing.json',
           'samples.csv', 'features.json', 'metrics.csv', 'scores_all.csv', 'selection.json', 'k_selection.csv',
           'increments.csv', 'groups.csv', 'coefficients.csv', 'cluster_coverage.csv', 'cluster_coverage_summary.csv',
           'cluster_sizes.csv', 'timing.json', 'early_stopping.csv', 'importance.csv', 'reproduction.csv', 'plan.json']
OPTIONAL = {'early_stopping.csv', 'importance.csv', 'reproduction.csv', 'plan.json'}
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


def environment(cfg):
    """Runtime environment for the reproducibility claim (same versions, environment and thread count)."""
    def sysctl(key):
        try:
            return subprocess.run(['sysctl', '-n', key], capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None
    out = dict(os=platform.platform(), machine=platform.machine(), cpu=sysctl('machdep.cpu.brand_string') or
               platform.processor(), logical_cpus=os.cpu_count())
    if 'trees' in cfg:
        out['tree_threads'] = cfg['trees']['threads']
        out['tree_params'] = {m: cfg['models'][m]['params'] for m in TREES if m in cfg['models']}
        out['kmeans_threads'] = 1
    return out


def scope_text(models):
    if set(models) <= set(LINEAR):
        return 'linear family only (OLS/Ridge/Lasso); provisional; not the overall configuration C_final'
    return (f'model families {", ".join(models)} on T→V (official-selection rows); provisional; not C_final '
            '(no rolling-origin anchors, no T∪V refit)')


def families(models):
    """Same-rule results per model family (design M7 item 7): linear, each tree library, trees together."""
    out = {}
    lin = [m for m in models if m in LINEAR]
    if lin:
        out['linear'] = lin
    tr = [m for m in models if m in TREES]
    for m in tr:
        out[m] = [m]
    if len(tr) > 1:
        out['trees'] = tr
    return out


def unit_id(market, exp, k, model, hp=None):
    return '/'.join(x for x in [market, exp, f'K{k}' if k else '', model, hp] if x)


def experiment_ks(cfg):
    ks = [int(k) for k in cfg['clustering']['k_candidates']]
    for e in cfg['experiment']:
        for k in (ks if 'cluster_id' in expand(cfg, e['id']) else [None]):
            yield e['id'], k


def plan_units(cfg, cal, n_fit=None):
    """Every unit of a partial run, in execution order, with (upper, median) seconds from the calibration."""
    units, frac = [], float(cfg['trees']['estimate_median_fraction']) if 'trees' in cfg else 0.5
    models = cfg['scope']['models']
    for market in cfg['markets']:
        mc = (cal or {}).get('markets', {}).get(market, {})
        n = (n_fit or {}).get(market, mc.get('n_fit', 0))
        units.append(Unit(f'{market}/setup', 'setup', market, mc.get('setup_s', 0), mc.get('setup_s', 0)))
        lin = unit_cost(cal, market, 'linear', n, n_hp=1)
        units.append(Unit(f'{market}/har', 'linear', market, *lin))
        for exp, k in experiment_ks(cfg):
            for model in models:
                if model in LINEAR:
                    c = unit_cost(cal, market, 'linear', n, n_hp=len(grid(cfg, model)))
                    units.append(Unit(unit_id(market, exp, k, model), 'linear', market, *c))
                    continue
                for hp in grid(cfg, model):
                    mr, _ = rounds(cfg, hp['learning_rate'])
                    c = unit_cost(cal, market, model, n, hp=hp, rounds=(mr, frac * mr))
                    units.append(Unit(unit_id(market, exp, k, model, hp_id(hp)), FAMILY[model], market, *c))
        units.append(Unit(f'{market}/clustering_diagnostics', 'setup', market, mc.get('cluster_diag_s', 0),
                          mc.get('cluster_diag_s', 0)))
    return units


def calibration_path(out_root, cfg, man):
    key = hashlib.sha256(f'{config_hash(cfg)}|{man["fingerprint"]}'.encode()).hexdigest()[:12]
    return Path(out_root) / 'calibration' / f'timing_calibration_{key}.json'


def spec_id(exp, k, model, hp):
    return '_'.join(x for x in [exp, f'K{k}' if k else '', model, hp] if x)


def scope_label(models):
    return LABEL if set(models) <= set(LINEAR) else LABEL_TREES


def family_of(model):
    return 'linear' if model in LINEAR else model


def run_partial(config_path, data_dir=None, out_root=None, allow_dirty=False, git=None, log=print,
                calibration=None, compare_with=None, _interrupt_after=None):
    """calibration: dict, path to a timing_calibration.json, None (look up the stored one for this config and
    feature version) or False (no runtime estimate). compare_with: a published partial result directory whose
    common cells are compared (reproduction check, reported only). _interrupt_after: test hook."""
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
    bad = [m for m in models if m not in LINEAR + TREES]
    if bad:
        raise NotImplementedError(f'unknown model families: {bad}')
    state = git if git is not None else git_state()
    if not allow_dirty:
        require_clean(state)
    rid = run_id(cfg, man['fingerprint'], state['commit'])
    out_root = Path(out_root or data_dir / 'experiments')
    run_dir = out_root / 'partial' / rid
    if run_dir.exists():
        raise FileExistsError(f'{run_dir} exists; a run_id is written once')
    tmp = out_root / 'partial' / f'.tmp-{rid}'
    resuming = (tmp / 'units').exists()
    tmp.mkdir(parents=True, exist_ok=True)
    for stale in ['progress.jsonl']:
        if (tmp / stale).exists():
            (tmp / stale).rename(tmp / f'{stale}.{int(time.time())}.prev')
    store = UnitStore(tmp / 'units', rid)
    log(f'partial run {rid} -> {run_dir}' + (' (resuming: finished units are reused)' if resuming else ''))
    if calibration is None:
        cal_path = calibration_path(out_root, cfg, man)
        calibration = read_json(cal_path) if cal_path.exists() else False
        if calibration is False:
            log(f'  no timing calibration at {cal_path}; run `python -m auction_models estimate` for a runtime '
                'estimate (progress still shows elapsed time and a running estimate)')
    elif isinstance(calibration, (str, Path)):
        calibration = read_json(calibration)
    units = plan_units(cfg, calibration or {})
    progress = Progress(units, tmp / 'progress.jsonl', log)
    write_json(tmp / 'plan.json', dict(run_id=rid, run_kind='partial', created=now(), n_units=len(units),
                                       est_median_s=sum(u.est_median for u in units),
                                       est_upper_s=sum(u.est_upper for u in units),
                                       calibration=(calibration or {}).get('id'), units=[u.to_dict() for u in units]))
    progress.start()
    computed = dict(n=0)

    def tick(uid, seconds):
        progress.done(uid, seconds)
        computed['n'] += 1
        if _interrupt_after is not None and computed['n'] >= _interrupt_after:
            raise Interrupted(f'test interruption after {computed["n"]} units')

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
    rec = {n: [] for n in ['scores', 'samples', 'coverage', 'groups', 'coefs', 'increments', 'sizes', 'k_sel',
                           'importance']}
    features, selections, sse_map = {}, {}, {}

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
        progress.done(f'{market}/setup', tm['load_and_prepare_s'])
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
        preds, coefs, importances = {}, {}, {}

        def add(exp, k, model, hp, pred, **extra):
            preds[(exp, k, model, hp)] = np.asarray(pred, float)
            sse_map[(market, spec_id(exp, k, model, hp))] = sse(pred, y)
            rec['scores'].append(dict(run_kind='partial', market=market, experiment=exp, K=k, model=model, hp_id=hp,
                                      **metrics(y, pred, ybar), sample_hash=vhash, **extra))

        for b in ['naive_last', 'ma22']:
            add('baseline', None, b, 'default', baseline_prediction(b, valid, cfg))
        uid = f'{market}/har'
        har = store.get(uid)
        if har is None:
            t0 = time.perf_counter()
            har = fit_har(ctx, score)
            har['seconds'] = time.perf_counter() - t0
            store.put(uid, har)
            tick(uid, har['seconds'])
        else:
            progress.resumed(uid)
        add('baseline', None, 'har', 'default', har['pred'], converged=har['info']['converged'], seconds=har['seconds'])
        coefs[('baseline', None, 'har', 'default')] = har['coef']
        write_json(tmp / 'preprocess' / market / 'baseline_har.json', dict(columns=har['columns'], design=har['design']))

        for exp in experiments:
            cols = expand(cfg, exp)
            for k in (ks if 'cluster_id' in cols else [None]):
                design_written = False
                for model in models:
                    t_model = time.perf_counter()
                    if model in LINEAR:
                        uid = unit_id(market, exp, k, model)
                        res = store.get(uid)
                        if res is None:
                            t0 = time.perf_counter()
                            res = fit_daily(ctx, exp, k, model, grid(cfg, model), score)
                            store.put(uid, res)
                            tick(uid, time.perf_counter() - t0)
                        else:
                            progress.resumed(uid)
                        points = res['fits']
                    else:
                        res, points, inputs = None, [], None
                        for gi, hp in enumerate(grid(cfg, model)):
                            uid = unit_id(market, exp, k, model, hp_id(hp))
                            fr = store.get(uid)
                            if fr is None:
                                if inputs is None:
                                    inputs = tree_inputs(ctx, exp, k, model, score, es_mask=score)
                                fr = fit_tree_point(ctx, inputs, model, hp)
                                fr.pop('model')
                                fr.update(columns=inputs['columns'], column_hash=inputs['column_hash'],
                                          design=inputs['design'].to_dict())
                                store.put(uid, fr)
                                tick(uid, fr['seconds'])
                            else:
                                progress.resumed(uid)
                            points.append(fr)
                        res = dict(columns=points[0]['columns'], column_hash=points[0]['column_hash'],
                                   design=points[0]['design'])
                        del inputs
                    f = features.setdefault(exp, dict(columns=res['columns'], column_hash=res['column_hash'],
                                                      models={}))
                    if f['column_hash'] != res['column_hash']:
                        raise AssertionError(f'{exp}: column list differs across models')
                    f['models'][model] = res['column_hash']
                    if not design_written and model in LINEAR:
                        write_json(tmp / 'preprocess' / market / f'{exp}{f"_K{k}" if k else ""}.json',
                                   dict(experiment=exp, K=k, fit_window=list(ctx.window), columns=res['columns'],
                                        column_hash=res['column_hash'], design=res['design']))
                        design_written = True
                    if model in TREES:
                        write_json(tmp / 'preprocess' / market / f'{exp}{f"_K{k}" if k else ""}_trees.json',
                                   dict(experiment=exp, K=k, fit_window=list(ctx.window), columns=res['columns'],
                                        column_hash=res['column_hash'], design=res['design']))
                    for gi, fr in enumerate(points):
                        h = hp_id(fr['hp'])
                        info = fr['info']
                        extra = dict(grid_index=gi, seconds=fr['seconds'], family=family_of(model))
                        if model in LINEAR:
                            extra.update(converged=info['converged'], lasso_nonzero=info.get('nonzero'))
                            coefs[(exp, k, model, h)] = fr['coef']
                        else:
                            extra.update({c: info[c] for c in TREE_INFO})
                            extra['empty_levels'] = json.dumps(info['empty_levels'], sort_keys=True)
                            importances[(exp, k, model, h)] = fr['importance']
                        add(exp, k, model, h, fr['pred'], **extra)
                    tm['fits'].append(dict(experiment=exp, K=k, model=model, seconds=time.perf_counter() - t_model))

        scores = pd.DataFrame([r for r in rec['scores'] if r['market'] == market and r['experiment'] != 'baseline'])
        scores['K'] = scores.K.astype('float')
        cols_sel = ['experiment', 'model', 'K', 'hp_id', 'grid_index', 'rmse']
        sel = select(scores[cols_sel], cfg)
        sel.update(market=market, scope=scope_text(models), run_kind='partial', sample_hash_valid=vhash)
        sel['by_family'] = {}
        for fam, members in families(models).items():
            fs = select(scores[scores.model.isin(members)][cols_sel], cfg)
            sel['by_family'][fam] = dict(models=members, K_star=fs['K']['K_star'], R_K=fs['K']['R'],
                                         E_star=fs['experiment']['E_star'], R_E=fs['experiment']['R'],
                                         candidates=fs['experiment']['candidates'],
                                         retention=fs['experiment']['retention'], model=fs['model'])
        selections[market] = sel
        for kk, r in sel['K']['R'].items():
            rec['k_sel'].append(dict(run_kind='partial', market=market, K=kk, R_K=r, limit=sel['K']['limit'],
                                     within_tolerance=r <= sel['K']['limit'], K_star=sel['K']['K_star']))
        best = {(b['experiment'], None if pd.isna(b['K']) else int(b['K']), b['model']): b['hp_id']
                for b in sel['best_hyperparameters']}
        k_star = sel['K']['K_star']

        # coefficients of the best grid point per (experiment, K, model) and HAR
        for (exp, k, model), h in list(best.items()) + [(('baseline', None, 'har'), 'default')]:
            if (exp, k, model, h) not in coefs:              # tree families: importance below instead
                continue
            for term, v in coefs[(exp, k, model, h)].items():
                rec['coefs'].append(dict(run_kind='partial', market=market, experiment=exp, K=k, model=model,
                                         hp_id=h, term=term, coef_standardized=v))

        for (exp, k, model), h in best.items():
            imp = importances.get((exp, k, model, h))
            if imp:
                for feat, v in imp['values'].items():
                    rec['importance'].append(dict(run_kind='partial', market=market, experiment=exp, K=k,
                                                  model=model, hp_id=h, importance_type=imp['type'], feature=feat,
                                                  importance=v))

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
        progress.done(f'{market}/clustering_diagnostics', tm['clustering_and_diagnostics_s'])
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
                       d_r2_oos_trainmean_vs_ma22=ms['r2_oos_trainmean'] - mm['r2_oos_trainmean'])
            dm = dm_nw(dates, preds[s] - y, e_ma)
            row.update(dm_vs_ma22_stat=dm['stat'], dm_vs_ma22_p=dm['p_value'], nw_bandwidth=dm['bandwidth'],
                       n_sessions=dm['T'])
            if exp in ('D2', 'D3'):
                parent = ('D1', None, model, best[('D1', None, model)])
                mp = m_of(parent)
                dp = dm_nw(dates, preds[s] - y, preds[parent] - y)
                row.update(parent='D1', parent_hp_id=parent[3], d_rmse_vs_parent=ms['rmse'] - mp['rmse'],
                           d_mae_vs_parent=ms['mae'] - mp['mae'], d_r2_oos_trainmean_vs_parent=ms['r2_oos_trainmean'] - mp['r2_oos_trainmean'],
                           dm_vs_parent_stat=dp['stat'], dm_vs_parent_p=dp['p_value'],
                           dm_vs_parent_ci95_low=dp['ci95'][0], dm_vs_parent_ci95_high=dp['ci95'][1],
                           same_sample_hash=True)
            rec['increments'].append(row)

        pred_frame = pd.concat([valid[['security_id', 'date', 'y']].reset_index(drop=True),
                                pd.DataFrame({spec_id(*s): p for s, p in preds.items()})], axis=1)
        (tmp / 'predictions').mkdir(exist_ok=True)
        pred_frame.to_parquet(tmp / 'predictions' / f'{market}.parquet', index=False)
        timing['markets'][market] = dict(load_and_prepare_s=tm['load_and_prepare_s'],
                                         clustering_and_diagnostics_s=tm['clustering_and_diagnostics_s'],
                                         kmeans_fit_s=tm['kmeans_fit_s'],
                                         model_fits_s=sum(f['seconds'] for f in tm['fits']), fits=tm['fits'])
        del ctx, rows, valid, preds

    timing['total_s'] = time.perf_counter() - t_run
    timing['resumed'] = resuming
    write_outputs(tmp, cfg, rid, man, state, started, read_log, rec, features, selections, timing, sse_map,
                  compare_with)
    shutil.rmtree(tmp / 'units')
    tmp.rename(run_dir)
    log(f'done in {timing["total_s"]:.1f}s; metrics not shown. Run `python -m auction_models view {run_dir}` to '
        'record the first viewing and print them.')
    return run_dir


def write_outputs(tmp, cfg, rid, man, state, started, read_log, rec, features, selections, timing, sse_map,
                  compare_with=None):
    models = cfg['scope']['models']
    label = scope_label(models)
    trees = [m for m in models if m in TREES]
    write_json(tmp / 'config_resolved.json', dict(config=public(cfg), config_hash=config_hash(cfg),
                                                  sources=cfg['_sources']))
    not_run = (['tree models (lgbm, xgb, catboost)'] if not trees else []) + [
        'rolling-origin anchors', 'walk-forward yD_hat', 'intraday g_b', 'T∪V refit', 'test-set evaluation']
    write_json(tmp / 'run.json', dict(
        run_id=rid, run_kind='partial', label=label, title=cfg.get('title'), scope=cfg['scope'],
        started=started, finished=now(), git=state, feature_version=man['feature_version'],
        feature_fingerprint=man['fingerprint'], seed=cfg['seed'], versions=versions(), environment=environment(cfg),
        read_log=read_log, not_run=not_run))
    if trees:
        body = ('本目录是部分实验：含基准（naive_last、MA22、HAR）、线性模型（OLS、Ridge、Lasso）与树模型（'
                + '、'.join(TREE_NAMES[m] for m in trees) + '），在训练集 T 拟合、验证集 V 比较（树模型在 V 上提前停止）。'
                '不含历史锚点、walk-forward、盘中模型、T∪V 重训与测试集；K* 与 E* 为本次所含模型族上的暂定结果，'
                '不是官方 C_final。不得与完整实验的 run_id 混用。\n')
    else:
        body = ('本目录是部分实验：只含基准（naive_last、MA22、HAR）与线性模型（OLS、Ridge、Lasso），在训练集 T 拟合、'
                '验证集 V 比较。不含树模型、历史锚点、walk-forward、盘中模型与测试集；K* 与 E* 为线性模型族内的暂定结果，'
                '不是全部模型的最终选择。不得与完整实验的 run_id 混用。\n')
    (tmp / 'PARTIAL.md').write_text(f'# PARTIAL RUN — {label}\n\nrun_kind = partial, run_id = {rid}\n\n' + body)
    scores = finalize_scores(pd.DataFrame(rec['scores']), sse_map)
    write_csv(tmp / 'scores_all.csv', scores)
    write_csv(tmp / 'increments.csv', finalize_increments(pd.DataFrame(rec['increments']), scores))
    for name, key in [('samples.csv', 'samples'), ('groups.csv', 'groups'), ('coefficients.csv', 'coefs'),
                      ('cluster_coverage.csv', 'coverage'), ('cluster_sizes.csv', 'sizes'),
                      ('k_selection.csv', 'k_sel')] + ([('importance.csv', 'importance')] if trees else []):
        write_csv(tmp / name, pd.DataFrame(rec[key]))
    write_csv(tmp / 'metrics.csv', best_metrics(scores, selections, 'selected_linear_provisional' if not trees
                                                else 'selected_provisional'))
    if trees:
        es = scores[scores.model.isin(TREES)][['market', 'experiment', 'K', 'model', 'hp_id'] + TREE_INFO +
                                              ['empty_levels', 'seconds']]
        write_csv(tmp / 'early_stopping.csv', es)
    cov = pd.DataFrame(rec['coverage'])
    summ = cov.groupby(['market', 'period', 'profile_lookup']).rows.sum().rename('rows').reset_index()
    summ['share'] = summ.rows / summ.groupby(['market', 'period']).rows.transform('sum')
    write_csv(tmp / 'cluster_coverage_summary.csv', summ.assign(run_kind='partial'))
    write_json(tmp / 'features.json', dict(run_kind='partial', experiments=features, baselines=cfg['baselines']))
    write_json(tmp / 'selection.json', dict(run_kind='partial', label=label, markets=selections))
    write_json(tmp / 'timing.json', timing | dict(machine=platform.machine(), processor=platform.processor()))
    if compare_with:
        write_csv(tmp / 'reproduction.csv', reproduction(scores, compare_with))
    (tmp / 'report.md').write_text(report_trees_md(tmp) if trees else report_md(tmp))
    (tmp / 'LIMITATIONS.md').write_text(limitations_trees_md(tmp) if trees else limitations_md(tmp))


def reproduction(scores, other_dir):
    """Common cells (market, experiment, K, model, hp_id) versus an earlier published partial run."""
    o = pd.read_csv(Path(other_dir) / 'scores_all.csv').rename(columns=LEGACY)
    s = scores.copy()
    for f in (o, s):
        f['K'] = f.K.astype(float)
    m = s.merge(o[KEYS + ['rmse', 'mae', 'n']], on=KEYS, how='inner', suffixes=('', '_earlier'))
    out = m[KEYS + ['rmse', 'rmse_earlier', 'mae', 'mae_earlier', 'n', 'n_earlier']].copy()
    out['abs_diff_rmse'] = (out.rmse - out.rmse_earlier).abs()
    out['abs_diff_mae'] = (out.mae - out.mae_earlier).abs()
    out['source'] = Path(other_dir).name
    return out


LEGACY = {'r2_oos': 'r2_oos_trainmean', 'd_r2_oos_vs_ma22': 'd_r2_oos_trainmean_vs_ma22',
          'd_r2_oos_vs_parent': 'd_r2_oos_trainmean_vs_parent', 'd_r2_oos_vs_D1': 'd_r2_oos_trainmean_vs_D1'}
KEYS = ['market', 'experiment', 'K', 'model', 'hp_id']


def _spec_of(r):
    return spec_id(r.experiment, None if pd.isna(r.K) else int(r.K), r.model, r.hp_id)


def finalize_scores(scores, sse_map):
    """Explicit R2 names; add SSE and r2_oos_vs_ma22 = 1 - SSE / SSE_MA22 (same market, same rows)."""
    s = scores.rename(columns=LEGACY)
    s['sse'] = [sse_map[(r.market, _spec_of(r))] for r in s.itertuples()]
    ma = {m: sse_map[(m, spec_id('baseline', None, 'ma22', 'default'))] for m in s.market.unique()}
    s['r2_oos_vs_ma22'] = [r2_vs(v, ma[m]) for v, m in zip(s.sse, s.market)]
    return s


def finalize_increments(inc, scores):
    i = inc.rename(columns=LEGACY)
    k = scores[KEYS + ['r2_oos_vs_ma22']].copy()
    k['K'] = k.K.astype(float)
    i['K'] = i.K.astype(float)
    return i.merge(k, on=KEYS, how='left', validate='one_to_one')


def best_metrics(scores, selections, flag='selected_linear_provisional'):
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
    for c in ['rmse', 'mae', 'r2_oos_trainmean']:
        m[f'd_{c}_vs_ma22'] = m[c] - m.market.map(ma[c])
    d1 = m[m.experiment == 'D1'].set_index(['market', 'model'])
    for c in ['rmse', 'mae', 'r2_oos_trainmean']:
        par = [d1[c].get((mk, md), np.nan) if e in ('D2', 'D3') else np.nan
               for mk, md, e in zip(m.market, m.model, m.experiment)]
        m[f'd_{c}_vs_D1'] = m[c] - np.array(par, float)
    m[flag] = False
    for market, sel in selections.items():
        w = sel['model']
        e = sel['experiment']['E_star']
        hit = (m.market == market) & (m.experiment == e) & (m.model == w['model']) & (m.hp_id == w['hp_id'])
        if e == 'D2':
            hit &= m.K == w['K']
        m.loc[hit, flag] = True
    order = {'baseline': 0, 'D1': 1, 'D3': 2, 'D2': 3}
    m['_o'] = m.experiment.map(order)
    m = m.sort_values(['market', '_o', 'K', 'model'], kind='mergesort').drop(columns='_o')
    return m.drop(columns=[c for c in ['seconds'] if c in m])




def _fmt(v, d=4):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return ''
    return f'{v:.{d}f}' if isinstance(v, (float, np.floating)) else str(v)


def _p(p):
    if p is None or not np.isfinite(p):
        return ''
    return '<0.001' if p < 0.001 else f'{p:.3f}'


def _k(v):
    return '' if v is None or pd.isna(v) else str(int(v))


def _pct(a, b):
    return f'{(a / b - 1) * 100:+.2f}%'


def selection_lines(s, met):
    """Wording for the pre-registered rule within the scored model families (K is a D2-internal choice)."""
    rk = {int(k): v for k, v in s['K']['R'].items()}
    lim_k, k_star = s['K']['limit'], s['K']['K_star']
    k_best = min(rk, key=rk.get)
    in_k = [k for k in sorted(rk) if rk[k] <= lim_k]
    re_ = s['experiment']['R']
    lim_e, e_star, cand = s['experiment']['limit'], s['experiment']['E_star'], s['experiment']['candidates']
    e_best = min(re_, key=re_.get)
    k_txt = '全部 K' if len(in_k) == len(rk) else 'K ∈ {' + ', '.join(map(str, in_k)) + '}'
    L = [f'- **K（只在 D2 内部比较）**：R(K) = ' + '，'.join(f'K={k}: {_fmt(rk[k])}' for k in sorted(rk)) +
         f'；容忍上限 (1+τ)·min = {_fmt(lim_k)}。{k_txt} 在容忍范围内，按“容忍范围内取最小 K”规则得 **K\\* = {k_star}**。'
         f'K\\* 是 D2 参加实验比较时使用的设置，不表示 K={k_star} 误差最低'
         + (f'（最低为 K={k_best}，RMSE {_fmt(rk[k_best])}）。' if k_best != k_star else '。'),
         f'- **实验**：R(D1) = {_fmt(re_["D1"])}，R(D3) = {_fmt(re_["D3"])}，R(D2, K\\*={k_star}) = {_fmt(re_["D2"])}；'
         f'容忍上限 {_fmt(lim_e)}；在容忍范围内：{", ".join(cand)}。按预注册顺序 D1 → D3 → D2 取第一个，'
         f'暂定 **E\\* = {e_star}**。']
    if e_star != e_best:
        gains = '，'.join(f'{e}{"（K*=" + str(k_star) + "）" if e == "D2" else ""} {_pct(re_[e], re_[e_star])}'
                         for e in ['D3', 'D2'] if e != e_star)
        L.append(f'- **含义**：选择 {e_star} 不是因为它的验证 RMSE 最低（最低为 {e_best}）。相对 {e_star} 的 RMSE 变化为 '
                 f'{gains}，均未超过预注册的 0.5% 实用容忍度，因此按规则在线性模型族内暂不采用画像与聚类。'
                 '这不表示画像或簇没有信息，也不是全部模型族的最终选择（树模型尚未运行）。')
    else:
        L.append(f'- **含义**：{e_star} 的验证 RMSE 最低，且按顺序为容忍范围内第一个。这是线性模型族内的暂定结果，'
                 '不是全部模型族的最终选择。')
    w = s['model']
    pool = met[(met.experiment == e_star) & ((met.K == w['K']) if e_star == 'D2' else met.K.isna())]
    spread = pool.rmse.max() - pool.rmse.min()
    L.append(f'- **{e_star} 内 RMSE 最低的线性模型**：{w["model"]} {w["hp_id"]}（RMSE {_fmt(w["rmse"])}）；'
             f'OLS、Ridge、Lasso 的最优结果相差 {spread:.1e}，可视为相同。')
    return L


def report_md(d, revision=None):
    d = Path(d)
    run = read_json(d / 'run.json')
    met = pd.read_csv(d / 'metrics.csv')
    sel = read_json(d / 'selection.json')['markets']
    inc = pd.read_csv(d / 'increments.csv')
    cov = pd.read_csv(d / 'cluster_coverage_summary.csv')
    smp = pd.read_csv(d / 'samples.csv')
    L = [f'# {LABEL}（部分实验）', '',
         f'- run_id `{run["run_id"]}`，run_kind = partial；代码提交 `{run["git"]["commit"]}`；特征 {run["feature_version"]} '
         f'`{run["feature_fingerprint"][:16]}`']
    if revision:
        L.append(f'- 来源与修订：全部数值来自上述 run 的原始输出，未重新拟合；{revision["revision"]}（代码提交 '
                 f'`{revision["code_commit"]}`）只增补相对 MA22 的 R²_OOS、明确 R² 名称并修订表述，详见 REVISION.md。')
    L += ['- 范围：NYSE、Nasdaq 分别建模；基准 naive_last、MA22、HAR；D1/D3 × OLS/Ridge/Lasso；D2 × K∈{3,5,8,10} × '
          'OLS/Ridge/Lasso。训练集 T=[2022-04-01, 2025-01-01) 拟合，验证集 V=[2025-01-01, 2025-07-01) 比较。',
          '- 未运行：树模型、历史锚点、walk-forward、盘中模型、T∪V 重训、测试集。本报告不含测试集成绩，'
          '不宣称全部模型中的最终胜者。', '',
          '## 指标定义', '',
          '- 全部指标在 log 空间（y = log1p(V^A)）、验证集 V 上计算；同一市场各模型使用完全相同的行（样本哈希一致）。',
          '- **R²_OOS（相对 MA22）** = 1 − SSE(模型) / SSE(MA22)：相对 MA22 基准，样本外平方误差降低的比例。'
          'MA22 自身为 0，正值表示优于 MA22。这是本报告的主要 R² 指标。',
          '- **R²_OOS（训练均值基准）** = 1 − SSE / Σ(y − ȳ_T)²，ȳ_T 为该市场训练集 y 的均值。y 的变化主要来自股票间的'
          '水平差异，因此即使 MA22 该值也约为 0.93；它反映水平的可预测性，不宜用来比较模型间的增益，仅作参考。',
          '- ΔRMSE vs D1：与同一模型族在 D1 下的最优超参数结果之差（负值表示更好）。', '',
          '## 样本', '', '| 市场 | 期间 | 行数 | 证券数 | 样本哈希（前 16 位） |', '|---|---|---:|---:|---|']
    for r in smp.itertuples():
        L.append(f'| {r.market} | {r.period} | {r.n_rows} | {r.n_securities} | `{r.sample_hash[:16]}` |')
    for market, s in sel.items():
        m = met[met.market == market]
        L += ['', f'## {market}', '', '### 验证集指标（每个实验 × K × 模型取验证 RMSE 最优超参数）', '',
              '| 实验 | K | 模型 | 超参数 | RMSE | MAE | R²_OOS（相对 MA22） | R²_OOS（训练均值基准） | ΔRMSE vs MA22 | '
              'ΔRMSE vs D1 |', '|---|---|---|---|---:|---:|---:|---:|---:|---:|']
        for r in m.itertuples():
            L.append(f'| {r.experiment} | {_k(r.K)} | {r.model} | {r.hp_id} | {_fmt(r.rmse)} | {_fmt(r.mae)} | '
                     f'{_fmt(r.r2_oos_vs_ma22)} | {_fmt(r.r2_oos_trainmean)} | {_fmt(r.d_rmse_vs_ma22)} | '
                     f'{_fmt(r.d_rmse_vs_D1)} |')
        L += ['', '### 线性模型族内的暂定选择（预注册规则，τ = 0.5%，只用验证 RMSE）', ''] + selection_lines(s, m)
        L += ['', '### 相对 D1 的增量与 DM-NW 检验（探索性，见下文说明）', '',
              '| 实验 | K | 模型 | ΔRMSE vs D1 | 相对变化 | R²_OOS（相对 MA22） | DM-NW 统计量 | p 值（探索性） |',
              '|---|---|---|---:|---:|---:|---:|---:|']
        mi = inc[(inc.market == market) & inc.experiment.isin(['D2', 'D3'])]
        for r in mi.itertuples():
            base = r.rmse - r.d_rmse_vs_parent
            L.append(f'| {r.experiment} | {_k(r.K)} | {r.model} | {_fmt(r.d_rmse_vs_parent, 5)} | '
                     f'{_pct(r.rmse, base)} | {_fmt(r.r2_oos_vs_ma22)} | {_fmt(r.dm_vs_parent_stat, 2)} | '
                     f'{_p(r.dm_vs_parent_p)} |')
        c = cov[cov.market == market]
        L += ['', '### 画像可用性（行级，评估样本）', '', '| 期间 | 状态 | 行数 | 占比 |', '|---|---|---:|---:|']
        for r in c.itertuples():
            L.append(f'| {r.period} | {r.profile_lookup} | {r.rows} | {_fmt(r.share, 4)} |')
    n_sess = int(inc.n_sessions.dropna().iloc[0]) if inc.n_sessions.notna().any() else None
    bw = int(inc.nw_bandwidth.dropna().iloc[0]) if inc.nw_bandwidth.notna().any() else None
    n_cmp = int(inc[inc.experiment.isin(['D2', 'D3'])].groupby('market').size().max())
    L += ['', '## 验证集检验的性质：探索性', '',
          f'- 增量表中的 DM-NW 检验在验证集 V 上进行（{n_sess} 个交易日，Newey-West 带宽 {bw}）。'
          'V 同时用于超参数、K 与实验的选择，检验在首次查看指标之后整理，'
          f'且每个市场同时报告 {n_cmp} 组比较而未做多重比较校正。因此 p 值只具探索性，不作为确认性证据。',
          '- DM-NW 的原假设是两模型日度横截面平均平方误差相等，与 0.5% 实用容忍度无关。p 值小只说明差异可以检出，'
          '不说明差异在实用上重要；p 值不参与任何选择。',
          '- p 值低于 0.001 时显示为 “<0.001”；精确值见 increments.csv。',
          '- 确认性评估只在测试集上进行一次；测试集尚未评估，继续隔离。', '',
          '## 严格性边界', '',
          '- 由构造保证：预处理、聚类与模型参数只用 T 拟合；V 只用于打分与线性模型族内选择；测试集的行在读取时即被过滤，'
          '未被拟合、打分或展示。读取方式：' + READ_METHOD,
          '- 未由构造保证：候选空间与定义（特征列表、窗口 22/126、画像阈值、K∈{3,5,8,10}、τ=0.5%、网格、选择规则）'
          '是在看过全期数据摘要后设计的，已在运行前提交；A1 拆股公告可得性假设；`research_included_pit` 以当日标签存在为条件、'
          '暂缓证券与 `tpci` 为全窗口判定；数据为下载快照。',
          '- 训练集内的聚类指派属样本内拟合（早期行的簇参数受后期训练数据影响），不作为样本外证据。',
          '- 首次查看验证指标的时间见 `viewing.json`；此后候选空间与网格未作修改，如有修改须另开 change 并披露。', '']
    return '\n'.join(L) + '\n'


def limitations_md(d):
    d = Path(d)
    sc = pd.read_csv(d / 'scores_all.csv')
    nonconv = sc[(sc.model == 'lasso') & (sc.converged == False)]  # noqa: E712
    met = pd.read_csv(d / 'metrics.csv')
    edge = []
    for model, key in [('ridge', 'alpha'), ('lasso', 'alpha')]:
        sub = sc[sc.model == model]
        grid_vals = sorted({float(h.split('=')[1]) for h in sub.hp_id})
        for r in met[met.model == model].itertuples():
            a = float(r.hp_id.split('=')[1])
            if a in (grid_vals[0], grid_vals[-1]):
                edge.append(f'{r.market} {r.experiment}{"" if pd.isna(r.K) else f" K={int(r.K)}"} {model} {r.hp_id}')
    L = ['# 已知限制（部分实验）', '',
         '1. 只含基准与线性模型族。K* 与 E* 是线性模型族内按预注册规则得到的暂定结果，不是官方 C_final，'
         '不代表全部模型中的胜者；树模型运行后按同一规则在全部模型上重新执行，结论可能改变。',
         '2. 只做单次 T→V 比较：未运行历史锚点、walk-forward、盘中 g_b、T∪V 重训与测试集评估。',
         '3. 线性模型只能利用画像与簇的截距/加性平移，不能利用交互（如 `pf_dev_std` 调节偏离可信度）；'
         'D2/D3 在线性模型族下的增益低于容忍度时，只能说明在该市场、线性模型族与样本下画像未提供超过容忍度的额外预测价值。',
         '4. 验证集检验是探索性的：V 同时用于选择，检验在查看指标后整理，多组比较未校正；V 约 6 个月，'
         'DM-NW 功效有限；p 值不参与选择，“不显著”不写成“等效”，“显著”也不等于超过实用容忍度。',
         '5. R² 有两种口径：主要指标为相对 MA22 的 R²_OOS；训练均值基准的 R²_OOS 主要反映水平可预测性（MA22 也约 0.93），'
         '不宜用于比较模型间的增益。',
         '6. 训练集行的簇指派与 D3 画像预处理参数在 T 上拟合，训练期内属样本内；验证期为冻结参数下的样本外。',
         '7. 诊断缺项：画像重测可靠性、`pf_dev_ac1`/`pf_dollar_auc` 的诊断相关、树模型重要性（gain/SHAP）本批未计算；'
         '线性重要性以标准化系数给出（coefficients.csv）。',
         '8. 测试集隔离方式：' + READ_METHOD + ' 不为避免物理读取而重构存储。',
         '9. 与后续完整实验的对照：在相同特征输入、相同解析后父配置、相同代码与依赖版本下，完整实验应复现本批相同单元格；'
         '代码或依赖版本不同时不承诺逐位一致，只报告差异及原因。',
         '10. 严格性边界见 report.md：候选空间在看过全期数据摘要后设计；A1 假设；`research_included_pit` 当日标签条件；数据快照。',
         f'11. Lasso 未收敛的网格点：{len(nonconv)} 个' + (
             '（' + '；'.join(f'{r.market} {r.experiment}{"" if pd.isna(r.K) else f" K={int(r.K)}"} {r.hp_id}'
                             for r in nonconv.itertuples()) + '）。' if len(nonconv) else '。'),
         f'12. 最优超参数落在预注册网格端点的组合：{len(edge)} 个' + ('（' + '；'.join(edge) + '）' if edge else '') +
         '。同一实验内 OLS、Ridge、Lasso 的验证 RMSE 几乎相同，因此不影响结论；网格按预注册保持不变。',
         '13. 首次查看验证指标的实际时间记录在 viewing.json。', '']
    return '\n'.join(L) + '\n'


# ---------------------------------------------------------------- revisions (no refit)

REVISIONS = {
    'rev1': [
        '增补相对 MA22 的样本外 R²：r2_oos_vs_ma22 = 1 − SSE/SSE(MA22)，SSE 由已保存的验证集逐行预测重新求和得到（新增 sse 列）。',
        '原 r2_oos（训练均值基准）更名为 r2_oos_trainmean；相应差值列更名为 d_r2_oos_trainmean_vs_*。数值不变。',
        'report.md：p 值低于 0.001 显示为 “<0.001”；K* 表述为 D2 内部按最小 K 规则的设置（不表示误差最低）；'
        'E* = D1 表述为“D2/D3 的增益未超过 0.5% 容忍度”而非“D1 误差最低”；新增“验证集检验的性质：探索性”一节。',
        'LIMITATIONS.md：增补 R² 口径、检验探索性与网格端点说明。',
    ]}


def revise(run_dir, name='rev1', git=None, log=print):
    """Derive a revised summary from a run's saved outputs without refitting; originals are left untouched."""
    run_dir = Path(run_dir)
    run = read_json(run_dir / 'run.json')
    if run.get('run_kind') != 'partial':
        raise ValueError('not a partial run')
    state = git if git is not None else git_state()
    rev = run_dir / 'revisions' / name
    if rev.exists():
        shutil.rmtree(rev)
    rev.mkdir(parents=True)
    sources = ['scores_all.csv', 'metrics.csv', 'increments.csv', 'selection.json'] + sorted(
        str(p.relative_to(run_dir)) for p in (run_dir / 'predictions').glob('*.parquet'))
    hashes = {s: hashlib.sha256((run_dir / s).read_bytes()).hexdigest() for s in sources}
    scores = pd.read_csv(run_dir / 'scores_all.csv')
    sse_map, check = {}, []
    for market in scores.market.unique():
        P = pd.read_parquet(run_dir / 'predictions' / f'{market}.parquet')
        for r in scores[scores.market == market].itertuples():
            v = sse(P[_spec_of(r)].to_numpy(), P.y.to_numpy())
            sse_map[(market, _spec_of(r))] = v
            check.append(abs(np.sqrt(v / r.n) - r.rmse) / r.rmse)
    if max(check) > 1e-8:
        raise AssertionError('saved predictions do not reproduce the recorded RMSE')
    new_scores = finalize_scores(scores, sse_map)
    new_inc = finalize_increments(pd.read_csv(run_dir / 'increments.csv'), new_scores)
    met = pd.read_csv(run_dir / 'metrics.csv').rename(columns=LEGACY)
    k = new_scores[KEYS + ['sse', 'r2_oos_vs_ma22']].copy()
    met = met.merge(k, on=KEYS, how='left', validate='one_to_one')
    for f in PUBLISH:
        if f not in ('README.md', 'report.md', 'LIMITATIONS.md') and (run_dir / f).exists():
            shutil.copy2(run_dir / f, rev / f)
    write_csv(rev / 'scores_all.csv', new_scores)
    write_csv(rev / 'increments.csv', new_inc)
    write_csv(rev / 'metrics.csv', met)
    info = dict(revision=name, created=now(), source_run_id=run['run_id'], source_commit=run['git']['commit'],
                code_commit=state['commit'], code_dirty=state['dirty'], refit=False, source_files_sha256=hashes,
                rmse_reproduction_max_rel_error=float(max(check)), changes=REVISIONS[name])
    write_json(rev / 'revision.json', info)
    (rev / 'report.md').write_text(report_md(rev, info))
    (rev / 'LIMITATIONS.md').write_text(limitations_md(rev))
    (rev / 'REVISION.md').write_text(
        f'# 修订 {name}（未重新拟合）\n\n- 来源：run `{run["run_id"]}`（代码提交 `{run["git"]["commit"]}`）的原始输出，'
        f'原始文件保持不变；源文件 sha256 见 revision.json。\n- 修订代码提交：`{state["commit"]}`。\n'
        f'- 校验：由已保存预测重算的 RMSE 与原记录的最大相对差 {max(check):.1e}。\n\n## 变更\n\n'
        + '\n'.join(f'- {c}' for c in REVISIONS[name]) + '\n')
    log(f'revision {name} written to {rev}')
    return rev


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


def latest_revision(run_dir):
    revs = sorted(p for p in (Path(run_dir) / 'revisions').glob('rev*') if (p / 'revision.json').exists())
    return revs[-1] if revs else None


NO_VIEWING = '未记录（研究者决定不运行 `view`；首次查看时间不作为发布条件）'


def publish(run_dir, results_root=None, log=print, require_viewing=True):
    run_dir = Path(run_dir)
    viewed = (run_dir / 'viewing.json').exists()
    if require_viewing and not viewed:
        raise ValueError('run `view` first so the first viewing time is recorded before publishing '
                         '(or pass --no-viewing-record to publish without it, disclosed in README)')
    run = read_json(run_dir / 'run.json')
    if run.get('run_kind') != 'partial':
        raise ValueError('not a partial run')
    rev = latest_revision(run_dir)
    top = rev or run_dir
    dest = Path(results_root or ROOT / 'results') / f'partial-{run["run_id"]}'
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    files = []
    for name in PUBLISH + (['REVISION.md', 'revision.json'] if rev else []):
        if name == 'README.md':
            continue
        src = top / name if (top / name).exists() else run_dir / name
        if (name in OPTIONAL or name == 'viewing.json') and not src.exists():
            continue
        shutil.copy2(src, dest / name)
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
    if not viewed:                                  # published copies only; run outputs stay unchanged
        for name in ('report.md', 'LIMITATIONS.md'):
            if (dest / name).exists():
                t = (dest / name).read_text()
                t = t.replace('首次查看本次验证指标的时间见 `viewing.json`。', f'首次查看本次验证指标的时间：{NO_VIEWING}。')
                t = t.replace('首次查看验证指标的实际时间记录在 viewing.json。', f'首次查看验证指标的实际时间：{NO_VIEWING}。')
                (dest / name).write_text(t)
    rinfo = read_json(rev / 'revision.json') if rev else None
    viewing = read_json(run_dir / 'viewing.json') if viewed else dict(first_viewed_at=NO_VIEWING)
    (dest / 'README.md').write_text(readme_md(run, viewing, files, rinfo))
    log(f'published {len(files) + 1} files to {dest}')
    return dest


DESCRIPTIONS = {
    'PARTIAL.md': '部分实验标记与范围说明',
    'LIMITATIONS.md': '已知限制',
    'REVISION.md': '修订说明（未重新拟合；来源与校验）',
    'revision.json': '修订记录：源文件 sha256、修订代码提交、RMSE 重算校验',
    'report.md': '汇总报告（指标定义、样本、验证指标、线性模型族内暂定选择、增量与探索性检验、画像可用性、严格性边界）',
    'run.json': 'run_id、git 提交、特征指纹、包版本、种子、读取过滤记录、未运行项',
    'config_resolved.json': '解析后配置（父配置 + scope）与源文件哈希',
    'viewing.json': '首次查看验证指标的实际时间',
    'samples.csv': '各市场 × 期间样本行数、证券数与样本哈希',
    'features.json': '各实验展开列清单与列清单哈希（各模型相同）',
    'metrics.csv': '基准与每个实验 × K × 模型的最优超参数验证指标（RMSE、MAE、r2_oos_vs_ma22、r2_oos_trainmean 及差值）',
    'scores_all.csv': '全部网格点的验证指标（含 SSE、两种 R²、收敛与耗时）',
    'selection.json': '线性模型族内按预注册规则的完整选择记录（超参数、R(K)、K*、R(E)、E*、模型）',
    'k_selection.csv': 'K 选择表（D2 内部）',
    'increments.csv': '增量表：相对 MA22 与 D1 的差、r2_oos_vs_ma22、DM-NW 统计量、精确 p 值（探索性）、置信区间',
    'groups.csv': '按市值五分位、月末/普通日、K* 簇的分组误差',
    'coefficients.csv': '最优超参数线性模型与 HAR 的标准化系数',
    'cluster_coverage.csv': '按月 × 画像状态的行数与占比（评估样本）',
    'cluster_coverage_summary.csv': '按期间 × 画像状态的覆盖汇总',
    'cluster_sizes.csv': '各 K 的簇规模（拟合证券-月、训练/验证行）与中心',
    'timing.json': '耗时（加载、聚类与诊断、每次拟合）',
    'early_stopping.csv': '树模型每个网格点的早停记录：学习率、上限轮数、耐心、实际运行轮数、最佳树数、停止原因、是否触及上限、无样本类别',
    'importance.csv': '最优网格点的树模型重要性（LightGBM gain / XGBoost total_gain / CatBoost PredictionValuesChange）',
    'reproduction.csv': '与此前部分实验共同单元格的复现对照（只报告）',
    'plan.json': '运行前展开的工作单元与预计耗时（design M7c；只用于监控）',
}


def readme_md(run, viewing, files, revision=None):
    label = run.get('label', LABEL)
    trees = [m for m in run['scope']['models'] if m in TREES]
    L = [f'# {label}（部分实验，run_kind = partial）', '',
         f'- run_id：`{run["run_id"]}`（目录名 `partial-{run["run_id"]}`；与后续完整实验 run_id 不同）',
         f'- 代码提交：`{run["git"]["commit"]}`；特征：{run["feature_version"]} `{run["feature_fingerprint"]}`',
         f'- 运行：{run["started"]} → {run["finished"]}；首次查看验证指标：{viewing["first_viewed_at"]}']
    if revision:
        L.append(f'- 当前版本：修订 {revision["revision"]}（{revision["created"]}，代码提交 `{revision["code_commit"]}`），'
                 '由原始输出派生、未重新拟合；见 REVISION.md。')
    if trees:
        L += ['- 范围：NYSE、Nasdaq；naive_last、MA22、HAR；D1、D3、D2 × K∈{3,5,8,10} × {'
              + ', '.join(run['scope']['models']) + '}；T 拟合、V 比较；树模型在 V 上提前停止（验证 RMSE 含乐观偏差）。',
              '- 主要 R² 指标为相对 MA22 的 R²_OOS（r2_oos_vs_ma22）。验证集上的 DM-NW 检验为探索性。',
              '- 未包含：' + '、'.join(run['not_run']) + '。K*、E* 与模型为暂定结果，不是官方 C_final。']
    else:
        L += ['- 范围：NYSE、Nasdaq；naive_last、MA22、HAR；D1/D3 × OLS/Ridge/Lasso；D2 × K∈{3,5,8,10} × OLS/Ridge/Lasso；'
              'T 拟合、V 比较。',
              '- 主要 R² 指标为相对 MA22 的 R²_OOS（r2_oos_vs_ma22）；训练均值基准的 R²（r2_oos_trainmean）仅作参考。',
              '- 验证集上的 DM-NW 检验为探索性，p 值不作确认性证据。',
              '- 未包含：测试集成绩、树模型、历史锚点、walk-forward、盘中模型。K*、E* 为线性模型族内暂定结果，'
              '不是全部模型中的最终胜者。']
    L += ['- 行级产物（逐股票日预测、画像、指派表）只保存在本地 `Data/experiments/partial/<run_id>/`，不在本目录。', '',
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


# ---------------------------------------------------------------- report for runs that include tree families

FAMILY_NAMES = {'linear': '线性（OLS/Ridge/Lasso）', 'lgbm': 'LightGBM', 'xgb': 'XGBoost', 'catboost': 'CatBoost',
                'trees': '树模型（三类合并）'}
DEFINITIONS = [
    '- 全部指标在 log 空间（y = log1p(V^A)）、验证集 V 上计算；同一市场各模型使用完全相同的行（样本哈希一致）。',
    '- **R²_OOS（相对 MA22）** = 1 − SSE(模型) / SSE(MA22)：相对 MA22 基准，样本外平方误差降低的比例。'
    'MA22 自身为 0，正值表示优于 MA22。这是本报告的主要 R² 指标。',
    '- **R²_OOS（训练均值基准）** = 1 − SSE / Σ(y − ȳ_T)²，ȳ_T 为该市场训练集 y 的均值；它主要反映水平的可预测性'
    '（MA22 也约 0.93），不宜用来比较模型间的增益，仅作参考。',
    '- ΔRMSE vs D1：与同一模型在 D1 下的最优超参数结果之差（负值表示更好）。']


def selection_lines_all(s, met):
    rk = {int(k): v for k, v in s['K']['R'].items()}
    lim_k, k_star = s['K']['limit'], s['K']['K_star']
    k_best = min(rk, key=rk.get)
    in_k = [k for k in sorted(rk) if rk[k] <= lim_k]
    re_ = s['experiment']['R']
    lim_e, e_star, cand = s['experiment']['limit'], s['experiment']['E_star'], s['experiment']['candidates']
    e_best = min(re_, key=re_.get)
    k_txt = '全部 K' if len(in_k) == len(rk) else 'K ∈ {' + ', '.join(map(str, in_k)) + '}'
    L = [f'- **K（只在 D2 内部比较，取各模型最低）**：R(K) = ' + '，'.join(f'K={k}: {_fmt(rk[k])}' for k in sorted(rk)) +
         f'；容忍上限 {_fmt(lim_k)}。{k_txt} 在容忍范围内，按最小 K 规则得 **K\\* = {k_star}**'
         + (f'（误差最低为 K={k_best}，RMSE {_fmt(rk[k_best])}）。' if k_best != k_star else '。'),
         f'- **实验**：R(D1) = {_fmt(re_["D1"])}，R(D3) = {_fmt(re_["D3"])}，R(D2, K\\*={k_star}) = {_fmt(re_["D2"])}；'
         f'容忍上限 {_fmt(lim_e)}；在容忍范围内：{", ".join(cand)}；按 D1 → D3 → D2 取第一个，暂定 **E\\* = {e_star}**'
         f'（{s["experiment"]["retention"]}）。']
    if e_star != e_best:
        gains = '，'.join(f'{e}{"（K*=" + str(k_star) + "）" if e == "D2" else ""} {_pct(re_[e], re_[e_star])}'
                         for e in ['D1', 'D3', 'D2'] if e != e_star)
        L.append(f'- **含义**：选择 {e_star} 不是因为它的验证 RMSE 最低（最低为 {e_best}）；相对 {e_star} 的 RMSE 变化为 '
                 f'{gains}，未超过预注册的 0.5% 实用容忍度。这不表示画像或簇没有信息。')
    w = s['model']
    L.append(f'- **模型**：{e_star} 内验证 RMSE 最低的是 {w["model"]} {w["hp_id"]}（RMSE {_fmt(w["rmse"])}）。'
             '这是本次所含模型族上的暂定配置，不是官方 C_final（未运行历史锚点与 T∪V 重训）。')
    return L


def report_trees_md(d):
    d = Path(d)
    run = read_json(d / 'run.json')
    met = pd.read_csv(d / 'metrics.csv')
    sel = read_json(d / 'selection.json')['markets']
    inc = pd.read_csv(d / 'increments.csv')
    cov = pd.read_csv(d / 'cluster_coverage_summary.csv')
    smp = pd.read_csv(d / 'samples.csv')
    es = pd.read_csv(d / 'early_stopping.csv')
    cfg = read_json(d / 'config_resolved.json')['config']
    tr = cfg['trees']
    models = run['scope']['models']
    L = [f'# {run["label"]}（部分实验）', '',
         f'- run_id `{run["run_id"]}`，run_kind = partial；代码提交 `{run["git"]["commit"]}`；特征 {run["feature_version"]} '
         f'`{run["feature_fingerprint"][:16]}`',
         '- 范围：NYSE、Nasdaq 分别建模；基准 naive_last、MA22、HAR；D1、D3、D2 × K∈{3,5,8,10} × {'
         + ', '.join(models) + '}。训练集 T=[2022-04-01, 2025-01-01) 拟合，验证集 V=[2025-01-01, 2025-07-01) 比较。',
         '- 未运行：' + '、'.join(run['not_run']) + '。本报告不含测试集成绩；K*、E* 与模型为暂定结果，不是官方 C_final。', '',
         '## 树模型训练规则（design M7b，运行前登记）', '',
         f'- 网格 = 结构网格 × 学习率 {tr["learning_rate"]}；每个学习率 max_rounds = ceil({tr["rounds_per_lr"]}/lr) = '
         f'{tr["max_rounds"]}，patience = ceil({tr["patience_per_lr"]}/lr) = {tr["patience"]}。',
         '- 提前停止在验证集 V 上进行（与选择评分同一批行），指标为 log 空间 RMSE；每个网格点记录实际运行轮数、最佳树数、'
         '停止原因与是否触及上限。',
         '- `cluster_id`、`dow` 以原生类别传入（CatBoost one_hot_max_size = '
         f'{cfg["models"].get("catboost", {}).get("params", {}).get("one_hot_max_size", "—")}，走 one-hot、不计算 Ctr）；'
         '画像缺失以 NaN 传入；超出固定类别全集的值报错。',
         f'- 线程数 {tr["threads"]}；LightGBM deterministic 并固定按行构建直方图；种子 {cfg["seed"]}。', '',
         '## 指标定义', ''] + DEFINITIONS + ['',
         '## 样本', '', '| 市场 | 期间 | 行数 | 证券数 | 样本哈希（前 16 位） |', '|---|---|---:|---:|---|']
    for r in smp.itertuples():
        L.append(f'| {r.market} | {r.period} | {r.n_rows} | {r.n_securities} | `{r.sample_hash[:16]}` |')
    for market, s in sel.items():
        m = met[met.market == market]
        L += ['', f'## {market}', '', '### 验证集指标（每个实验 × K × 模型取验证 RMSE 最优超参数）', '',
              '| 实验 | K | 模型 | 超参数 | RMSE | MAE | R²_OOS（相对 MA22） | ΔRMSE vs MA22 | ΔRMSE vs D1 |',
              '|---|---|---|---|---:|---:|---:|---:|---:|']
        for r in m.itertuples():
            L.append(f'| {r.experiment} | {_k(r.K)} | {r.model} | {r.hp_id} | {_fmt(r.rmse)} | {_fmt(r.mae)} | '
                     f'{_fmt(r.r2_oos_vs_ma22)} | {_fmt(r.d_rmse_vs_ma22)} | {_fmt(r.d_rmse_vs_D1)} |')
        L += ['', '### 全部模型族上的暂定选择（预注册规则，τ = 0.5%，只用验证 RMSE）', ''] + selection_lines_all(s, m)
        L += ['', '### 按模型族的同规则结果（design M7 第 7 条）', '',
              '| 模型族 | K* | E* | 保留结论 | 模型 | 超参数 | RMSE |', '|---|---:|---|---|---|---|---:|']
        for fam, f in s['by_family'].items():
            L.append(f'| {FAMILY_NAMES.get(fam, fam)} | {f["K_star"]} | {f["E_star"]} | {f["retention"]} | '
                     f'{f["model"]["model"]} | {f["model"]["hp_id"]} | {_fmt(f["model"]["rmse"])} |')
        best = m[m.model.isin(TREES)]
        e = es[es.market == market]
        L += ['', '### 树模型早停记录（各实验 × K × 模型的最优网格点）', '',
              '| 实验 | K | 模型 | 超参数 | 最佳树数 | 实际运行轮数 | 停止原因 | 触及上限 |', '|---|---|---|---|---:|---:|---|---|']
        for r in best.itertuples():
            k = r.K if not pd.isna(r.K) else None
            q = e[(e.experiment == r.experiment) & (e.model == r.model) & (e.hp_id == r.hp_id) &
                  ((e.K == k) if k is not None else e.K.isna())].iloc[0]
            L.append(f'| {r.experiment} | {_k(r.K)} | {r.model} | {r.hp_id} | {int(q.best_n_trees)} | '
                     f'{int(q.n_rounds_run)} | {q.stop_reason} | {"是" if q.hit_cap else "否"} |')
        cap = e.groupby(['model', 'learning_rate']).hit_cap.agg(['sum', 'count']).reset_index()
        L += ['', '全部网格点中触及上限的个数（按模型 × 学习率）：' + '；'.join(
            f'{r.model} lr={r.learning_rate:g}: {int(r["sum"])}/{int(r["count"])}' for _, r in cap.iterrows()) + '。']
        L += ['', '### 相对 D1 的增量与 DM-NW 检验（探索性）', '',
              '| 实验 | K | 模型 | ΔRMSE vs D1 | 相对变化 | R²_OOS（相对 MA22） | DM-NW 统计量 | p 值（探索性） |',
              '|---|---|---|---:|---:|---:|---:|---:|']
        mi = inc[(inc.market == market) & inc.experiment.isin(['D2', 'D3'])]
        for r in mi.itertuples():
            base = r.rmse - r.d_rmse_vs_parent
            L.append(f'| {r.experiment} | {_k(r.K)} | {r.model} | {_fmt(r.d_rmse_vs_parent, 5)} | '
                     f'{_pct(r.rmse, base)} | {_fmt(r.r2_oos_vs_ma22)} | {_fmt(r.dm_vs_parent_stat, 2)} | '
                     f'{_p(r.dm_vs_parent_p)} |')
        c = cov[cov.market == market]
        L += ['', '### 画像可用性（行级，评估样本）', '', '| 期间 | 状态 | 行数 | 占比 |', '|---|---|---:|---:|']
        for r in c.itertuples():
            L.append(f'| {r.period} | {r.profile_lookup} | {r.rows} | {_fmt(r.share, 4)} |')
    if (d / 'reproduction.csv').exists():
        rp = pd.read_csv(d / 'reproduction.csv')
        L += ['', '## 与此前部分实验的复现检查（只报告）', '',
              f'- 对照：`{rp.source.iloc[0] if len(rp) else "—"}`；共同单元格 {len(rp)} 个（市场 × 实验 × K × 模型 × 超参数）。',
              f'- RMSE 最大绝对差 {rp.abs_diff_rmse.max():.3g}，MAE 最大绝对差 {rp.abs_diff_mae.max():.3g}；'
              f'行数不一致的单元格 {int((rp.n != rp.n_earlier).sum())} 个。',
              '- 代码提交与配置文件不同（新增树模型登记），不承诺逐位一致；差异明细见 reproduction.csv。']
    n_sess = int(inc.n_sessions.dropna().iloc[0]) if inc.n_sessions.notna().any() else None
    L += ['', '## 需要说明的偏差与变更', '',
          '- **早停乐观偏差**：树模型在 V 上提前停止，又在 V 上比较，因此树模型的验证 RMSE 含轻微乐观偏差。'
          '树模型族内 D1/D2/D3 与 K 的比较中大致抵消；跨模型族比较（树对线性、上表“模型”一步）中不抵消，应谨慎解读。',
          '- **网格变更披露**：原设计树模型网格 ≤ 4 点、单一学习率 0.05；2026-11-28 在任何树模型运行之前改为结构网格 × '
          '学习率 {0.03, 0.05, 0.10}，上限轮数与耐心按 1/lr 缩放（design M6/M7b）。',
          '- 触及上限只记录、不延长、不调学习率；最佳树数不按样本量缩放（后续重训固定树数）。', '',
          '## 验证集检验的性质：探索性', '',
          f'- DM-NW 检验在 V 上进行（{n_sess} 个交易日）；V 同时用于早停、超参数、K 与实验选择，且多组比较未校正。'
          'p 值只具探索性，不参与任何选择；“不显著”不写成“等效”，“显著”也不等于超过实用容忍度。',
          '- 确认性评估只在测试集上进行一次；测试集尚未评估，继续隔离。', '',
          '## 严格性边界', '',
          '- 由构造保证：预处理、聚类与模型参数只用 T 拟合；V 只用于早停、打分与暂定选择；测试集的行在读取时即被过滤。'
          '读取方式：' + READ_METHOD,
          '- 未由构造保证：候选空间与定义（特征列表、窗口、画像阈值、K、τ、网格与学习率、选择规则）是在看过全期数据摘要后设计的，'
          '已在运行前提交；线性部分的 V 结果在树模型网格登记前已被查看（见此前部分实验的 viewing.json）；'
          'A1 假设；`research_included_pit` 当日标签条件；数据快照。',
          '- 训练集内的聚类指派属样本内拟合，不作为样本外证据。',
          '- 首次查看本次验证指标的时间见 `viewing.json`。', '']
    return '\n'.join(L) + '\n'


def limitations_trees_md(d):
    d = Path(d)
    es = pd.read_csv(d / 'early_stopping.csv')
    L = ['# 已知限制（部分实验，含树模型）', '',
         '1. 只做单次 T→V 比较：未运行历史锚点、walk-forward、盘中 g_b、T∪V 重训与测试集评估；K*、E* 与模型为暂定结果。',
         '2. 树模型在 V 上提前停止并在 V 上比较，验证 RMSE 含乐观偏差；跨模型族比较不抵消。',
         f'3. 触及上限的网格点：{int(es.hit_cap.sum())}/{len(es)}（明细见 early_stopping.csv），按规则不延长。',
         '4. 线性模型只能利用画像与簇的截距/加性平移；树模型可利用交互。结论须按市场、模型族、样本表述。',
         '5. 验证集检验是探索性的；V 约 6 个月，DM-NW 功效有限。',
         '6. 树模型重要性：LightGBM 为 gain、XGBoost 为 total_gain、CatBoost 为 PredictionValuesChange（importance.csv），'
         '三者口径不同，不可直接横向比较；SHAP 未计算。',
         '7. 逐位一致只在相同库版本、相同环境与线程数下声明（run.json 的 versions 与 environment）。',
         '8. 测试集隔离方式：' + READ_METHOD,
         '9. 首次查看验证指标的实际时间记录在 viewing.json。', '']
    return '\n'.join(L) + '\n'
