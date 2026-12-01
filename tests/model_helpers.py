"""Synthetic published feature version (daily partitions, profiles, dictionary, manifest) for auction_models tests."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from auction_features.dictionary import feature_dictionary

DATES = [d.strftime('%Y-%m-%d') for d in pd.bdate_range('2022-01-03', '2026-02-27')]
TRANSFER = 'T00000:01'      # NYSE -> NASDAQ on TRANSFER_DATE (mid-month)
TRANSFER_DATE = '2024-06-17'
LATE = 'L00000:01'          # listed from LATE_DATE; profile insufficient for its first months
LATE_DATE = '2024-03-01'


def _securities(n):
    out = []
    for m in ['NYSE', 'NASDAQ']:
        for i in range(n):
            out.append((f'{m[:2]}{i:04d}:01', m))
    return out


CHECKPOINTS = ['10:00', '12:00', '14:00', '15:00', '15:30', '15:50']


def build(root, n=25, seed=0, perturb_from=None, intraday=False, perturb_after_checkpoint=None):
    """Write a synthetic feature version under root/features/current; returns that path.

    perturb_from: ISO date; all daily rows and profiles from that date/month on get different random values,
    so results that must not depend on them can be compared.
    """
    rng = np.random.default_rng(seed)
    prng = np.random.default_rng(seed + 999)
    rows, prof = [], []
    secs = _securities(n) + [(TRANSFER, 'NYSE'), (LATE, 'NASDAQ')]
    months = sorted({d[:7] for d in DATES})
    first_session = {m: min(d for d in DATES if d[:7] == m) for m in months}
    for j, (sid, home) in enumerate(secs):
        lshare = rng.normal(-3, 1)
        devstd = abs(rng.normal(0.4, 0.15)) + 0.05
        level = rng.normal(10, 1.5) + (1.0 if home == 'NASDAQ' else 0.0)
        for d in DATES:
            if sid == LATE and d < LATE_DATE:
                continue
            market, interval = home, 1
            if sid == TRANSFER and d >= TRANSFER_DATE:
                market, interval = 'NASDAQ', 2
            r = rng
            a_ma22 = level + r.normal(0, 0.3)
            a_last = a_ma22 + r.normal(0, 0.4)
            dt = pd.Timestamp(d)
            rows.append(dict(
                security_id=sid, date=d, market=market, interval_id=interval,
                y=0.5 * a_ma22 + 0.4 * a_last + 0.3 * lshare / 3 + r.normal(0, devstd) + 0.5,
                research_included_pit=bool(r.random() > 0.02), core_required_complete=True,
                a_last=a_last, a_last_age=float(r.integers(1, 3)), a_ma5=a_ma22 + r.normal(0, 0.2), a_ma22=a_ma22,
                d_last=a_last + 3 + r.normal(0, 0.2), d_last_age=1.0, d_ma22=a_ma22 + 3 + r.normal(0, 0.1),
                logmcap_lag1=level + 10 + r.normal(0, 0.05), dow=dt.dayofweek,
                month_end=bool((dt + pd.offsets.BDay(1)).month != dt.month),
                quarter_end=bool((dt + pd.offsets.BDay(1)).month != dt.month and dt.month % 3 == 0),
                opex=bool(dt.dayofweek == 4 and 15 <= dt.day <= 21), extra_unlisted=r.normal()))
        for i, m in enumerate(months):
            r = rng
            start = '2022-01' if sid != LATE else LATE_DATE[:7]
            if m < start:
                continue
            market, interval = home, 1
            if sid == TRANSFER and first_session[m] >= TRANSFER_DATE:
                market, interval = 'NASDAQ', 2
            age = months.index(m) - months.index(start)
            status = 'ok' if age >= 4 else 'insufficient_history'
            if sid == TRANSFER and TRANSFER_DATE[:7] < m <= '2024-09':
                status = 'insufficient_history'
            ok = status == 'ok'
            prof.append(dict(security_id=sid, month=m, m_date=first_session[m], market=market, interval_id=interval,
                             pf_lshare=lshare + r.normal(0, 0.05) if ok else np.nan,
                             pf_dev_std=devstd + r.normal(0, 0.01) if ok else np.nan,
                             pf_dev_ac1=r.normal(0.1, 0.05) if ok else np.nan,
                             pf_dollar_auc=r.normal(15, 1) if ok else np.nan, profile_status=status))
    daily = pd.DataFrame(rows)
    # a few rows outside the evaluation sample through missing required features
    miss = rng.random(len(daily)) < 0.01
    daily.loc[miss, 'a_ma5'] = np.nan
    daily.loc[miss, 'core_required_complete'] = False
    profiles = pd.DataFrame(prof)
    if perturb_from:
        late = (daily.date >= perturb_from).to_numpy()
        for c in ['y', 'a_last', 'a_ma5', 'a_ma22', 'd_last', 'd_ma22', 'logmcap_lag1', 'extra_unlisted']:
            daily.loc[late, c] = prng.normal(5, 3, late.sum())
        late = (profiles.month >= perturb_from[:7]).to_numpy()
        for c in ['pf_lshare', 'pf_dev_std', 'pf_dev_ac1']:
            profiles.loc[late, c] = np.abs(prng.normal(1, 2, late.sum()))
    vdir = Path(root) / 'features' / '.versions' / 'synthetic'
    if intraday:
        _write_intraday(vdir, daily, seed, perturb_from, perturb_after_checkpoint)
    for (m, yr), g in daily.groupby([daily.market, daily.date.str[:4]]):
        p = vdir / 'daily' / m / f'{yr}.parquet'
        p.parent.mkdir(parents=True, exist_ok=True)
        g.sort_values(['security_id', 'date']).to_parquet(p, index=False)
    (vdir / 'profiles').mkdir(parents=True, exist_ok=True)
    profiles.to_parquet(vdir / 'profiles' / 'profiles.parquet', index=False)
    feature_dictionary().to_csv(vdir / 'feature_dictionary.csv', index=False)
    (vdir / 'manifest.json').write_text(json.dumps(dict(
        feature_version='features-v2', fingerprint='synthetic' + str(seed),
        config=dict(profile=dict(window=126, min_obs=60)))))
    cur = Path(root) / 'features' / 'current'
    cur.symlink_to(Path('.versions') / 'synthetic', target_is_directory=True)
    return cur


def _write_intraday(vdir, daily, seed, perturb_from=None, perturb_after_checkpoint=None):
    """One row per (security, date, checkpoint): q_b carries part of the day's surprise y - a_ma22, more at later
    checkpoints. perturb_after_checkpoint: rows of later checkpoints get unrelated values (availability tests)."""
    rng = np.random.default_rng(seed + 7)
    prng = np.random.default_rng(seed + 77)
    parts = []
    surprise = (daily.y - daily.a_ma22 - 0.5).to_numpy()
    for i, b in enumerate(CHECKPOINTS):
        w = (i + 1) / len(CHECKPOINTS)
        q = w * surprise + rng.normal(0, 0.3 * (1 - w) + 0.05, len(daily))
        mu = daily.a_ma22.to_numpy() + np.log(w)
        f = pd.DataFrame(dict(security_id=daily.security_id, date=daily.date, checkpoint=b, market=daily.market,
                              mu_b=mu, q_b=q))
        f['C_b'] = np.expm1(f.mu_b + f.q_b)
        miss = rng.random(len(f)) < 0.01
        f.loc[miss, ['q_b', 'C_b']] = np.nan
        if perturb_from:
            late = (f.date >= perturb_from).to_numpy()
            f.loc[late, 'q_b'] = prng.normal(3, 2, late.sum())
        if perturb_after_checkpoint and b > perturb_after_checkpoint:
            f['q_b'] = prng.normal(-2, 4, len(f))
            f['C_b'] = np.expm1(f.mu_b + f.q_b.clip(-5, 5))
        parts.append(f)
    intr = pd.concat(parts, ignore_index=True)
    for (m, yr), g in intr.groupby([intr.market, intr.date.str[:4]]):
        p = vdir / 'intraday' / m / f'{yr}.parquet'
        p.parent.mkdir(parents=True, exist_ok=True)
        g.sort_values(['security_id', 'date', 'checkpoint'])[['security_id', 'date', 'checkpoint', 'market', 'C_b',
                                                              'mu_b', 'q_b']].to_parquet(p, index=False)
