"""Annual-cycle representation and training-period seasonality diagnostics (design M11, 2026-12-01).

Annual position (known before the open of t; independent of the trading calendar):
    frac_t = (day_of_year(t) - 1) / days_in_year(year(t))      # 365 or 366
    yr_sin = sin(2 pi frac_t),  yr_cos = cos(2 pi frac_t)
Jan 1 is frac 0; Dec 31 is 364/365 (365/366 in a leap year), so the representation is continuous across the year
boundary (Dec 31 -> Jan 1 moves by 1/days_in_year of a turn, like any other day) and Feb 29 needs no special
case. Only XNYS sessions occur in the data, so weekends and holidays simply have no row; the position of a session
does not depend on how many sessions precede it in the year.

`diagnose` reads only rows with date < valid_start (training period T and earlier) and writes descriptive tables;
nothing here is used for selection. Dates masked upstream (verified index-rebalance closes and XNYS half days,
`mask_reason`) are not in the evaluation sample, so every seasonal statement covers ordinary sessions only.
"""
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd

ANNUAL = ['yr_sin', 'yr_cos']


def annual_position(dates):
    """frac in [0, 1) per ISO date string (calendar-day position in its own year, leap years handled)."""
    d = pd.to_datetime(pd.Series(np.asarray(dates)))
    days = np.where(d.dt.is_leap_year, 366, 365)
    return ((d.dt.dayofyear.to_numpy() - 1) / days).astype(float)


def add_annual(frame):
    """Adds yr_sin / yr_cos computed from frame.date (no other column is read)."""
    frac = annual_position(frame.date.to_numpy())
    frame['yr_sin'] = np.sin(2 * math.pi * frac)
    frame['yr_cos'] = np.cos(2 * math.pi * frac)
    return frame


# ---------------------------------------------------------------- training-period diagnostics

def _har_residual(rows, cfg):
    """In-sample HAR residual on the given rows (descriptive only; OLS on the fixed baseline columns)."""
    from .models import fit_linear
    from .preprocess import design_for
    design = design_for(cfg['baselines']['har'], rows.dtypes)
    design.fit(rows)
    x = design.transform(rows)
    est, _ = fit_linear('ols', {}, x, rows.y.to_numpy(float))
    return rows.y.to_numpy(float) - est.predict(x)


def _session_mean_se(frame, col):
    """Mean over rows, and a standard error from the per-session cross-sectional means (rows within a session are
    strongly correlated, so sessions, not rows, are the unit of repetition)."""
    per = frame.groupby('date')[col].mean()
    n = len(per)
    return float(frame[col].mean()), float(per.std(ddof=1) / math.sqrt(n)) if n > 1 else float('nan'), n


