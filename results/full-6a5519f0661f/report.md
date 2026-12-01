# 完整运行 6a5519f0661f：选择、walk-forward 与 g_b（测试前）

> Direction change M11 (2026-12-01) was decided by the researcher AFTER viewing the partial validation results (ce8a17618d07, first viewed 2026-11-23 00:38:51 -05:00; 0a4cd62dcdd6, first viewing time not recorded). The daily family is XGBoost in both markets because of cross-market consistency, model intuition and the existing results; it is NOT the output of the pre-registered "lowest validation RMSE per market" rule (which picked CatBoost for NYSE in 0a4cd62dcdd6, with all three libraries within tolerance). CatBoost and LightGBM daily candidates were not trained in this run. D1Y (annual cycle) is a new experiment proposed after viewing partial results, not a pre-registered hypothesis; it is last in the experiment order. Run history: a first attempt (commit e1d1308) stopped at anchor 2024-01-01 because the selection code had no retention label for D1Y; the error message revealed that E* = D1Y for NYSE at that anchor before the run finished. The label was added (no rule changed) and the run restarted from scratch.

> Verified index-rebalance closes (S&P quarterly, Nasdaq-100 annual, Russell reconstitution, MSCI review) and XNYS half days are masked upstream and absent from every sample; no statement here, seasonal or otherwise, extends to those sessions.

- git 58a344d311ab，特征 features-v2 `40fefddda0b3933c`
- 日程：semiannual（首锚点 2m00s，预计 22m24s，预算 12h00m00s）；锚点 2023-07-01, 2024-01-01, 2024-07-01, 2025-01-01, 2025-07-01
- 训练的模型：日频 XGBoost 466 次（锚点 420、折 32、最终 14），线性/HAR 30 次，g_b 线性 24、LightGBM 36 次；CatBoost 0 次、日频 LightGBM 0 次
- 耗时：22m29s（锚点 18m10s，折 1m51s，最终 1m31s，g_b 0m53s）

## 各锚点的选择（XGBoost 内，内部验证 RMSE，log 空间）

| 锚点 | 市场 | 拟合行 | E* | K* | 候选 | R(D1) | R(D3) | R(D2,K*) | R(D1Y) | D1Y vs D1 | MA22 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2023-07-01 | NYSE | 299110 | D1 | 3 | D1|D3|D2 | 0.4483 | 0.4472 | 0.4479 | 0.4525 | 0.94% (DM p 0.060) | 0.4881 |
| 2023-07-01 | NASDAQ | 452159 | D1 | 3 | D1|D3|D2 | 0.8224 | 0.8212 | 0.8225 | 0.8261 | 0.45% (DM p 0.490) | 0.8896 |
| 2024-01-01 | NYSE | 491807 | D1Y | 3 | D1Y | 0.4620 | 0.4611 | 0.4620 | 0.4576 | -0.96% (DM p 0.087) | 0.4957 |
| 2024-01-01 | NASDAQ | 733525 | D1 | 3 | D1|D3|D2 | 0.8319 | 0.8293 | 0.8312 | 0.8382 | 0.75% (DM p 0.109) | 0.8813 |
| 2024-07-01 | NYSE | 685084 | D1 | 3 | D1|D3|D2|D1Y | 0.4200 | 0.4192 | 0.4197 | 0.4212 | 0.27% (DM p 0.403) | 0.4543 |
| 2024-07-01 | NASDAQ | 1008540 | D1 | 3 | D1|D3|D2|D1Y | 0.7420 | 0.7400 | 0.7417 | 0.7417 | -0.04% (DM p 0.911) | 0.8091 |
| 2025-01-01 | NYSE | 876658 | D1 | 3 | D1|D3|D2|D1Y | 0.4235 | 0.4224 | 0.4234 | 0.4225 | -0.23% (DM p 0.662) | 0.4599 |
| 2025-01-01 | NASDAQ | 1272473 | D1 | 3 | D1|D3|D2|D1Y | 0.7092 | 0.7075 | 0.7082 | 0.7094 | 0.03% (DM p 0.942) | 0.7785 |
| 2025-07-01 | NYSE | 1071438 | D1 | 3 | D1|D3|D2 | 0.4002 | 0.3992 | 0.3999 | 0.4023 | 0.53% (DM p 0.026) | 0.4389 |
| 2025-07-01 | NASDAQ | 1533833 | D1 | 3 | D1|D3|D2|D1Y | 0.6641 | 0.6621 | 0.6630 | 0.6630 | -0.16% (DM p 0.537) | 0.7364 |

官方锚点 2025-07-01 = T→V；其余锚点只用锚点前数据。D1Y vs D1 为 RMSE 的相对变化（负为 D1Y 更好），DM-NW 只作解释。

## g_b 验证（2025Q1–Q2，RMSE）

| 市场 | 检查点 | n 训练 | n 验证 | B0 | B1 | I0-线性 | I0-LGBM | 选择 |
|---|---|---|---|---|---|---|---|---|
| NYSE | 10:00 | 579631 | 186288 | 0.4006 | 0.7304 | 0.3927 | 0.3925 | linear |
| NYSE | 12:00 | 579631 | 186288 | 0.4006 | 0.6162 | 0.3894 | 0.3895 | linear |
| NYSE | 14:00 | 579631 | 186288 | 0.4006 | 0.5759 | 0.3874 | 0.3876 | linear |
| NYSE | 15:00 | 579631 | 186288 | 0.4006 | 0.5589 | 0.3864 | 0.3866 | linear |
| NYSE | 15:30 | 579631 | 186288 | 0.4006 | 0.5491 | 0.3855 | 0.3857 | linear |
| NYSE | 15:50 | 579631 | 186288 | 0.4006 | 0.5371 | 0.3842 | 0.3844 | linear |
| NASDAQ | 10:00 | 800308 | 249186 | 0.6648 | 1.0868 | 0.6556 | 0.6538 | linear |
| NASDAQ | 12:00 | 800308 | 249186 | 0.6648 | 0.9295 | 0.6526 | 0.6511 | linear |
| NASDAQ | 14:00 | 800308 | 249186 | 0.6648 | 0.8742 | 0.6505 | 0.6494 | linear |
| NASDAQ | 15:00 | 800308 | 249186 | 0.6648 | 0.8544 | 0.6495 | 0.6486 | linear |
| NASDAQ | 15:30 | 800308 | 249186 | 0.6648 | 0.8432 | 0.6488 | 0.6480 | linear |
| NASDAQ | 15:50 | 800308 | 249186 | 0.6648 | 0.8330 | 0.6480 | 0.6473 | linear |

测试期尚未读取；`evaluate-test` 在冻结后执行一次。
