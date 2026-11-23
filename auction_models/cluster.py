"""Behaviour clustering: fit sample, frozen profile preprocessing, K-means, monthly assignment, artifact, diagnostics.

- Fit window [A, B) (month aligned), one market: security-months m in [A, B) with profile_status 'ok', the profile's
  market equal to the market, and at least one research_included_pit row of that market in month m.
- Winsorize bounds and z-score parameters are fitted on that sample only (shared by every K and by D3).
- K-means: k-means++, n_init, fixed seed; labels renumbered by centre pf_lshare ascending.
- Row t uses the profile of month(t) (built only from sessions before the month); it is 'unassigned' when the
  profile is missing / not ok, or the row's continuous market interval differs from the profile's.
"""
import hashlib

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, silhouette_score
from threadpoolctl import threadpool_limits

from .preprocess import Standardizer, Winsor, _floats

UNASSIGNED = 'unassigned'


def levels(k):
    return [str(i) for i in range(k)] + [UNASSIGNED]


def fit_sample(profiles, daily, market, start, end, cols):
    """Security-months for the fit window [start, end) (ISO dates, month aligned)."""
    d = daily[(daily.market == market) & daily.research_included_pit.to_numpy(bool)
              & (daily.date >= start) & (daily.date < end)]
    active = pd.DataFrame({'security_id': d.security_id, 'month': d.date.str[:7]}).drop_duplicates()
    p = profiles[(profiles.market == market) & (profiles.profile_status == 'ok')
                 & (profiles.month >= start[:7]) & (profiles.month < end[:7])]
    s = p.merge(active, on=['security_id', 'month'], how='inner')
    s = s[np.isfinite(s[cols].to_numpy(float)).all(axis=1)]
    return s.sort_values(['security_id', 'month'], kind='mergesort').reset_index(drop=True)


def fit_hash(sample, cols):
    h = hashlib.sha256()
    h.update('\n'.join((sample.security_id + '|' + sample.month).tolist()).encode())
    h.update(np.ascontiguousarray(sample[cols].to_numpy(float)).tobytes())
    return h.hexdigest()


class ProfileTransform:
    """Frozen winsorize + z-score of the profile columns (fitted on a fit sample)."""

    def __init__(self, cols, q):
        self.cols, self.q = list(cols), tuple(q)

    def fit(self, sample):
        self.winsor = Winsor(self.q).fit(sample[self.cols])
        self.std = Standardizer().fit(self.winsor.transform(sample[self.cols]).to_numpy())
        return self

    def winsorize(self, frame):
        return self.winsor.transform(frame[self.cols])

    def z(self, frame):
        return self.std.transform(self.winsorize(frame).to_numpy())

    def to_dict(self):
        return dict(columns=self.cols, winsor=self.winsor.to_dict(), standardize=self.std.to_dict())


def fit_kmeans(z, k, seed, n_init):
    # single thread: multi-threaded OpenMP reductions change centres in the last bits between identical fits
    with threadpool_limits(limits=1):
        km = KMeans(n_clusters=k, init='k-means++', n_init=n_init, random_state=seed, algorithm='lloyd').fit(z)
    order = np.argsort(km.cluster_centers_[:, 0], kind='stable')   # column 0 = pf_lshare (label_order)
    relabel = np.empty(k, int)
    relabel[order] = np.arange(k)
    return km.cluster_centers_[order], relabel[km.labels_], float(km.inertia_)


