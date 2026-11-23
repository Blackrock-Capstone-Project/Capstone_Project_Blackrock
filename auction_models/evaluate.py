"""Metrics, Diebold-Mariano with Newey-West variance, grouped errors.

Definitions (log space, y = log1p(V^A)):
- RMSE, MAE over scored rows.
- r2_oos_vs_ma22 = 1 - SSE_model / SSE_MA22 on the same rows: the out-of-sample reduction in squared error relative
  to the MA22 benchmark (0 for MA22 itself). This is the headline R2.
- r2_oos_trainmean = 1 - SSE / sum((y - ybar_fit)^2), ybar_fit = mean of y on the fit rows. Because y varies
  mostly in cross-sectional level, this is ~0.93 even for MA22; it is reported for reference only.
- DM-NW: d_t = cross-sectional mean over date t of (e_a^2 - e_b^2); statistic = mean(d) / sqrt(LRV / T) with a
  Bartlett-kernel Newey-West LRV, bandwidth floor(4 (T/100)^(2/9)); two-sided normal p-value. Negative = a better.
  Interpretation only; never used for selection.
"""
import math

import numpy as np
import pandas as pd


def sse(pred, y):
    return float(np.sum((np.asarray(pred, float) - np.asarray(y, float)) ** 2))


def r2_vs(sse_model, sse_benchmark):
    return 1 - sse_model / sse_benchmark


def metrics(y, pred, ybar_fit):
    e = np.asarray(pred, float) - np.asarray(y, float)
    sse = float((e ** 2).sum())
    sst = float(((np.asarray(y, float) - ybar_fit) ** 2).sum())
    return dict(n=int(len(e)), rmse=math.sqrt(sse / len(e)), mae=float(np.abs(e).mean()),
                r2_oos_trainmean=1 - sse / sst if sst > 0 else float('nan'))


def nw_bandwidth(t):
    return int(math.floor(4 * (t / 100) ** (2 / 9)))


def dm_nw(dates, err_a, err_b):
    d = pd.Series(np.asarray(err_a, float) ** 2 - np.asarray(err_b, float) ** 2).groupby(
        np.asarray(dates)).mean().sort_index().to_numpy()
    t = len(d)
    lag = nw_bandwidth(t)
    u = d - d.mean()
    lrv = float(u @ u) / t
    for j in range(1, lag + 1):
        lrv += 2 * (1 - j / (lag + 1)) * float(u[j:] @ u[:-j]) / t
    se = math.sqrt(lrv / t) if lrv > 0 else float('nan')
    stat = d.mean() / se if se and se > 0 else float('nan')
    p = math.erfc(abs(stat) / math.sqrt(2)) if np.isfinite(stat) else float('nan')
    return dict(T=t, bandwidth=lag, mean_diff=float(d.mean()), se=se, stat=float(stat), p_value=p,
                ci95=[float(d.mean() - 1.96 * se), float(d.mean() + 1.96 * se)] if np.isfinite(se) else [None, None])


def grouped(y, pred, groups):
    """RMSE / MAE / n per group label."""
    e = pd.DataFrame({'g': np.asarray(groups), 'e': np.asarray(pred, float) - np.asarray(y, float)})
    out = e.groupby('g', observed=True).e.agg(n='size', rmse=lambda s: math.sqrt((s ** 2).mean()),
                                              mae=lambda s: s.abs().mean())
    return out.reset_index().rename(columns={'g': 'group'})
