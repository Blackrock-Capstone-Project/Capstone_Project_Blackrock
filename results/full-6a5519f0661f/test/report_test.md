# 测试集评估（一次）：6a5519f0661f

> Direction change M11 (2026-12-01) was decided by the researcher AFTER viewing the partial validation results (ce8a17618d07, first viewed 2026-11-23 00:38:51 -05:00; 0a4cd62dcdd6, first viewing time not recorded). The daily family is XGBoost in both markets because of cross-market consistency, model intuition and the existing results; it is NOT the output of the pre-registered "lowest validation RMSE per market" rule (which picked CatBoost for NYSE in 0a4cd62dcdd6, with all three libraries within tolerance). CatBoost and LightGBM daily candidates were not trained in this run. D1Y (annual cycle) is a new experiment proposed after viewing partial results, not a pre-registered hypothesis; it is last in the experiment order. Run history: a first attempt (commit e1d1308) stopped at anchor 2024-01-01 because the selection code had no retention label for D1Y; the error message revealed that E* = D1Y for NYSE at that anchor before the run finished. The label was added (no rule changed) and the run restarted from scratch.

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
| NYSE | D1_xgb | ✓ | 528281 | 0.4016 | 0.2918 | -0.0173 | 0.1410 |
| NYSE | D1Y_xgb |  | 528281 | 0.3997 | 0.2901 | -0.0245 | 0.1491 |
| NYSE | D2_K3_xgb |  | 528281 | 0.4013 | 0.2915 | -0.0170 | 0.1423 |
| NYSE | D2_K5_xgb |  | 528281 | 0.4013 | 0.2917 | -0.0160 | 0.1422 |
| NYSE | D2_K8_xgb |  | 528281 | 0.4012 | 0.2917 | -0.0154 | 0.1427 |
| NYSE | D2_K10_xgb |  | 528281 | 0.4012 | 0.2917 | -0.0141 | 0.1428 |
| NYSE | D3_xgb |  | 528281 | 0.4004 | 0.2916 | -0.0091 | 0.1459 |
| NASDAQ | naive_last |  | 703334 | 0.7966 | 0.5214 | -0.0016 | -0.3077 |
| NASDAQ | ma22 |  | 703334 | 0.6966 | 0.4623 | -0.0212 | 0.0000 |
| NASDAQ | har |  | 703334 | 0.6466 | 0.4267 | -0.0123 | 0.1383 |
| NASDAQ | linear_D1_ols |  | 703334 | 0.6362 | 0.4203 | -0.0203 | 0.1659 |
| NASDAQ | linear_D1_ridge |  | 703334 | 0.6362 | 0.4203 | -0.0203 | 0.1659 |
| NASDAQ | linear_D1_lasso |  | 703334 | 0.6362 | 0.4203 | -0.0204 | 0.1659 |
| NASDAQ | D1_xgb | ✓ | 703334 | 0.6350 | 0.4193 | -0.0417 | 0.1689 |
| NASDAQ | D1Y_xgb |  | 703334 | 0.6343 | 0.4185 | -0.0450 | 0.1708 |
| NASDAQ | D2_K3_xgb |  | 703334 | 0.6335 | 0.4187 | -0.0349 | 0.1728 |
| NASDAQ | D2_K5_xgb |  | 703334 | 0.6331 | 0.4185 | -0.0350 | 0.1738 |
| NASDAQ | D2_K8_xgb |  | 703334 | 0.6323 | 0.4179 | -0.0333 | 0.1761 |
| NASDAQ | D2_K10_xgb |  | 703334 | 0.6321 | 0.4178 | -0.0327 | 0.1765 |
| NASDAQ | D3_xgb |  | 703334 | 0.6314 | 0.4173 | -0.0313 | 0.1784 |

