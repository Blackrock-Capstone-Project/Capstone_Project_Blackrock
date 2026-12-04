"""Post-run, pre-test diagnostics. Never mutates a frozen run or reads test-period rows."""
from pathlib import Path

import numpy as np
import pandas as pd

from auction_data.trading_calendar import sessions
from .data import feature_dir, load_daily, load_profiles, manifest, sample_hash
from .full import verify_frozen
from .experiment import sha256_file
from .io import read_json, write_csv, write_json
from .models import TreeModel
from .partial import daily_columns
from .pipeline import MarketContext
from .preprocess import tree_design_for
from . import cluster as clu

PROFILE_COLUMNS = ['pf_lshare', 'pf_dev_std', 'pf_dev_ac1']


def compare_reproduction(original, repeated):
    """Verify both freezes and compare bytes; isolate only documented run-timing fields."""
    original, repeated = Path(original), Path(repeated)
    a, b = verify_frozen(original), verify_frozen(repeated)
    ra, rb = read_json(original / 'run.json'), read_json(repeated / 'run.json')
    for field in ['run_id', 'feature_fingerprint', 'versions', 'environment']:
        if ra[field] != rb[field]:
            raise ValueError(f'reproduction environment or identity mismatch: {field}')
    if ra['git']['commit'] != rb['git']['commit'] or rb['git']['dirty']:
        raise ValueError('reproduction git identity or cleanliness mismatch')
    names_a, names_b = set(a['files']), set(b['files'])
    exact, timing_only, different = [], [], []
    for name in sorted(names_a & names_b):
        if sha256_file(original / name) == sha256_file(repeated / name):
            exact.append(name)
            continue
        if name.startswith('selection/') and name.endswith('.json'):
            x, y = read_json(original / name), read_json(repeated / name)
            if name == 'selection/schedule.json':
                for data in (x, y):
                    for key in ('T1_s', 'projected_s', 'decided_at'):
                        data.pop(key, None)
            else:
                for data in (x, y):
                    for record in data.values():
                        record.pop('seconds', None)
            if x == y:
                timing_only.append(name)
                continue
        different.append(name)
    return dict(run_id=ra['run_id'], original_git=ra['git'], repeat_git=rb['git'],
                feature_fingerprint=ra['feature_fingerprint'], versions=ra['versions'],
                environment=ra['environment'], original_frozen_files=len(names_a),
                repeat_frozen_files=len(names_b), missing_in_repeat=sorted(names_a-names_b),
                added_in_repeat=sorted(names_b-names_a), exact_byte_matches=exact,
                timing_metadata_only=timing_only, substantive_or_unclassified_differences=different,
                timing_fields_excluded_for_json_comparison=['selection/*: market.seconds',
                    'selection/schedule.json: T1_s, projected_s, decided_at'])


def final_importance(run_dir):
    """Importance from each saved final model; verify hashes before reading."""
    run_dir = Path(run_dir)
    verify_frozen(run_dir)
    final = read_json(run_dir / 'final' / 'final.json')
    rows = []
    for market, info in final.items():
        for sid, spec in info['specs'].items():
            model = TreeModel.load(run_dir / 'final' / market / sid)
            if model.num_trees() != spec['best_n_trees']:
                raise ValueError(f'{market} {sid}: tree count differs from frozen specification')
            imp = model.importance(spec['columns'])
            total = sum(imp['values'].values())
            for feature, value in imp['values'].items():
                rows.append(dict(run_id=run_dir.name, market=market, experiment=spec['experiment'],
                                 K=spec['K'], model=spec['model'], model_id=sid,
                                 c_final=(sid == info['c_final']), feature=feature,
                                 importance_type=imp['type'], importance=value,
                                 share=value / total if total else 0.0))
    return pd.DataFrame(rows)


def profile_retest(profiles, session_dates, start, end, window=126):
    """Cross-sectional correlations for the first later month with disjoint session windows.

    Both month-start profiles must be in [start, end); only matched market/continuous interval,
    valid profiles are retained. Session-window non-overlap does not imply independence: some
    profile inputs themselves use earlier rolling histories.
    """
    if profiles.duplicated(['security_id', 'month']).any():
        raise ValueError('duplicate security-month profile')
    p = profiles[(profiles.month >= start[:7]) & (profiles.month < end[:7]) &
                 (profiles.profile_status == 'ok')].copy()
    months = sorted(p.month.unique())
    dates = pd.DatetimeIndex(session_dates)
    first = {m: dates[dates >= pd.Timestamp(m + '-01')][0] for m in months}
    positions = {m: dates.get_loc(day) for m, day in first.items()}
    pairs = []
    for i, month in enumerate(months):
        later = next((m for m in months[i + 1:] if positions[m] - positions[month] >= window), None)
        if later is not None:
            pairs.append((month, later, positions[later] - positions[month]))
    results = []
    for earlier, later, lag in pairs:
        a, b = p[p.month == earlier], p[p.month == later]
        joined = a.merge(b, on=['security_id', 'market', 'interval_id'], suffixes=('_a', '_b'),
                         validate='one_to_one')
        for market, group in joined.groupby('market'):
            for col in PROFILE_COLUMNS:
                x, y = group[col + '_a'], group[col + '_b']
                ok = np.isfinite(x) & np.isfinite(y)
                n = int(ok.sum())
                corr = float(x[ok].corr(y[ok])) if n >= 3 and x[ok].nunique() > 1 and y[ok].nunique() > 1 else np.nan
                results.append(dict(market=market, month=earlier, later_month=later, session_lag=lag,
                                    profile=col, n_pairs=n, correlation=corr))
    return pd.DataFrame(results)


