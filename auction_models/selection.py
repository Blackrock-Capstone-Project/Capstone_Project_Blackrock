"""Pre-registered selection rule (design M7): validation RMSE only, tolerance tau, smallest K, D1 -> D3 -> D2.

`select` works on whatever model families are in the score table; the result records that scope, so a run over
the linear family yields the "same rule within the linear family" result, not the overall configuration.
"""
import pandas as pd


def best_hyperparameters(scores):
    """Lowest-RMSE grid point per (experiment, model, K). scores: experiment, model, K, hp_id, rmse[, grid_index].

    Exact RMSE ties go to the first grid point in configuration order (`grid_index`; hp_id when absent).
    """
    tie = 'grid_index' if 'grid_index' in scores else 'hp_id'
    s = scores.sort_values(['experiment', 'model', 'K', 'rmse', tie], kind='mergesort')
    return s.groupby(['experiment', 'model', 'K'], dropna=False, sort=True).head(1).reset_index(drop=True)


def smallest_k(r_by_k, tau):
    lim = (1 + tau) * min(r_by_k.values())
    return min(k for k, r in r_by_k.items() if r <= lim), lim


def first_in_order(r_by_e, order, tau):
    lim = (1 + tau) * min(r_by_e.values())
    cand = [e for e in order if e in r_by_e and r_by_e[e] <= lim]
    return cand[0], cand, lim


RETENTION = {'D1': '不采用画像与聚类', 'D3': '保留连续画像、不采用聚类', 'D2': '采用聚类',
             'D1Y': '采用年度周期特征、不采用画像与聚类'}   # D1Y: design M11.2


def select(scores, cfg):
    sel = cfg['selection']
    tau = float(sel['tolerance'])
    best = best_hyperparameters(scores)
    d2 = best[best.experiment == 'D2']
    r_k = {int(k): float(g.rmse.min()) for k, g in d2.groupby('K')}
    k_star, k_lim = smallest_k(r_k, tau)
    r_e = {}
    for e, g in best.groupby('experiment'):
        if e == 'D2':
            g = g[g.K == k_star]
        r_e[e] = float(g.rmse.min())
    e_star, cand, e_lim = first_in_order(r_e, sel['experiment_order'], tau)
    pool = best[(best.experiment == e_star) & ((best.K == k_star) if e_star == 'D2' else best.K.isna())]
    win = pool.sort_values(['rmse', 'model'], kind='mergesort').iloc[0]
    return dict(
        model_families=sorted(scores.model.unique().tolist()), tolerance=tau, metric=sel['metric'],
        best_hyperparameters=best.to_dict('records'),
        K=dict(R=r_k, limit=k_lim, K_star=k_star),
        experiment=dict(R=r_e, limit=e_lim, candidates=cand, order=sel['experiment_order'], E_star=e_star,
                        retention=RETENTION[e_star]),
        model=dict(model=win.model, hp_id=win.hp_id, rmse=float(win.rmse), K=None if pd.isna(win.K) else int(win.K)))
