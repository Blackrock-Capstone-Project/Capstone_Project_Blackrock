# 完整运行 6a10738df5d2：选择、walk-forward 与 g_b（测试前）

> CatBoost comparison run (design M12), registered 2026-12-01 AFTER the test evaluation of the XGBoost full run 6a5519f0661f had been viewed, at the researcher's request. It repeats the M11 procedure (anchors, walk-forward, final refit, g_b, one test evaluation) with CatBoost as the only daily tree family; grid and params are copied unchanged from daily_v1.toml (registered 2026-11-28). The direction change M11 (XGBoost as the daily family) was decided after viewing partial validation results and is NOT the output of the pre-registered per-market rule, which picked CatBoost for NYSE in 0a4cd62dcdd6. This run cannot replace the frozen XGBoost C_final; its test numbers are a descriptive comparison and a second read of the same test period. XGBoost and LightGBM daily candidates were not trained in this run. D1Y (annual cycle) is a post-hoc experiment, last in the experiment order.

> Verified index-rebalance closes (S&P quarterly, Nasdaq-100 annual, Russell reconstitution, MSCI review) and XNYS half days are masked upstream and absent from every sample; no statement here, seasonal or otherwise, extends to those sessions.

- git 3f74e8d32a8f，特征 features-v2 `40fefddda0b3933c`
- 日程：semiannual（首锚点 6m48s，预计 1h16m20s，预算 12h00m00s）；锚点 2023-07-01, 2024-01-01, 2024-07-01, 2025-01-01, 2025-07-01
- 训练的模型：日频 CatBoost（锚点 420、折 32、最终 14），线性/HAR 30 次，g_b 线性 24、LightGBM 36 次；日频 XGBoost 0 次、CatBoost 466 次、LightGBM 0 次
- 耗时：1h45m45s（锚点 1h27m42s，折 7m40s，最终 9m15s，g_b 1m04s）

## 各锚点的选择（CatBoost 内，内部验证 RMSE，log 空间）

| 锚点 | 市场 | 拟合行 | E* | K* | 候选 | R(D1) | R(D3) | R(D2,K*) | R(D1Y) | D1Y vs D1 | MA22 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2023-07-01 | NYSE | 299110 | D1 | 3 | D1|D3|D2 | 0.4470 | 0.4458 | 0.4467 | 0.4535 | 1.44% (DM p 0.030) | 0.4881 |
| 2023-07-01 | NASDAQ | 452159 | D1 | 3 | D1|D3|D2 | 0.8215 | 0.8209 | 0.8219 | 0.8262 | 0.58% (DM p 0.374) | 0.8896 |
| 2024-01-01 | NYSE | 491807 | D1Y | 3 | D1Y | 0.4616 | 0.4608 | 0.4615 | 0.4551 | -1.41% (DM p 0.088) | 0.4957 |
| 2024-01-01 | NASDAQ | 733525 | D1 | 3 | D1|D3|D2 | 0.8314 | 0.8294 | 0.8313 | 0.8340 | 0.32% (DM p 0.628) | 0.8813 |
| 2024-07-01 | NYSE | 685084 | D1 | 3 | D1|D3|D2 | 0.4196 | 0.4188 | 0.4193 | 0.4223 | 0.64% (DM p 0.195) | 0.4543 |
| 2024-07-01 | NASDAQ | 1008540 | D1 | 3 | D1|D3|D2 | 0.7406 | 0.7393 | 0.7405 | 0.7446 | 0.54% (DM p 0.158) | 0.8091 |
| 2025-01-01 | NYSE | 876658 | D1 | 3 | D1|D3|D2|D1Y | 0.4236 | 0.4227 | 0.4236 | 0.4229 | -0.15% (DM p 0.823) | 0.4599 |
| 2025-01-01 | NASDAQ | 1272473 | D1 | 3 | D1|D3|D2|D1Y | 0.7092 | 0.7075 | 0.7084 | 0.7074 | -0.26% (DM p 0.524) | 0.7785 |
| 2025-07-01 | NYSE | 1071438 | D1 | 3 | D1|D3|D2 | 0.3996 | 0.3985 | 0.3993 | 0.4034 | 0.96% (DM p 0.018) | 0.4389 |
| 2025-07-01 | NASDAQ | 1533833 | D1 | 3 | D1|D3|D2 | 0.6645 | 0.6622 | 0.6632 | 0.6678 | 0.50% (DM p 0.102) | 0.7364 |

官方锚点 2025-07-01 = T→V；其余锚点只用锚点前数据。D1Y vs D1 为 RMSE 的相对变化（负为 D1Y 更好），DM-NW 只作解释。

## g_b 验证（2025Q1–Q2，RMSE）

| 市场 | 检查点 | n 训练 | n 验证 | B0 | B1 | I0-线性 | I0-LGBM | 选择 |
|---|---|---|---|---|---|---|---|---|
| NYSE | 10:00 | 579631 | 186288 | 0.3997 | 0.7326 | 0.3925 | 0.3923 | linear |
| NYSE | 12:00 | 579631 | 186288 | 0.3997 | 0.6187 | 0.3894 | 0.3894 | linear |
| NYSE | 14:00 | 579631 | 186288 | 0.3997 | 0.5786 | 0.3876 | 0.3877 | linear |
| NYSE | 15:00 | 579631 | 186288 | 0.3997 | 0.5616 | 0.3866 | 0.3868 | linear |
| NYSE | 15:30 | 579631 | 186288 | 0.3997 | 0.5519 | 0.3857 | 0.3859 | linear |
| NYSE | 15:50 | 579631 | 186288 | 0.3997 | 0.5399 | 0.3845 | 0.3847 | linear |
| NASDAQ | 10:00 | 800308 | 249186 | 0.6660 | 1.0913 | 0.6572 | 0.6555 | linear |
| NASDAQ | 12:00 | 800308 | 249186 | 0.6660 | 0.9336 | 0.6542 | 0.6528 | linear |
| NASDAQ | 14:00 | 800308 | 249186 | 0.6660 | 0.8785 | 0.6523 | 0.6512 | linear |
| NASDAQ | 15:00 | 800308 | 249186 | 0.6660 | 0.8587 | 0.6514 | 0.6505 | linear |
| NASDAQ | 15:30 | 800308 | 249186 | 0.6660 | 0.8477 | 0.6507 | 0.6499 | linear |
| NASDAQ | 15:50 | 800308 | 249186 | 0.6660 | 0.8374 | 0.6499 | 0.6492 | linear |

测试期尚未读取；`evaluate-test` 在冻结后执行一次。
