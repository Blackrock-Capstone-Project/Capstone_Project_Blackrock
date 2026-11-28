"""Runtime plan, timing calibration and progress (design M7c).

Monitoring only: nothing here takes part in any selection, grid or schedule decision (the annual fallback is
decided by the measured first-anchor time T1 alone, design M6). Console lines and progress.jsonl carry unit
identifiers, counts and timings only - never validation/test metrics and never quantities decided by the
validation rows (best_n_trees, n_rounds_run, stop_reason, selected hyperparameters). A unit's wall time
indirectly reflects how many rounds it ran; that weak information is accepted and never used for decisions.

Cost model per unit (seconds):
- tree grid point: overhead + per_round_per_row * n_fit_rows * rounds, with rounds = max_rounds (upper bound) or
  estimate_median_fraction * max_rounds (median guess); overhead and per-round rate are calibrated per library x
  structure point on training rows (fixed rounds, no eval set, no validation metric computed);
- linear (experiment, K, model) call: per_row_per_hp * n_fit_rows * number of grid points;
- market setup (load, context, clustering diagnostics): measured once in calibration.
Remaining time = remaining units' median estimates x a correction factor per family (measured / estimated on the
units already finished; overall factor until a family has finished units).
"""
import hashlib
import json
import pickle
import time
from datetime import datetime
from pathlib import Path

from .io import clean

FAMILY = {'ols': 'linear', 'ridge': 'linear', 'lasso': 'linear', 'lgbm': 'lgbm', 'xgb': 'xgb',
          'catboost': 'catboost'}


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def hms(seconds):
    s = int(round(max(seconds, 0)))
    return f'{s // 3600}h{s % 3600 // 60:02d}m{s % 60:02d}s' if s >= 3600 else f'{s // 60}m{s % 60:02d}s'


def structure_key(hp):
    return ','.join(f'{k}={hp[k]}' for k in sorted(hp) if k != 'learning_rate')


class Unit:
    def __init__(self, uid, family, market, est_upper, est_median):
        self.id, self.family, self.market = uid, family, market
        self.est_upper, self.est_median = float(est_upper), float(est_median)

    def to_dict(self):
        return dict(id=self.id, family=self.family, market=self.market, est_upper_s=self.est_upper,
                    est_median_s=self.est_median)


def unit_cost(cal, market, family, n_rows, hp=None, n_hp=1, rounds=None):
    """(upper, median) seconds for one unit from a calibration record; (0, 0) when uncalibrated."""
    m = cal.get('markets', {}).get(market) if cal else None
    if not m:
        return 0.0, 0.0
    if family == 'linear':
        s = m['linear_per_row_per_hp'] * n_rows * n_hp
        return s, s
    rec = m['trees'][family][structure_key(hp)]
    upper, median = rounds
    per = rec['per_round_per_row'] * n_rows
    return rec['overhead_s'] + per * upper, rec['overhead_s'] + per * median


class Progress:
    """Appends one line per finished unit to progress.jsonl and prints counts, elapsed and remaining time."""

    def __init__(self, units, path, log=print, clock=time.perf_counter):
        self.units = {u.id: u for u in units}
        self.order = [u.id for u in units]
        if len(self.units) != len(self.order):
            raise ValueError('duplicate unit ids in the plan')
        self.path, self.log, self.clock = Path(path), log, clock
        self.done_ids, self.actual = [], {}
        self.t0 = None

    @property
    def total(self):
        return len(self.order)

    def start(self, header=''):
        self.t0 = self.clock()
        up = sum(u.est_upper for u in self.units.values())
        med = sum(u.est_median for u in self.units.values())
        self.log(f'{header}plan: {self.total} units; estimated wall time median ~{hms(med)}, upper bound {hms(up)}')

    def _ratio(self, family):
        fam = [i for i in self.done_ids if self.units[i].family == family and self.units[i].est_median > 0
               and i in self.actual]
        pool = fam or [i for i in self.done_ids if self.units[i].est_median > 0 and i in self.actual]
        if not pool:
            return 1.0
        return sum(self.actual[i] for i in pool) / sum(self.units[i].est_median for i in pool)

    def _mean_actual(self, family):
        fam = [self.actual[i] for i in self.done_ids if i in self.actual and self.units[i].family == family]
        pool = fam or list(self.actual.values())
        return sum(pool) / len(pool) if pool else 0.0

    def remaining(self):
        """Calibrated units: median estimate x family correction; uncalibrated (estimate 0): mean measured time."""
        rest = [self.units[i] for i in self.order if i not in set(self.done_ids)]
        return sum(u.est_median * self._ratio(u.family) if u.est_median > 0 else self._mean_actual(u.family)
                   for u in rest)

    def _emit(self, uid, seconds, resumed):
        self.done_ids.append(uid)
        if not resumed:
            self.actual[uid] = float(seconds)
        elapsed = self.clock() - self.t0
        rem = self.remaining()
        n = len(self.done_ids)
        rec = dict(time=now(), unit=uid, family=self.units[uid].family, market=self.units[uid].market,
                   seconds=None if resumed else round(float(seconds), 3), resumed=resumed, done=n, total=self.total,
                   elapsed_s=round(elapsed, 1), remaining_est_s=round(rem, 1))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, 'a') as fh:
            fh.write(json.dumps(clean(rec), ensure_ascii=False) + '\n')
        tag = 'resumed' if resumed else f'{seconds:.1f}s'
        self.log(f'  [{n}/{self.total} {100 * n / self.total:5.1f}%] {uid} ({tag}) | elapsed {hms(elapsed)} | '
                 f'remaining ~{hms(rem)}')

    def done(self, uid, seconds):
        self._emit(uid, seconds, False)

    def resumed(self, uid):
        self._emit(uid, 0.0, True)


class UnitStore:
    """Unit-level results on disk for resuming an interrupted run (same run_id only)."""

    def __init__(self, root, run_id):
        self.root, self.run_id = Path(root), run_id

    def _path(self, uid):
        return self.root / (hashlib.sha256(uid.encode()).hexdigest()[:24] + '.pkl')

    def key(self, uid):
        return hashlib.sha256(f'{self.run_id}|{uid}'.encode()).hexdigest()

    def get(self, uid):
        p = self._path(uid)
        if not p.exists():
            return None
        with open(p, 'rb') as fh:
            rec = pickle.load(fh)
        return rec['value'] if rec.get('key') == self.key(uid) and rec.get('unit') == uid else None

    def put(self, uid, value):
        self.root.mkdir(parents=True, exist_ok=True)
        p = self._path(uid)
        tmp = p.with_suffix('.part')
        with open(tmp, 'wb') as fh:
            pickle.dump(dict(unit=uid, key=self.key(uid), value=value), fh, protocol=pickle.HIGHEST_PROTOCOL)
        tmp.replace(p)


class Interrupted(RuntimeError):
    """Raised by the test hook that simulates an interruption after N units."""