def catboost_shap(run_dir, data_dir, n_sample=128, seed=20261202, log=print):
    """Mean absolute SHAP on a fixed pre-test sample; final saved CatBoost models only."""
    from catboost import Pool

    run_dir = Path(run_dir)
    verify_frozen(run_dir)
    run = read_json(run_dir / 'run.json')
    fdir = feature_dir(data_dir)
    if manifest(fdir)['fingerprint'] != run['feature_fingerprint']:
        raise ValueError('feature fingerprint differs from frozen run')
    cfg = read_json(run_dir / 'config_resolved.json')['daily']
    end = cfg['split']['test_start']
    profiles, _ = load_profiles(fdir, end, cfg['clustering']['profiles'])
    final = read_json(run_dir / 'final' / 'final.json')
    out = []
    for market, info in final.items():
        daily, _ = load_daily(fdir, market, end, daily_columns(cfg))
        ctx = MarketContext(cfg, daily, profiles, market, cfg['split']['train_start'], end, {})
        sample = np.flatnonzero(ctx.fit_rows)
        sample = np.sort(np.random.default_rng(seed).choice(sample, min(n_sample, len(sample)), replace=False))
        shash = sample_hash(ctx.rows.iloc[sample])
        for sid, spec in info['specs'].items():
            if spec['model'] != 'catboost':
                continue
            frame = ctx.rows.iloc[sample].copy()
            levels = None
            if spec['K'] is not None:
                k = int(spec['K'])
                frame['cluster_id'] = np.asarray(ctx.with_clusters(k)[0])[sample].astype(str)
                levels = clu.levels(k)
            design = tree_design_for(spec['columns'], frame.dtypes, levels, cfg['trees']['dow_levels'],
                                     nan_ok=ctx.cols)
            x = design.frame(frame, 'catboost')
            model = TreeModel.load(run_dir / 'final' / market / sid)
            values = model.est.get_feature_importance(Pool(x, cat_features=model.cat_features),
                                                      type='ShapValues', thread_count=2)[:, :-1]
            for j, name in enumerate(spec['columns']):
                out.append(dict(run_id=run_dir.name, market=market, model_id=sid,
                                experiment=spec['experiment'], K=spec['K'], feature=name,
                                n=len(sample), sample_hash=shash, mean_abs_shap=float(np.abs(values[:, j]).mean()),
                                mean_shap=float(values[:, j].mean())))
            log(f'SHAP {market} {sid} complete')
        del daily, ctx
    return pd.DataFrame(out)


def partial_validation_increments(run_dir, partial_dir):
    """Compare saved partial-run V group summaries after matching the official anchor's specs and sample."""
    run_dir, partial_dir = Path(run_dir), Path(partial_dir)
    cfg = read_json(run_dir / 'config_resolved.json')['daily']
    official = read_json(run_dir / 'selection' / (cfg['split']['test_start'] + '.json'))
    groups = pd.read_csv(partial_dir / 'groups.csv')
    metrics = pd.read_csv(partial_dir / 'metrics.csv')
    family = cfg['family']['selection'][0]
    result = []
    for market, record in official.items():
        sel = record['selection']['best_hyperparameters']
        for spec in sel:
            if spec['model'] != family or spec['experiment'] not in ('D1', 'D2', 'D3'):
                continue
            matches = metrics[(metrics.market == market) & (metrics.model == family) &
                              (metrics.experiment == spec['experiment'])]
            matches = matches[matches.K.isna() if spec['K'] is None else matches.K.eq(spec['K'])]
            if (len(matches) != 1 or matches.iloc[0].hp_id != spec['hp_id'] or
                    matches.iloc[0].sample_hash != record['sample_hash_valid']):
                raise ValueError(f'{market}: partial best spec or validation sample differs: {spec}')
        sub = groups[(groups.market == market) & (groups.model == family)]
        base = sub[sub.experiment == 'D1'].set_index(['group_type', 'group'])
        ma = groups[(groups.market == market) & (groups.model == 'ma22')].set_index(['group_type', 'group'])
        for _, row in sub[sub.experiment.isin(['D2', 'D3'])].iterrows():
            key = row.group_type, row.group
            ref, benchmark = base.loc[key], ma.loc[key]
            if row.n != ref.n or row.n != benchmark.n:
                raise ValueError(f'{market}: group sizes differ for {key}')
            result.append(dict(market=market, model=family, experiment=row.experiment, K=row.K,
                               group_type=row.group_type, group=row.group, n=int(row.n),
                               sample_hash_valid=record['sample_hash_valid'], rmse=row.rmse,
                               rmse_D1=ref.rmse, delta_rmse=row.rmse-ref.rmse,
                               mae=row.mae, mae_D1=ref.mae, delta_mae=row.mae-ref.mae,
                               delta_r2_oos=(ref.rmse**2-row.rmse**2)/benchmark.rmse**2
                               if benchmark.rmse else np.nan))
    return pd.DataFrame(result)


