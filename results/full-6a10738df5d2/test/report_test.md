# 测试集评估（一次）：6a10738df5d2

> CatBoost comparison run (design M12), registered 2026-12-01 AFTER the test evaluation of the XGBoost full run 6a5519f0661f had been viewed, at the researcher's request. It repeats the M11 procedure (anchors, walk-forward, final refit, g_b, one test evaluation) with CatBoost as the only daily tree family; grid and params are copied unchanged from daily_v1.toml (registered 2026-11-28). The direction change M11 (XGBoost as the daily family) was decided after viewing partial validation results and is NOT the output of the pre-registered per-market rule, which picked CatBoost for NYSE in 0a4cd62dcdd6. This run cannot replace the frozen XGBoost C_final; its test numbers are a descriptive comparison and a second read of the same test period. XGBoost and LightGBM daily candidates were not trained in this run. D1Y (annual cycle) is a post-hoc experiment, last in the experiment order.

> Verified index-rebalance closes (S&P quarterly, Nasdaq-100 annual, Russell reconstitution, MSCI review) and XNYS half days are masked upstream and absent from every sample; no statement here, seasonal or otherwise, extends to those sessions.

## 日频（测试期 2025-07-01 起；log 空间）

| 市场 | 预测 | C_final | n | RMSE | MAE | 平均误差 | R²_OOS vs MA22 |
|---|---|---|---|---|---|---|---|
| NYSE | naive_last |  | 528281 | 0.5104 | 0.3691 | -0.0003 | -0.3874 |
| NYSE | ma22 |  | 528281 | 0.4333 | 0.3193 | -0.0110 | 0.0000 |
| NYSE | har |  | 528281 | 0.4075 | 0.2983 | -0.0032 | 0.1153 |
| NYSE | linear_D1_ols |  | 528281 | 0.4022 | 0.2933 | -0.0071 | 0.1382 |
| NYSE | linear_D1_ridge |  | 528281 | 0.4022 | 0.2933 | -0.0071 | 0.1382 |
| NYSE | linear_D1_lasso |  | 528281 | 0.4022 | 0.2933 | -0.0072 | 0.1383 |
| NYSE | D1_catboost | ✓ | 528281 | 0.4012 | 0.2915 | -0.0176 | 0.1425 |
| NYSE | D1Y_catboost |  | 528281 | 0.3994 | 0.2903 | -0.0219 | 0.1505 |
| NYSE | D2_K3_catboost |  | 528281 | 0.4011 | 0.2915 | -0.0176 | 0.1429 |
| NYSE | D2_K5_catboost |  | 528281 | 0.4012 | 0.2916 | -0.0163 | 0.1427 |
| NYSE | D2_K8_catboost |  | 528281 | 0.4010 | 0.2915 | -0.0155 | 0.1434 |
| NYSE | D2_K10_catboost |  | 528281 | 0.4009 | 0.2915 | -0.0150 | 0.1439 |
| NYSE | D3_catboost |  | 528281 | 0.4003 | 0.2915 | -0.0098 | 0.1467 |
| NASDAQ | naive_last |  | 703334 | 0.7966 | 0.5214 | -0.0016 | -0.3077 |
| NASDAQ | ma22 |  | 703334 | 0.6966 | 0.4623 | -0.0212 | 0.0000 |
| NASDAQ | har |  | 703334 | 0.6466 | 0.4267 | -0.0123 | 0.1383 |
| NASDAQ | linear_D1_ols |  | 703334 | 0.6362 | 0.4203 | -0.0203 | 0.1659 |
| NASDAQ | linear_D1_ridge |  | 703334 | 0.6362 | 0.4203 | -0.0203 | 0.1659 |
| NASDAQ | linear_D1_lasso |  | 703334 | 0.6362 | 0.4203 | -0.0204 | 0.1659 |
| NASDAQ | D1_catboost | ✓ | 703334 | 0.6350 | 0.4199 | -0.0407 | 0.1689 |
| NASDAQ | D1Y_catboost |  | 703334 | 0.6363 | 0.4214 | -0.0415 | 0.1656 |
| NASDAQ | D2_K3_catboost |  | 703334 | 0.6333 | 0.4189 | -0.0354 | 0.1734 |
| NASDAQ | D2_K5_catboost |  | 703334 | 0.6336 | 0.4196 | -0.0351 | 0.1727 |
| NASDAQ | D2_K8_catboost |  | 703334 | 0.6326 | 0.4187 | -0.0334 | 0.1752 |
| NASDAQ | D2_K10_catboost |  | 703334 | 0.6323 | 0.4185 | -0.0329 | 0.1760 |
| NASDAQ | D3_catboost |  | 703334 | 0.6312 | 0.4177 | -0.0302 | 0.1790 |

