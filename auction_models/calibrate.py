"""Timing calibration (`estimate`, design M7c) and the real-data repeat check (`repeat-check`, design M7b / task 5.4).

estimate: on training rows only, fits each tree library x structure point with a fixed number of trees (no eval set,
no validation rows, no metric), times linear fits and the market setup, and writes timing_calibration_<key>.json.
It then prints the projected wall time of the configured partial run and, for information only, of the selection
anchors (the annual fallback is still decided by the measured first-anchor time T1, design M6).

repeat-check: fits one grid point per tree library twice on T with early stopping on V and compares prediction
hashes, tree-structure hashes and save/reload predictions. Only hashes and match flags are written or printed -
no metric and no early-stopping quantity.
"""
import hashlib
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import cluster as clu
from .data import feature_dir, load_daily, load_profiles, manifest
from .experiment import ROOT, config_hash, load_config
from .io import write_json
from .models import LINEAR, TREES, TreeModel, grid
from .partial import (calibration_path, daily_columns, environment, now, plan_units, versions)
from .pipeline import MarketContext, fit_daily, fit_tree_point, tree_inputs
from .progress import hms, structure_key


def _months_before(date, n):
    return (pd.Timestamp(date) - pd.DateOffset(months=n)).strftime('%Y-%m-%d')


def _contexts(cfg, fdir, man, log):
    split, ccfg = cfg['split'], cfg['clustering']
    end = split['test_start']
    profiles, _ = load_profiles(fdir, end, ccfg['profiles'])
    provenance = dict(feature_version=man['feature_version'], feature_fingerprint=man['fingerprint'],
                      run_kind='calibration')
    for market in cfg['markets']:
        t0 = time.perf_counter()
        daily, _ = load_daily(fdir, market, end, daily_columns(cfg))
        ctx = MarketContext(cfg, daily, profiles, market, split['train_start'], split['valid_start'], provenance)
        del daily
        yield market, ctx, profiles, time.perf_counter() - t0


def estimate(config_path, data_dir=None, out_root=None, rounds=(10, 40), log=print):
    data_dir = Path(data_dir or ROOT / 'Data')
    fdir = feature_dir(data_dir)
    man = manifest(fdir)
    cfg = load_config(config_path, fdir / 'feature_dictionary.csv')
    out_root = Path(out_root or data_dir / 'experiments')
    models = cfg['scope']['models']
    ks = [int(k) for k in cfg['clustering']['k_candidates']]
    r1, r2 = rounds
    cal = dict(created=now(), config_hash=config_hash(cfg), feature_fingerprint=man['fingerprint'],
               rounds=list(rounds), versions=versions(), environment=environment(cfg), markets={},
               note='timings on training rows only; fixed trees, no eval set, no validation metric (design M7c)')
    for market, ctx, profiles, setup_s in _contexts(cfg, fdir, man, log):
        fit = ctx.fit_rows
        n_fit = int(fit.sum())
        months_of = ctx.rows.loc[fit, 'date'].str[:7]
        m = dict(n_fit=n_fit, setup_s=setup_s, trees={}, rows_by_month=months_of.value_counts().sort_index().to_dict())
        log(f'{market}: {n_fit} training rows; setup {setup_s:.1f}s')
        # clustering + diagnostics (training sample only)
        t0 = time.perf_counter()
        months = profiles[(profiles.month >= cfg['split']['train_start'][:7]) &
                          (profiles.month < cfg['split']['test_start'][:7])]
        rows_train = ctx.rows.loc[fit, ['date', 'logmcap_lag1']]
        for k in ks:
            cm = ctx.cluster_model(k)
            mo = cm.assign_months(months)
            cid = np.asarray(clu.assign_rows(cm, ctx.lookup)).astype(str)
            clu.diagnostics(cm, ctx.fit_sample, mo, rows_train.assign(cluster_id=cid[fit]),
                            [cfg['seed'] + i for i in range(5)])
        m['cluster_diag_s'] = time.perf_counter() - t0
        # linear: seconds per row per grid point (scored on training rows only)
        lin = [x for x in models if x in LINEAR]
        if lin:
            t0 = time.perf_counter()
            n_hp = 0
            for x in lin:
                fit_daily(ctx, 'D1', None, x, grid(cfg, x), fit)
                n_hp += len(grid(cfg, x))
            m['linear_per_row_per_hp'] = (time.perf_counter() - t0) / (n_fit * n_hp)
        else:
            m['linear_per_row_per_hp'] = 0.0
        # trees: overhead + per-round rate per structure point (D2 at the largest K: all categorical columns)
        sub = np.zeros(len(fit), bool)
        sub[np.flatnonzero(fit)[:1000]] = True             # tiny scored subset of training rows
        for x in [t for t in models if t in TREES]:
            inputs = tree_inputs(ctx, 'D2', max(ks), x, sub)
            m['trees'][x] = {}
            seen = set()
            for hp in grid(cfg, x):
                key = structure_key(hp)
                if key in seen:
                    continue
                seen.add(key)
                hp05 = dict(hp, learning_rate=0.05) if 0.05 in cfg['trees']['learning_rate'] else hp
                ts = []
                for r in (r1, r2):
                    t0 = time.perf_counter()
                    fit_tree_point(ctx, inputs, x, hp05, n_trees=r)
                    ts.append(time.perf_counter() - t0)
                per_round = max((ts[1] - ts[0]) / (r2 - r1), 1e-9)
                overhead = max(ts[0] - per_round * r1, 0.0)
                m['trees'][x][key] = dict(per_round_per_row=per_round / n_fit, overhead_s=overhead,
                                          seconds=dict(zip(map(str, rounds), ts)))
                log(f'  {market} {x} {key}: {per_round * 1000:.1f} ms/round, overhead {overhead:.1f}s')
        cal['markets'][market] = m
        del ctx
    key = hashlib.sha256(repr(sorted(cal['markets'].items())).encode()).hexdigest()[:12]
    cal['id'] = key
    units = plan_units(cfg, cal)
    cal['projection'] = projection(cfg, cal, units)
    path = calibration_path(out_root, cfg, man)
    write_json(path, cal)
    p = cal['projection']
    log(f'calibration written to {path}')
    log(f'partial run: {len(units)} units; estimated wall time median ~{hms(p["partial_median_s"])}, '
        f'upper bound {hms(p["partial_upper_s"])}')
    for sched, v in p['anchors'].items():
        log(f'  for information only - {sched} selection anchors {v["anchors"]}: median ~{hms(v["median_s"])}, '
            f'upper {hms(v["upper_s"])} (budget {cfg["rolling_origin"]["budget_hours"]}h; the fallback is decided '
            'by the measured first-anchor time only)')
    return path