| 市场 | 模型 | 参照 | RMSE 变化 % | DM 统计量 | p | 会话数 |
|---|---|---|---|---|---|---|
| NYSE | D1_xgb | ma22 | -7.32 | -16.61 | 0.000 | 337 |
| NYSE | D1_xgb | har | -1.46 | -6.91 | 0.000 | 337 |
| NYSE | D1_xgb | linear_D1_ols | -0.16 | -1.36 | 0.175 | 337 |
| NYSE | D1_xgb | linear_D1_ridge | -0.16 | -1.36 | 0.175 | 337 |
| NYSE | D1_xgb | linear_D1_lasso | -0.16 | -1.34 | 0.179 | 337 |
| NYSE | D1Y_xgb | D1_xgb | -0.48 | -1.12 | 0.261 | 337 |
| NYSE | D2_K3_xgb | D1_xgb | -0.08 | -4.09 | 0.000 | 337 |
| NYSE | D2_K5_xgb | D1_xgb | -0.07 | -3.39 | 0.001 | 337 |
| NYSE | D2_K8_xgb | D1_xgb | -0.10 | -3.80 | 0.000 | 337 |
| NYSE | D2_K10_xgb | D1_xgb | -0.11 | -3.82 | 0.000 | 337 |
| NYSE | D3_xgb | D1_xgb | -0.29 | -5.37 | 0.000 | 337 |
| NASDAQ | D1_xgb | ma22 | -8.83 | -17.56 | 0.000 | 337 |
| NASDAQ | D1_xgb | har | -1.79 | -5.89 | 0.000 | 337 |
| NASDAQ | D1_xgb | linear_D1_ols | -0.18 | -0.86 | 0.390 | 337 |
| NASDAQ | D1_xgb | linear_D1_ridge | -0.18 | -0.86 | 0.390 | 337 |
| NASDAQ | D1_xgb | linear_D1_lasso | -0.18 | -0.86 | 0.392 | 337 |
| NASDAQ | D1Y_xgb | D1_xgb | -0.12 | -0.48 | 0.633 | 337 |
| NASDAQ | D2_K3_xgb | D1_xgb | -0.24 | -4.21 | 0.000 | 337 |
| NASDAQ | D2_K5_xgb | D1_xgb | -0.30 | -4.95 | 0.000 | 337 |
| NASDAQ | D2_K8_xgb | D1_xgb | -0.43 | -6.84 | 0.000 | 337 |
| NASDAQ | D2_K10_xgb | D1_xgb | -0.46 | -6.68 | 0.000 | 337 |
| NASDAQ | D3_xgb | D1_xgb | -0.57 | -7.23 | 0.000 | 337 |

## 盘中修正（测试期；RMSE）

| 市场 | 检查点 | n | B0 | B1 | I0-线性 | I0-LGBM | 所选 | 所选 vs B0 % | 所选 vs B1 % |
|---|---|---|---|---|---|---|---|---|---|
| NYSE | 10:00 | 528281 | 0.4016 | 0.7200 | 0.3956 | 0.3954 | linear | -1.48 | -45.05 |
| NYSE | 12:00 | 528281 | 0.4016 | 0.6015 | 0.3926 | 0.3926 | linear | -2.24 | -34.73 |
| NYSE | 14:00 | 528281 | 0.4016 | 0.5632 | 0.3906 | 0.3908 | linear | -2.74 | -30.64 |
| NYSE | 15:00 | 528281 | 0.4016 | 0.5470 | 0.3893 | 0.3894 | linear | -3.06 | -28.84 |
| NYSE | 15:30 | 528281 | 0.4016 | 0.5373 | 0.3883 | 0.3885 | linear | -3.30 | -27.73 |
| NYSE | 15:50 | 528281 | 0.4016 | 0.5261 | 0.3870 | 0.3872 | linear | -3.63 | -26.43 |
| NASDAQ | 10:00 | 703334 | 0.6350 | 1.0376 | 0.6247 | 0.6223 | linear | -1.62 | -39.79 |
| NASDAQ | 12:00 | 703334 | 0.6350 | 0.8840 | 0.6207 | 0.6186 | linear | -2.25 | -29.78 |
| NASDAQ | 14:00 | 703334 | 0.6350 | 0.8354 | 0.6185 | 0.6166 | linear | -2.60 | -25.96 |
| NASDAQ | 15:00 | 703334 | 0.6350 | 0.8166 | 0.6172 | 0.6155 | linear | -2.81 | -24.42 |
| NASDAQ | 15:30 | 703334 | 0.6350 | 0.8070 | 0.6165 | 0.6149 | linear | -2.92 | -23.60 |
| NASDAQ | 15:50 | 703334 | 0.6350 | 0.7973 | 0.6156 | 0.6142 | linear | -3.06 | -22.79 |

分组结果见 `test_groups_daily.csv`、`test_groups_gb.csv`（mean_error > 0 为高估）；只作描述，不用于调参。