def diagnose(config_path, data_dir=None, out_dir=None, log=print):
    from .data import evaluation_sample, feature_dir, load_daily, manifest
    from .experiment import ROOT, git_state, load_config
    from .io import write_csv, write_json
    t0 = time.perf_counter()
    data_dir = Path(data_dir or ROOT / 'Data')
    fdir = feature_dir(data_dir)
    man = manifest(fdir)
    cfg = load_config(config_path, fdir / 'feature_dictionary.csv')
    end = cfg['split']['valid_start']                         # training period only; V and S are never read
    cols = list(dict.fromkeys(cfg['feature_sets']['core'] + cfg['sample']['core_required'] + cfg['baselines']['har']
                              + ['mask_reason']))
    out = Path(out_dir or data_dir / 'experiments' / 'seasonality' / man['fingerprint'][:12])
    my, rep, corr, excl, summ = [], [], [], [], {}
    for market in cfg['markets']:
        daily, _ = load_daily(fdir, market, end, cols)
        daily = daily[daily.market == market]
        m = daily[daily.date >= cfg['split']['train_start']]
        sess = m.groupby('date').mask_reason.first().fillna('').replace('', 'ordinary')
        e = sess.groupby([sess.index.str[:4], sess.index.str[5:7], sess.to_numpy()]).size().rename('sessions')
        excl += [dict(market=market, year=y, month=mo, session_type=t, sessions=int(n)) for (y, mo, t), n in e.items()]
        rows = evaluation_sample(daily, cfg)
        if set(rows.period) != {'train'} or rows.date.max() >= end:
            raise AssertionError('seasonality diagnostics must read training rows only')
        rows['dev_ma22'] = rows.y - rows.a_ma22
        rows['err_har'] = _har_residual(rows, cfg)
        rows['year'], rows['month'] = rows.date.str[:4], rows.date.str[5:7]
        for (yr, mo), g in rows.groupby(['year', 'month']):
            dm, dse, ns = _session_mean_se(g, 'dev_ma22')
            hm, hse, _ = _session_mean_se(g, 'err_har')
            my.append(dict(market=market, year=yr, month=mo, n_rows=len(g), n_securities=g.security_id.nunique(),
                           n_sessions=ns, mean_y=float(g.y.mean()), mean_dev_ma22=dm, se_dev_ma22=dse,
                           mean_err_har=hm, se_err_har=hse))
        t = pd.DataFrame([r for r in my if r['market'] == market])
        for mo, g in t.groupby('month'):
            v = g.mean_err_har.to_numpy()
            rep.append(dict(market=market, month=mo, n_years=len(g), years='|'.join(g.year),
                            mean_err_har=float(v.mean()), min_err_har=float(v.min()), max_err_har=float(v.max()),
                            sd_between_years=float(v.std(ddof=1)) if len(v) > 1 else float('nan'),
                            same_sign_all_years=bool(len(v) > 1 and (np.all(v > 0) or np.all(v < 0))),
                            mean_dev_ma22=float(g.mean_dev_ma22.mean())))
        piv = t.pivot(index='month', columns='year', values='mean_err_har')
        years = list(piv.columns)
        for i, a in enumerate(years):
            for b in years[i + 1:]:
                both = piv[[a, b]].dropna()
                corr.append(dict(market=market, year_a=a, year_b=b, n_months=len(both),
                                 corr_monthly_err_har=float(both[a].corr(both[b])) if len(both) > 2 else float('nan')))
        # share of session-level variation in the HAR residual explained by calendar month vs. by year-month
        per = rows.groupby('date').err_har.mean().rename('e').reset_index()
        per['month'], per['ym'] = per.date.str[5:7], per.date.str[:7]
        sst = float(((per.e - per.e.mean()) ** 2).sum())
        r2 = {k: 1 - float(((per.e - per.groupby(k).e.transform('mean')) ** 2).sum()) / sst for k in ['month', 'ym']}
        # out-of-year check: month means of the other years predict this year's session means
        oos = []
        for yr in sorted(per.date.str[:4].unique()):
            here = per.date.str[:4] == yr
            mm = per[~here].groupby('month').e.mean()
            pred = per.loc[here, 'month'].map(mm)
            ok = pred.notna().to_numpy()
            if ok.sum() > 1:
                e_here = per.loc[here, 'e'].to_numpy()[ok]
                oos.append(dict(held_out_year=yr, sessions=int(ok.sum()),
                                sse_month_means=float(((e_here - pred.to_numpy()[ok]) ** 2).sum()),
                                sse_zero=float((e_here ** 2).sum())))
        summ[market] = dict(train_rows=len(rows), sessions=int(per.shape[0]),
                            months_with_3_years=int((pd.DataFrame(rep).query('market == @market').n_years >= 3).sum()),
                            r2_session_err_har_by_calendar_month=r2['month'], r2_session_err_har_by_year_month=r2['ym'],
                            leave_one_year_out=oos)
        log(f'  {market}: {len(rows)} training rows, {per.shape[0]} sessions')
    write_csv(out / 'month_year.csv', pd.DataFrame(my))
    write_csv(out / 'month_repeat.csv', pd.DataFrame(rep))
    write_csv(out / 'year_pair_correlation.csv', pd.DataFrame(corr))
    write_csv(out / 'excluded_sessions.csv', pd.DataFrame(excl))
    write_json(out / 'summary.json', dict(
        scope='training period only: evaluation-sample rows with train_start <= date < valid_start; V and S not read',
        window=[cfg['split']['train_start'], end], feature_fingerprint=man['fingerprint'], git=git_state(),
        definitions=dict(dev_ma22='y - a_ma22 (log closing-cross volume relative to its own 22-session mean)',
                         err_har='in-sample residual of the HAR baseline fitted on the same training rows '
                                 '(descriptive; HAR has dow and month_end/quarter_end/opex but no annual term)',
                         se='standard deviation of per-session cross-sectional means / sqrt(sessions)'),
        excluded='verified index-rebalance closes (S&P quarterly, Nasdaq-100 annual, Russell reconstitution, MSCI '
                 'review) and XNYS half days are masked upstream and absent from the sample; statements cover '
                 'ordinary sessions only',
        markets=summ, seconds=time.perf_counter() - t0))
    log(f'seasonality diagnostics -> {out}')
    return out


def publish_diagnostics(out_dir, results_root=None, log=print):
    """Copy the month-level summary tables (no row-level data) to results/seasonality-train-<fp>/."""
    import shutil
    from .experiment import ROOT
    out_dir = Path(out_dir)
    dest = Path(results_root or ROOT / 'results') / f'seasonality-train-{out_dir.name}'
    dest.mkdir(parents=True, exist_ok=True)
    for f in ['summary.json', 'month_year.csv', 'month_repeat.csv', 'year_pair_correlation.csv',
              'excluded_sessions.csv']:
        shutil.copy2(out_dir / f, dest / f)
    (dest / 'README.md').write_text(
        '# Training-period seasonality diagnostics (design M11.2)\n\n'
        'Descriptive tables computed on evaluation-sample rows with 2022-04-01 <= date < 2025-01-01 only; the '
        'validation and test periods were not read. Used to motivate the annual-cycle experiment D1Y, which was '
        'proposed after partial validation results had been viewed (not a pre-registered hypothesis). Nothing here '
        'enters any selection.\n\n'
        '- `month_year.csv`: market x year x month: rows, securities, sessions, mean y, mean y - a_ma22, mean '
        'in-sample HAR residual, session-clustered standard errors.\n'
        '- `month_repeat.csv`: per calendar month, the HAR residual across years (Jan-Mar: 2 years; Apr-Dec: 3).\n'
        '- `year_pair_correlation.csv`: correlation of monthly HAR-residual profiles between years.\n'
        '- `summary.json`: share of session-level HAR-residual variance explained by calendar month and by '
        'year-month; leave-one-year-out squared-error reduction from other years\' month means.\n'
        '- `excluded_sessions.csv`: sessions by type; index-rebalance closes (event_day) and XNYS half days are '
        'masked upstream and absent from every evaluation sample, so seasonal statements cover ordinary sessions '
        'only.\n')
    log(f'published -> {dest}')
    return dest