def nearest(z, centers):
    d = ((z[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
    return d.argmin(axis=1)


class ClusterModel:
    """One market x window x K: transform, centres and artifact."""

    def __init__(self, market, window, k, transform, sample, seed, n_init, provenance):
        self.market, self.window, self.k, self.transform = market, tuple(window), k, transform
        z = transform.z(sample)
        self.centers, labels, self.inertia = fit_kmeans(z, k, seed, n_init)
        self.sizes = np.bincount(labels, minlength=k)
        self.fit_labels, self.fit_z = labels, z
        self.reference = str(int(np.argmax(self.sizes)))   # largest cluster in the fit window (ties: lowest id)
        self.seed, self.n_init = seed, n_init
        self.artifact = dict(
            market=market, window=list(window), k=k, seed=seed, n_init=n_init, algorithm='k-means++ / lloyd, single thread',
            label_rule='renumbered by centre pf_lshare ascending; identifiers only', categories=levels(k),
            linear_reference=self.reference, n_security_months=int(len(sample)), sizes=self.sizes.tolist(),
            inertia=self.inertia, centers_z=[_floats(c) for c in self.centers],
            centers_winsorized=[_floats(c * transform.std.scale + transform.std.mean) for c in self.centers],
            preprocessing=transform.to_dict(), fit_data_hash=fit_hash(sample, transform.cols), **provenance)

    def assign_months(self, prof):
        """Security-month table for this market: cluster_id for ok profiles of this market, else unassigned."""
        p = prof[prof.market == self.market]
        ok = (p.profile_status == 'ok').to_numpy() & np.isfinite(p[self.transform.cols].to_numpy(float)).all(axis=1)
        cid = np.full(len(p), UNASSIGNED, dtype=object)
        if ok.any():
            cid[ok] = nearest(self.transform.z(p.loc[ok]), self.centers).astype(str)
        return pd.DataFrame({'security_id': p.security_id.to_numpy(), 'month': p.month.to_numpy(),
                             'interval_id': p.interval_id.to_numpy(), 'profile_status': p.profile_status.to_numpy(),
                             'cluster_id': cid})


def lookup(rows, prof, cols):
    """Per daily row: raw profile of month(t) and an availability status (K independent).

    status: 'assigned' when usable; otherwise 'no_profile', the profile_status, 'market_mismatch' or
    'interval_mismatch'. Profile values are NaN unless status is 'assigned'.
    """
    key = pd.DataFrame({'security_id': rows.security_id.to_numpy(), 'month': rows.date.str[:7].to_numpy()})
    p = prof[['security_id', 'month', 'market', 'interval_id', 'profile_status'] + cols].rename(
        columns={'market': 'p_market', 'interval_id': 'p_interval'})
    m = key.merge(p, on=['security_id', 'month'], how='left', validate='many_to_one')
    status = np.where(m.profile_status.isna(), 'no_profile', m.profile_status.fillna('').to_numpy()).astype(object)
    ok = status == 'ok'
    status[ok & (m.p_market.to_numpy() != rows.market.to_numpy())] = 'market_mismatch'
    ok = status == 'ok'
    status[ok & (m.p_interval.to_numpy() != rows.interval_id.to_numpy())] = 'interval_mismatch'
    ok = status == 'ok'
    finite = np.isfinite(m[cols].to_numpy(float)).all(axis=1)
    status[ok & ~finite] = 'nan_profile'
    ok = status == 'ok'
    status[ok] = 'assigned'
    vals = m[cols].to_numpy(float)
    vals[~ok] = np.nan
    out = pd.DataFrame(vals, columns=cols, index=rows.index)
    out['profile_lookup'] = status
    out['month'] = key.month.to_numpy()
    return out


def assign_rows(model, lk):
    """cluster_id per row given a lookup frame (frozen parameters; no refit)."""
    ok = (lk.profile_lookup == 'assigned').to_numpy()
    cid = np.full(len(lk), UNASSIGNED, dtype=object)
    if ok.any():
        cid[ok] = nearest(model.transform.z(lk.loc[ok]), model.centers).astype(str)
    return pd.Categorical(cid, categories=levels(model.k))


# ---------------------------------------------------------------- diagnostics (never used for selection)

def eta_squared(values, groups):
    v = pd.Series(values, dtype=float)
    g = pd.Series(groups)
    total = ((v - v.mean()) ** 2).sum()
    between = v.groupby(g, observed=True).agg(['count', 'mean'])
    return float((between['count'] * (between['mean'] - v.mean()) ** 2).sum() / total) if total > 0 else float('nan')


def mcap_quintile(frame):
    """Cross-sectional quintile (1..5) of logmcap_lag1 within each date."""
    r = frame.groupby('date').logmcap_lag1.rank(method='first', pct=True)
    return np.minimum(np.ceil(r * 5), 5).astype(int)


def diagnostics(model, sample, months, rows_train, seeds):
    """Diagnostics for one ClusterModel. months: security-month assignment table; rows_train: training rows
    with cluster_id and logmcap_lag1."""
    out = {}
    labels = model.fit_labels
    aris = []
    for s in seeds[1:]:
        _, lab, _ = fit_kmeans(model.fit_z, model.k, s, model.n_init)
        aris.append(adjusted_rand_score(labels, lab))
    out['seed_ari'] = dict(seeds=list(seeds), ari_vs_first=_floats(aris), min=float(np.min(aris)) if aris else None)
    n = len(labels)
    idx = np.random.default_rng(seeds[0]).choice(n, size=min(n, 20000), replace=False)
    out['silhouette_sampled'] = dict(n=int(len(idx)), value=float(silhouette_score(model.fit_z[idx], labels[idx])))
    m = months[months.cluster_id != UNASSIGNED].copy()
    m['next_month'] = (pd.PeriodIndex(m.month, freq='M') + 1).astype(str)
    nxt = m[['security_id', 'month', 'cluster_id', 'interval_id']].rename(
        columns={'month': 'next_month', 'cluster_id': 'next_cluster', 'interval_id': 'next_interval'})
    pairs = m.merge(nxt, on=['security_id', 'next_month'], how='inner')
    pairs = pairs[pairs.interval_id == pairs.next_interval]
    pairs['changed'] = pairs.cluster_id != pairs.next_cluster
    out['monthly_transition'] = {str(k): dict(pairs=int(len(g)), rate=float(g.changed.mean()))
                                 for k, g in pairs.groupby(pairs.next_month.str[:4])}
    out['monthly_transition_all'] = dict(pairs=int(len(pairs)), rate=float(pairs.changed.mean()) if len(pairs) else None)
    r = rows_train[rows_train.cluster_id != UNASSIGNED]
    out['eta2_logmcap_train_rows'] = eta_squared(r.logmcap_lag1.to_numpy(), r.cluster_id.astype(str).to_numpy())
    q = mcap_quintile(rows_train)
    cross = pd.crosstab(rows_train.cluster_id.astype(str).to_numpy(), q.to_numpy())
    cross.index.name, cross.columns.name = 'cluster_id', 'mcap_quintile'
    out['ari_cluster_vs_mcap_quintile_train_rows'] = float(adjusted_rand_score(
        r.cluster_id.astype(str).to_numpy(), q[rows_train.cluster_id != UNASSIGNED].to_numpy()))
    return out, cross


def profile_structure(transform, sample):
    z = transform.z(sample)
    corr = np.corrcoef(z, rowvar=False)
    return dict(columns=transform.cols, correlation=[_floats(r) for r in corr],
                eigenvalues=_floats(np.sort(np.linalg.eigvalsh(corr))[::-1]))
