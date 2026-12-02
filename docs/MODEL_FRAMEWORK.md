# 模型框架：收盘竞价成交量的两阶段预测

规格与决策记录见 OpenSpec 变更 `model-experiments-v1`（design M1–M11）；本页是概览。结果见 `results/`。

## 1. 两阶段结构

```
开盘前特征 ──► 日频模型 f（XGBoost）──► yD_hat ──┐
                                                  ├─► g_b({q_b, yD_hat}) 学习 y − yD_hat ──► yD_hat + g_b
盘中检查点 b 的累计成交信号 q_b ─────────────────┘      b ∈ {10:00, 12:00, 14:00, 15:00, 15:30, 15:50}
```

- **目标。** `y = log1p(V^A)`，V^A 为上市场所的收盘竞价成交股数。NYSE 与 Nasdaq 分别建模，参数不共享。
- **日频特征。** core 12 列：竞价量与全天量的最近值和均值、滞后市值、星期、月末/季末/期权到期。实验 D2 加 `cluster_id`（K-means，K∈{3,5,8,10}）；D3 加两项连续画像；D1Y 加年度位置 `yr_sin`、`yr_cos`（design M11.2，看过部分结果后提出）。
- **日频基准。** naive_last、MA22、HAR；线性 D1 对照（OLS/Ridge/Lasso）。这些只报告，不参与选择。
- **盘中模型。**
  - `q_b = log1p(C_b) − mu_b`：截至 b 的连续竞价累计量相对自身 20 日同时点均值的偏离，只读该检查点的行。
  - 基准 B0：不修正；B1：直接加 `q_b`。
  - 候选 I0-线性（OLS）与 I0-LightGBM。这里的 LightGBM 是盘中残差模型，不是日频候选。

## 2. 时间隔离

| 用途 | 拟合 | 选择/评估 |
|---|---|---|
| 锚点 A（2023-07 起每半年） | `[2022-04-01, A−6月)` | `[A−6月, A)`，XGBoost 内按预登记规则选配置 C_A |
| walk-forward 季度 Q（2023Q3–2025Q2） | `[2022-04-01, Q 起点)`，用 C_{A(Q)}、固定树数 | 预测 Q → 带来源记录的 `yD_hat` |
| 日频最终 | T∪V = `[2022-04-01, 2025-07-01)` | 测试 S = 2025-07-01 起，只评估一次 |
| g_b | 训练 2023Q3–2024Q4 残差；在 2025Q1–Q2 选择；在 2023Q3–2025Q2 重拟合 | S 上使用日频最终模型的 `yD_hat` |

**选择规则。** 只看验证 log RMSE，τ = 0.5%。K 取容忍范围内最小值；实验按 D1 → D3 → D2 → D1Y 顺序取第一个在容忍范围内的；p 值只作解释。

**运行与冻结。**
- `run-full` 只读测试期之前的数据，保存全部模型，并在 `freeze.json` 中记录哈希。
- `evaluate-test` 校验哈希，读取测试期一次。
- 被屏蔽的指数再平衡收盘日与半日市不在任何样本中。

## 3. 方向变更（2026-12-01，design M11）

日频统一使用 XGBoost，本轮不训练 CatBoost 和 LightGBM 日频候选（代码保留）。这一决定由研究者在查看部分验证结果后作出，**不是**预登记规则的结果。D1Y 同样是事后提出的新实验。两次部分实验的结果原样保留：`results/partial-ce8a17618d07/`、`results/partial-0a4cd62dcdd6/`。

## 4. 主要结果（`results/full-6a5519f0661f/`）

- **日频。** C_final = XGBoost D1（两市场）。测试期 RMSE：NYSE 0.4016、Nasdaq 0.6350，相对 MA22 降低 7.3% 和 8.8%，相对 HAR 降低 1.5% 和 1.8%，相对线性 D1 降低约 0.2%（不显著）。测试期整体低估。
- **年度周期。** D1Y 在锚点、walk-forward 与测试期都没有可靠增益（测试 −0.48%，p 0.26；−0.12%，p 0.63）。训练期存在可重复的季度节律，但单个年频 sin/cos 对没有稳定利用它。
- **盘中修正。** 所选 g_b 均为线性，相对 B0 的 RMSE 降幅随检查点增大：NYSE 1.5% → 3.6%，Nasdaq 1.6% → 3.1%（10:00 → 15:50），p < 0.001。B1 远差于 B0，因为 `q_b` 的弹性只有约 0.1–0.23。

## 4a. CatBoost 对照（`results/full-6a10738df5d2/`，design M12）

在 XGBoost 测试结果查看之后，按同一流程以 CatBoost 为日频模型族运行一次，只作描述性对照，不替换 XGBoost C_final；测试期为第二次读取。
- 各锚点的 E* 与 XGBoost 相同，C_final 同样是 D1。
- 测试期 RMSE：NYSE 0.4012（XGBoost 0.4016），Nasdaq 0.6350（0.6350）；两库 walk-forward `yD_hat` 相关系数约 0.999。
- D1Y 同样没有可靠增益；盘中修正增益相同。
- 耗时 1h46m，约为 XGBoost 的 4.7 倍。

## 5. 命令

```bash
python -m auction_models seasonality experiments/daily_v2.toml --publish
python -m auction_models run-full
python -m auction_models view-full Data/experiments/<run_id>
python -m auction_models evaluate-test Data/experiments/<run_id>
python -m auction_models publish-full Data/experiments/<run_id>
# CatBoost 对照（design M12）
python -m auction_models run-full --daily experiments/daily_v2_catboost.toml --intraday experiments/intraday_v2_catboost.toml
```
