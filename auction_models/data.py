"""Feature-table access, evaluation samples, sample hashes and time splits.

Date-restricted reading (design M10): daily features are stored as `daily/<market>/<year>.parquet`.
Files whose first possible date is on or after `end` are never opened; every other file is read with the
pyarrow row filter `date < end`, so rows on or after `end` are dropped before a pandas frame exists. A file
straddling `end` is still physically read by pyarrow. Profiles are one file, filtered with `month < month(end)`.
After reading, `max(date) < end` is asserted.
"""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

KEYS = ['security_id', 'date']
META = ['security_id', 'date', 'market', 'interval_id', 'y', 'research_included_pit', 'core_required_complete']
PROFILE_META = ['security_id', 'month', 'market', 'interval_id', 'profile_status']


def feature_dir(data_dir):
    pointer = Path(data_dir) / 'features' / 'current'
    if not pointer.exists():
        raise FileNotFoundError(f'{pointer} does not exist; build features first')
    return pointer.resolve()


def manifest(fdir):
    return json.loads((Path(fdir) / 'manifest.json').read_text())


def load_daily(fdir, market, end, columns):
    """Daily rows of one market with date < end; returns (frame, read_log)."""
    cols = list(dict.fromkeys(META + list(columns)))
    frames, log = [], []
    for path in sorted((Path(fdir) / 'daily' / market).glob('*.parquet')):
        rel = str(path.relative_to(fdir))
        if f'{path.stem}-01-01' >= end:
            log.append(dict(file=rel, opened=False, rows_kept=0, method='not opened (starts on/after end)'))
            continue
        table = pq.read_table(path, columns=cols, filters=[('date', '<', end)])
        frames.append(table.to_pandas())
        log.append(dict(file=rel, opened=True, rows_kept=table.num_rows, method=f"pyarrow filter date < {end}"))
    df = pd.concat(frames, ignore_index=True).sort_values(KEYS, kind='mergesort').reset_index(drop=True)
    if len(df) and df.date.max() >= end:
        raise AssertionError('rows on or after the end date were loaded')
    return df, log


def load_profiles(fdir, end, columns):
    end_month = end[:7]
    cols = list(dict.fromkeys(PROFILE_META + list(columns)))
    path = Path(fdir) / 'profiles' / 'profiles.parquet'
    table = pq.read_table(path, columns=cols, filters=[('month', '<', end_month)])
    df = table.to_pandas().sort_values(['security_id', 'month'], kind='mergesort').reset_index(drop=True)
    if len(df) and df.month.max() >= end_month:
        raise AssertionError('profiles on or after the end month were loaded')
    log = dict(file=str(path.relative_to(fdir)), opened=True, rows_kept=table.num_rows,
               method=f'pyarrow filter month < {end_month}')
    return df, log


def periods(dates, split):
    """'train' / 'valid' / 'test' / '' (before train_start) for ISO date strings."""
    d = np.asarray(dates)
    out = np.full(len(d), '', dtype=object)
    out[(d >= split['train_start']) & (d < split['valid_start'])] = 'train'
    out[(d >= split['valid_start']) & (d < split['test_start'])] = 'valid'
    out[d >= split['test_start']] = 'test'
    return out


def evaluation_sample(df, cfg):
    """Daily evaluation sample: research_included_pit, core_required non-missing, date in a split period."""
    req = cfg['sample']['core_required']
    mask = df[cfg['sample']['inclusion']].to_numpy(bool) & df[req].notna().all(axis=1).to_numpy()
    per = periods(df.date.to_numpy(), cfg['split'])
    mask &= per != ''
    out = df.loc[mask].copy()
    out['period'] = per[mask]
    if out.y.isna().any():
        raise ValueError('evaluation sample rows without a target')
    return out.reset_index(drop=True)


def sample_hash(df):
    """sha256 over sorted (security_id, date)."""
    keys = df[KEYS].sort_values(KEYS, kind='mergesort')
    text = '\n'.join((keys.security_id + '|' + keys.date).tolist())
    return hashlib.sha256(text.encode()).hexdigest()


INTRADAY_COLS = ['security_id', 'date', 'checkpoint', 'market', 'C_b', 'mu_b', 'q_b']


def load_intraday(fdir, market, checkpoint, start, end):
    """Intraday rows of one market and one checkpoint with start <= date < end (same read rule as `load_daily`:
    partitions starting on/after `end` are not opened, the others are row-filtered by pyarrow before pandas).

    Only the row's own checkpoint is read, so a g_b input never sees volume after its checkpoint (C_b, q_b of later
    checkpoints are other rows of the table)."""
    frames, log = [], []
    for path in sorted((Path(fdir) / 'intraday' / market).glob('*.parquet')):
        rel = str(path.relative_to(fdir))
        if f'{path.stem}-01-01' >= end or f'{path.stem}-12-31' < start:
            log.append(dict(file=rel, opened=False, rows_kept=0, method='not opened (outside [start, end))'))
            continue
        table = pq.read_table(path, columns=INTRADAY_COLS, filters=[('date', '>=', start), ('date', '<', end),
                                                                    ('checkpoint', '==', checkpoint)])
        frames.append(table.to_pandas())
        log.append(dict(file=rel, opened=True, rows_kept=table.num_rows,
                        method=f'pyarrow filter {start} <= date < {end}, checkpoint == {checkpoint}'))
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=INTRADAY_COLS)
    df = df.sort_values(KEYS, kind='mergesort').reset_index(drop=True)
    if len(df) and (df.date.max() >= end or df.date.min() < start or (df.checkpoint != checkpoint).any()):
        raise AssertionError('intraday rows outside the requested window or checkpoint were loaded')
    if df.duplicated(KEYS).any():
        raise AssertionError('duplicate (security_id, date) intraday rows for one checkpoint')
    return df, log