def write_supplement(run_dir, data_dir, out_dir):
    run_dir, out_dir = Path(run_dir), Path(out_dir)
    run = read_json(run_dir / 'run.json')
    fdir = feature_dir(data_dir)
    if manifest(fdir)['fingerprint'] != run['feature_fingerprint']:
        raise ValueError('feature fingerprint differs from frozen run')
    cfg = read_json(run_dir / 'config_resolved.json')['daily']
    start, end = cfg['split']['train_start'], cfg['split']['valid_start']
    profiles, log = load_profiles(fdir, end, PROFILE_COLUMNS)
    # Calendar extends past the last candidate month, and does not read feature rows.
    dates = sessions(start, end)
    retest = profile_retest(profiles, dates, start, end)
    importance = final_importance(run_dir)
    if out_dir.exists():
        raise FileExistsError(out_dir)
    out_dir.mkdir(parents=True)
    write_csv(out_dir / 'final_tree_importance.csv', importance)
    write_csv(out_dir / 'profile_retest_by_month.csv', retest)
    summary = retest.groupby(['market', 'profile'], as_index=False).agg(
        month_pairs=('correlation', 'count'), median_correlation=('correlation', 'median'),
        min_correlation=('correlation', 'min'), max_correlation=('correlation', 'max'),
        total_security_month_pairs=('n_pairs', 'sum'))
    write_csv(out_dir / 'profile_retest_summary.csv', summary)
    write_json(out_dir / 'provenance.json', dict(run_id=run_dir.name, feature_fingerprint=run['feature_fingerprint'],
        profile_period=[start, end], profile_read_log=log, test_period_read=False,
        retest_method='first subsequent month >=126 XNYS sessions later; matched security, market and interval; '
                      'cross-sectional Pearson correlations; status ok at both dates',
        caveat='126-session profile windows are disjoint, but derived profile inputs can use earlier rolling history; '
               'overlapping month-pairs and repeated securities are not independent.'))
    return summary


def main():
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    supp = sub.add_parser('supplement', help='write pre-test final-model and profile diagnostics')
    supp.add_argument('run_dir')
    supp.add_argument('out_dir', help='new output directory; never overwrites an existing directory')
    supp.add_argument('--data-dir', default='Data')
    supp.add_argument('--partial', help='published tree partial run for official-anchor validation groups')
    supp.add_argument('--catboost-shap', action='store_true', help='also compute sample-based CatBoost SHAP')
    comp = sub.add_parser('compare', help='compare two frozen runs with the same identity')
    comp.add_argument('original')
    comp.add_argument('repeat')
    comp.add_argument('--output', required=True)
    args = parser.parse_args()
    if args.command == 'supplement':
        write_supplement(args.run_dir, args.data_dir, args.out_dir)
        if args.partial:
            write_csv(Path(args.out_dir) / 'official_anchor_valid_group_increments.csv',
                      partial_validation_increments(args.run_dir, args.partial))
        if args.catboost_shap:
            write_csv(Path(args.out_dir) / 'final_catboost_shap.csv', catboost_shap(args.run_dir, args.data_dir))
        print(f'diagnostics -> {args.out_dir}')
    else:
        result = compare_reproduction(args.original, args.repeat)
        output = Path(args.output)
        if output.exists():
            raise FileExistsError(output)
        write_json(output, result)
        print(json.dumps({k: len(result[k]) for k in ('exact_byte_matches', 'timing_metadata_only',
                                                      'substantive_or_unclassified_differences',
                                                      'missing_in_repeat', 'added_in_repeat')}))


if __name__ == '__main__':
    main()