| 市场 | 模型 | 参照 | RMSE 变化 % | DM 统计量 | p | 会话数 |
|---|---|---|---|---|---|---|
| NYSE | D1_catboost | ma22 | -7.40 | -16.47 | 0.000 | 337 |
| NYSE | D1_catboost | har | -1.55 | -7.31 | 0.000 | 337 |
| NYSE | D1_catboost | linear_D1_ols | -0.25 | -2.29 | 0.022 | 337 |
| NYSE | D1_catboost | linear_D1_ridge | -0.25 | -2.29 | 0.022 | 337 |
| NYSE | D1_catboost | linear_D1_lasso | -0.25 | -2.28 | 0.023 | 337 |
| NYSE | D1Y_catboost | D1_catboost | -0.47 | -0.89 | 0.372 | 337 |
| NYSE | D2_K3_catboost | D1_catboost | -0.03 | -1.21 | 0.227 | 337 |
| NYSE | D2_K5_catboost | D1_catboost | -0.01 | -0.55 | 0.584 | 337 |
| NYSE | D2_K8_catboost | D1_catboost | -0.05 | -2.07 | 0.039 | 337 |
| NYSE | D2_K10_catboost | D1_catboost | -0.08 | -2.73 | 0.006 | 337 |
| NYSE | D3_catboost | D1_catboost | -0.25 | -4.81 | 0.000 | 337 |
| NASDAQ | D1_catboost | ma22 | -8.83 | -16.47 | 0.000 | 337 |
| NASDAQ | D1_catboost | har | -1.79 | -5.47 | 0.000 | 337 |
| NASDAQ | D1_catboost | linear_D1_ols | -0.18 | -0.78 | 0.434 | 337 |
| NASDAQ | D1_catboost | linear_D1_ridge | -0.18 | -0.78 | 0.434 | 337 |
| NASDAQ | D1_catboost | linear_D1_lasso | -0.18 | -0.78 | 0.437 | 337 |
| NASDAQ | D1Y_catboost | D1_catboost | 0.19 | 0.69 | 0.489 | 337 |
| NASDAQ | D2_K3_catboost | D1_catboost | -0.27 | -5.54 | 0.000 | 337 |
| NASDAQ | D2_K5_catboost | D1_catboost | -0.23 | -3.89 | 0.000 | 337 |
| NASDAQ | D2_K8_catboost | D1_catboost | -0.38 | -7.41 | 0.000 | 337 |
| NASDAQ | D2_K10_catboost | D1_catboost | -0.43 | -7.83 | 0.000 | 337 |
| NASDAQ | D3_catboost | D1_catboost | -0.61 | -7.54 | 0.000 | 337 |

## 盘中修正（测试期；RMSE）

| 市场 | 检查点 | n | B0 | B1 | I0-线性 | I0-LGBM | 所选 | 所选 vs B0 % | 所选 vs B1 % |
|---|---|---|---|---|---|---|---|---|---|
| NYSE | 10:00 | 528281 | 0.4012 | 0.7196 | 0.3953 | 0.3951 | linear | -1.49 | -45.07 |
| NYSE | 12:00 | 528281 | 0.4012 | 0.6010 | 0.3922 | 0.3923 | linear | -2.25 | -34.74 |
| NYSE | 14:00 | 528281 | 0.4012 | 0.5627 | 0.3902 | 0.3904 | linear | -2.75 | -30.65 |
| NYSE | 15:00 | 528281 | 0.4012 | 0.5465 | 0.3889 | 0.3891 | linear | -3.07 | -28.84 |
| NYSE | 15:30 | 528281 | 0.4012 | 0.5368 | 0.3880 | 0.3882 | linear | -3.31 | -27.73 |
| NYSE | 15:50 | 528281 | 0.4012 | 0.5256 | 0.3867 | 0.3869 | linear | -3.64 | -26.43 |
| NASDAQ | 10:00 | 703334 | 0.6350 | 1.0403 | 0.6248 | 0.6224 | linear | -1.61 | -39.94 |
| NASDAQ | 12:00 | 703334 | 0.6350 | 0.8868 | 0.6209 | 0.6188 | linear | -2.22 | -29.98 |
| NASDAQ | 14:00 | 703334 | 0.6350 | 0.8383 | 0.6188 | 0.6170 | linear | -2.55 | -26.18 |
| NASDAQ | 15:00 | 703334 | 0.6350 | 0.8194 | 0.6176 | 0.6159 | linear | -2.75 | -24.64 |
| NASDAQ | 15:30 | 703334 | 0.6350 | 0.8098 | 0.6168 | 0.6153 | linear | -2.87 | -23.83 |
| NASDAQ | 15:50 | 703334 | 0.6350 | 0.8002 | 0.6160 | 0.6146 | linear | -3.00 | -23.02 |

分组结果见 `test_groups_daily.csv`、`test_groups_gb.csv`（mean_error > 0 为高估）；只作描述，不用于调参。