def projection(cfg, cal, units):
    """Partial-run total and (information only) the selection anchors scaled by inner-training rows."""
    up = sum(u.est_upper for u in units)
    med = sum(u.est_median for u in units)
    out = dict(partial_upper_s=up, partial_median_s=med, anchors={})
    ro = cfg.get('rolling_origin')
    if not ro:
        return out
    rows = {mk: m.get('rows_by_month', {}) for mk, m in cal['markets'].items()}
    for sched, anchors in [('semiannual', ro['anchors']), ('annual', ro['fallback_anchors'])]:
        u_tot = m_tot = 0.0
        for a in anchors:
            cut = _months_before(a, int(ro['inner_valid_months']))
            n_fit = {mk: sum(v for mo, v in r.items() if cfg['split']['train_start'][:7] <= mo < cut[:7])
                     for mk, r in rows.items()}
            us = plan_units(cfg, cal, n_fit)
            u_tot += sum(u.est_upper for u in us)
            m_tot += sum(u.est_median for u in us)
        out['anchors'][sched] = dict(anchors=anchors, upper_s=u_tot, median_s=m_tot)
    return out


def _h(a):
    return hashlib.sha256(np.ascontiguousarray(np.asarray(a, float)).tobytes()).hexdigest()


def repeat_check(config_path, data_dir=None, out_root=None, log=print):
    data_dir = Path(data_dir or ROOT / 'Data')
    fdir = feature_dir(data_dir)
    man = manifest(fdir)
    cfg = load_config(config_path, fdir / 'feature_dictionary.csv')
    out_root = Path(out_root or data_dir / 'experiments')
    res = dict(created=now(), config_hash=config_hash(cfg), feature_fingerprint=man['fingerprint'],
               versions=versions(), environment=environment(cfg), checks=[],
               note='each check: two identical fits on T with early stopping on V; only hashes are recorded')
    for market, ctx, _, _ in _contexts(cfg, fdir, man, log):
        score = (ctx.rows.period == 'valid').to_numpy()
        for x in [t for t in cfg['scope']['models'] if t in TREES]:
            hp = grid(cfg, x)[-1]                       # last grid point (largest learning rate: cheapest)
            inputs = tree_inputs(ctx, 'D2', max(int(k) for k in cfg['clustering']['k_candidates']), x, score,
                                 es_mask=score)
            runs = [fit_tree_point(ctx, inputs, x, hp) for _ in range(2)]
            with tempfile.TemporaryDirectory() as tmp:
                runs[0]['model'].save(f'{tmp}/m')
                reloaded = TreeModel.load(f'{tmp}/m').predict(inputs['x_score'])
            c = dict(market=market, model=x, experiment='D2', hp=hp,
                     pred_hash=[_h(r['pred']) for r in runs],
                     structure_hash=[r['model'].structure_hash() for r in runs],
                     reload_pred_hash=_h(reloaded))
            c['identical'] = (c['pred_hash'][0] == c['pred_hash'][1] and c['structure_hash'][0] == c['structure_hash'][1]
                              and c['reload_pred_hash'] == c['pred_hash'][0])
            res['checks'].append(c)
            log(f'{market} {x}: predictions {"identical" if c["pred_hash"][0] == c["pred_hash"][1] else "DIFFER"}, '
                f'tree structure {"identical" if c["structure_hash"][0] == c["structure_hash"][1] else "DIFFER"}, '
                f'save/reload {"identical" if c["reload_pred_hash"] == c["pred_hash"][0] else "DIFFER"}')
        del ctx
    res['all_identical'] = all(c['identical'] for c in res['checks'])
    path = out_root / 'determinism' / f'repeat_check_{res["config_hash"][:12]}_{man["fingerprint"][:12]}.json'
    write_json(path, res)
    log(f'all identical: {res["all_identical"]}; written to {path}')
    return res
