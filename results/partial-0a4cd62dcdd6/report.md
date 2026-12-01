# 基准、线性与树模型 T→V 比较（部分实验）

- run_id `0a4cd62dcdd6`，run_kind = partial；代码提交 `5f597ddc8068c149548828b75f8a6ea8d3eac3dc`；特征 features-v2 `40fefddda0b3933c`
- 范围：NYSE、Nasdaq 分别建模；基准 naive_last、MA22、HAR；D1、D3、D2 × K∈{3,5,8,10} × {ols, ridge, lasso, lgbm, xgb, catboost}。训练集 T=[2022-04-01, 2025-01-01) 拟合，验证集 V=[2025-01-01, 2025-07-01) 比较。
- 未运行：rolling-origin anchors、walk-forward yD_hat、intraday g_b、T∪V refit、test-set evaluation。本报告不含测试集成绩；K*、E* 与模型为暂定结果，不是官方 C_final。

## 树模型训练规则（design M7b，运行前登记）

- 网格 = 结构网格 × 学习率 [0.03, 0.05, 0.1]；每个学习率 max_rounds = ceil(100/lr) = [3334, 2000, 1000]，patience = ceil(5/lr) = [167, 100, 50]。
- 提前停止在验证集 V 上进行（与选择评分同一批行），指标为 log 空间 RMSE；每个网格点记录实际运行轮数、最佳树数、停止原因与是否触及上限。
- `cluster_id`、`dow` 以原生类别传入（CatBoost one_hot_max_size = 11，走 one-hot、不计算 Ctr）；画像缺失以 NaN 传入；超出固定类别全集的值报错。
- 线程数 10；LightGBM deterministic 并固定按行构建直方图；种子 20261122。

## 指标定义

- 全部指标在 log 空间（y = log1p(V^A)）、验证集 V 上计算；同一市场各模型使用完全相同的行（样本哈希一致）。
- **R²_OOS（相对 MA22）** = 1 − SSE(模型) / SSE(MA22)：相对 MA22 基准，样本外平方误差降低的比例。MA22 自身为 0，正值表示优于 MA22。这是本报告的主要 R² 指标。
- **R²_OOS（训练均值基准）** = 1 − SSE / Σ(y − ȳ_T)²，ȳ_T 为该市场训练集 y 的均值；它主要反映水平的可预测性（MA22 也约 0.93），不宜用来比较模型间的增益，仅作参考。
- ΔRMSE vs D1：与同一模型在 D1 下的最优超参数结果之差（负值表示更好）。

## 样本

| 市场 | 期间 | 行数 | 证券数 | 样本哈希（前 16 位） |
|---|---|---:|---:|---|
| NYSE | train | 1071438 | 1865 | `c107e79e15370602` |
| NYSE | valid | 186288 | 1627 | `4bc160a41f6d8240` |
| NASDAQ | train | 1533833 | 2888 | `0ae44b5f35e7b579` |
| NASDAQ | valid | 249186 | 2226 | `2cf6f160eb3c0e1a` |

## NYSE

### 验证集指标（每个实验 × K × 模型取验证 RMSE 最优超参数）

| 实验 | K | 模型 | 超参数 | RMSE | MAE | R²_OOS（相对 MA22） | ΔRMSE vs MA22 | ΔRMSE vs D1 |
|---|---|---|---|---:|---:|---:|---:|---:|
| baseline |  | har | default | 0.4079 | 0.2959 | 0.1364 | -0.0310 |  |
| baseline |  | ma22 | default | 0.4389 | 0.3202 | 0.0000 | 0.0000 |  |
| baseline |  | naive_last | default | 0.5098 | 0.3659 | -0.3492 | 0.0709 |  |
| D1 |  | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.3996 | 0.2880 | 0.1711 | -0.0393 |  |
| D1 |  | lasso | alpha=0.0001 | 0.4016 | 0.2900 | 0.1629 | -0.0373 |  |
| D1 |  | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 0.3999 | 0.2881 | 0.1697 | -0.0390 |  |
| D1 |  | ols | default | 0.4016 | 0.2901 | 0.1628 | -0.0373 |  |
| D1 |  | ridge | alpha=0.1 | 0.4016 | 0.2901 | 0.1628 | -0.0373 |  |
| D1 |  | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.4002 | 0.2884 | 0.1687 | -0.0387 |  |
| D3 |  | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.3985 | 0.2888 | 0.1755 | -0.0404 | -0.0011 |
| D3 |  | lasso | alpha=0.001 | 0.4007 | 0.2899 | 0.1667 | -0.0382 | -0.0009 |
| D3 |  | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 0.3989 | 0.2889 | 0.1739 | -0.0400 | -0.0010 |
| D3 |  | ols | default | 0.4007 | 0.2899 | 0.1664 | -0.0382 | -0.0009 |
| D3 |  | ridge | alpha=100 | 0.4007 | 0.2899 | 0.1664 | -0.0382 | -0.0009 |
| D3 |  | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.3992 | 0.2892 | 0.1728 | -0.0397 | -0.0010 |
| D2 | 3 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.3993 | 0.2879 | 0.1723 | -0.0396 | -0.0003 |
| D2 | 3 | lasso | alpha=0.0001 | 0.4013 | 0.2898 | 0.1640 | -0.0376 | -0.0003 |
| D2 | 3 | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 0.3997 | 0.2881 | 0.1706 | -0.0392 | -0.0002 |
| D2 | 3 | ols | default | 0.4013 | 0.2898 | 0.1640 | -0.0376 | -0.0003 |
| D2 | 3 | ridge | alpha=0.1 | 0.4013 | 0.2898 | 0.1640 | -0.0376 | -0.0003 |
| D2 | 3 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.3999 | 0.2883 | 0.1697 | -0.0390 | -0.0003 |
| D2 | 5 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.3994 | 0.2880 | 0.1720 | -0.0395 | -0.0002 |
| D2 | 5 | lasso | alpha=0.0001 | 0.4013 | 0.2898 | 0.1642 | -0.0377 | -0.0003 |
| D2 | 5 | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 0.3996 | 0.2882 | 0.1711 | -0.0393 | -0.0003 |
| D2 | 5 | ols | default | 0.4013 | 0.2899 | 0.1642 | -0.0377 | -0.0003 |
| D2 | 5 | ridge | alpha=0.1 | 0.4013 | 0.2899 | 0.1642 | -0.0377 | -0.0003 |
| D2 | 5 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.3999 | 0.2884 | 0.1698 | -0.0390 | -0.0003 |
| D2 | 8 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.05 | 0.3994 | 0.2883 | 0.1718 | -0.0395 | -0.0002 |
| D2 | 8 | lasso | alpha=0.0001 | 0.4012 | 0.2898 | 0.1646 | -0.0377 | -0.0004 |
| D2 | 8 | lgbm | learning_rate=0.05,min_child_samples=100,num_leaves=31 | 0.3997 | 0.2884 | 0.1707 | -0.0392 | -0.0002 |
| D2 | 8 | ols | default | 0.4012 | 0.2898 | 0.1646 | -0.0377 | -0.0004 |
| D2 | 8 | ridge | alpha=0.1 | 0.4012 | 0.2898 | 0.1646 | -0.0377 | -0.0004 |
| D2 | 8 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.4000 | 0.2887 | 0.1696 | -0.0389 | -0.0002 |
| D2 | 10 | catboost | depth=6,l2_leaf_reg=3,learning_rate=0.03 | 0.3994 | 0.2883 | 0.1721 | -0.0395 | -0.0002 |
| D2 | 10 | lasso | alpha=0.0001 | 0.4011 | 0.2898 | 0.1650 | -0.0379 | -0.0005 |
| D2 | 10 | lgbm | learning_rate=0.05,min_child_samples=100,num_leaves=31 | 0.3995 | 0.2885 | 0.1717 | -0.0395 | -0.0005 |
| D2 | 10 | ols | default | 0.4011 | 0.2898 | 0.1650 | -0.0379 | -0.0005 |
| D2 | 10 | ridge | alpha=0.1 | 0.4011 | 0.2898 | 0.1650 | -0.0379 | -0.0005 |
| D2 | 10 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.3997 | 0.2886 | 0.1707 | -0.0392 | -0.0005 |

### 全部模型族上的暂定选择（预注册规则，τ = 0.5%，只用验证 RMSE）

- **K（只在 D2 内部比较，取各模型最低）**：R(K) = K=3: 0.3993，K=5: 0.3994，K=8: 0.3994，K=10: 0.3994；容忍上限 0.4013。全部 K 在容忍范围内，按最小 K 规则得 **K\* = 3**。
- **实验**：R(D1) = 0.3996，R(D3) = 0.3985，R(D2, K\*=3) = 0.3993；容忍上限 0.4005；在容忍范围内：D1, D3, D2；按 D1 → D3 → D2 取第一个，暂定 **E\* = D1**（不采用画像与聚类）。
- **含义**：选择 D1 不是因为它的验证 RMSE 最低（最低为 D3）；相对 D1 的 RMSE 变化为 D3 -0.27%，D2（K*=3） -0.07%，未超过预注册的 0.5% 实用容忍度。这不表示画像或簇没有信息。
- **模型**：D1 内验证 RMSE 最低的是 catboost depth=8,l2_leaf_reg=3,learning_rate=0.03（RMSE 0.3996）。这是本次所含模型族上的暂定配置，不是官方 C_final（未运行历史锚点与 T∪V 重训）。

### 按模型族的同规则结果（design M7 第 7 条）

| 模型族 | K* | E* | 保留结论 | 模型 | 超参数 | RMSE |
|---|---:|---|---|---|---|---:|
| 线性（OLS/Ridge/Lasso） | 3 | D1 | 不采用画像与聚类 | lasso | alpha=0.0001 | 0.4016 |
| LightGBM | 3 | D1 | 不采用画像与聚类 | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 0.3999 |
| XGBoost | 3 | D1 | 不采用画像与聚类 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.4002 |
| CatBoost | 3 | D1 | 不采用画像与聚类 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.3996 |
| 树模型（三类合并） | 3 | D1 | 不采用画像与聚类 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.3996 |

### 树模型早停记录（各实验 × K × 模型的最优网格点）

| 实验 | K | 模型 | 超参数 | 最佳树数 | 实际运行轮数 | 停止原因 | 触及上限 |
|---|---|---|---|---:|---:|---|---|
| D1 |  | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 2628 | 2795 | patience | 否 |
| D1 |  | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 1849 | 2016 | patience | 否 |
| D1 |  | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 940 | 1107 | patience | 否 |
| D3 |  | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 2101 | 2268 | patience | 否 |
| D3 |  | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 1809 | 1976 | patience | 否 |
| D3 |  | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 520 | 687 | patience | 否 |
| D2 | 3 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 1977 | 2144 | patience | 否 |
| D2 | 3 | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 1688 | 1855 | patience | 否 |
| D2 | 3 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 755 | 922 | patience | 否 |
| D2 | 5 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 2578 | 2745 | patience | 否 |
| D2 | 5 | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 1629 | 1796 | patience | 否 |
| D2 | 5 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 700 | 867 | patience | 否 |
| D2 | 8 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.05 | 1699 | 1799 | patience | 否 |
| D2 | 8 | lgbm | learning_rate=0.05,min_child_samples=100,num_leaves=31 | 972 | 1072 | patience | 否 |
| D2 | 8 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 571 | 738 | patience | 否 |
| D2 | 10 | catboost | depth=6,l2_leaf_reg=3,learning_rate=0.03 | 3333 | 3334 | max_rounds | 是 |
| D2 | 10 | lgbm | learning_rate=0.05,min_child_samples=100,num_leaves=31 | 1003 | 1103 | patience | 否 |
| D2 | 10 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 746 | 913 | patience | 否 |

全部网格点中触及上限的个数（按模型 × 学习率）：catboost lr=0.03: 5/12；catboost lr=0.05: 6/12；catboost lr=0.1: 5/12；lgbm lr=0.03: 0/24；lgbm lr=0.05: 0/24；lgbm lr=0.1: 0/24；xgb lr=0.03: 0/12；xgb lr=0.05: 0/12；xgb lr=0.1: 0/12。

### 相对 D1 的增量与 DM-NW 检验（探索性）

| 实验 | K | 模型 | ΔRMSE vs D1 | 相对变化 | R²_OOS（相对 MA22） | DM-NW 统计量 | p 值（探索性） |
|---|---|---|---:|---:|---:|---:|---:|
| D2 | 3 | catboost | -0.00028 | -0.07% | 0.1723 | -1.89 | 0.059 |
| D2 | 5 | catboost | -0.00020 | -0.05% | 0.1720 | -1.47 | 0.141 |
| D2 | 8 | catboost | -0.00016 | -0.04% | 0.1718 | -1.32 | 0.188 |
| D2 | 10 | catboost | -0.00023 | -0.06% | 0.1721 | -1.12 | 0.264 |
| D2 | 3 | lasso | -0.00027 | -0.07% | 0.1640 | -3.37 | <0.001 |
| D2 | 5 | lasso | -0.00033 | -0.08% | 0.1642 | -3.64 | <0.001 |
| D2 | 8 | lasso | -0.00042 | -0.10% | 0.1646 | -5.34 | <0.001 |
| D2 | 10 | lasso | -0.00053 | -0.13% | 0.1650 | -5.86 | <0.001 |
| D2 | 3 | lgbm | -0.00020 | -0.05% | 0.1706 | -1.69 | 0.091 |
| D2 | 5 | lgbm | -0.00033 | -0.08% | 0.1711 | -2.60 | 0.009 |
| D2 | 8 | lgbm | -0.00024 | -0.06% | 0.1707 | -1.38 | 0.167 |
| D2 | 10 | lgbm | -0.00048 | -0.12% | 0.1717 | -2.13 | 0.033 |
| D2 | 3 | ols | -0.00027 | -0.07% | 0.1640 | -3.41 | <0.001 |
| D2 | 5 | ols | -0.00033 | -0.08% | 0.1642 | -3.64 | <0.001 |
| D2 | 8 | ols | -0.00042 | -0.10% | 0.1646 | -5.26 | <0.001 |
| D2 | 10 | ols | -0.00053 | -0.13% | 0.1650 | -5.71 | <0.001 |
| D2 | 3 | ridge | -0.00027 | -0.07% | 0.1640 | -3.41 | <0.001 |
| D2 | 5 | ridge | -0.00033 | -0.08% | 0.1642 | -3.64 | <0.001 |
| D2 | 8 | ridge | -0.00042 | -0.10% | 0.1646 | -5.26 | <0.001 |
| D2 | 10 | ridge | -0.00053 | -0.13% | 0.1650 | -5.71 | <0.001 |
| D2 | 3 | xgb | -0.00025 | -0.06% | 0.1697 | -2.43 | 0.015 |
| D2 | 5 | xgb | -0.00028 | -0.07% | 0.1698 | -2.44 | 0.015 |
| D2 | 8 | xgb | -0.00022 | -0.05% | 0.1696 | -1.25 | 0.213 |
| D2 | 10 | xgb | -0.00050 | -0.12% | 0.1707 | -2.67 | 0.008 |
| D3 |  | catboost | -0.00106 | -0.27% | 0.1755 | -2.35 | 0.019 |
| D3 |  | lasso | -0.00091 | -0.23% | 0.1667 | -3.19 | 0.001 |
| D3 |  | lgbm | -0.00102 | -0.25% | 0.1739 | -2.18 | 0.029 |
| D3 |  | ols | -0.00086 | -0.22% | 0.1664 | -3.48 | <0.001 |
| D3 |  | ridge | -0.00086 | -0.22% | 0.1664 | -3.45 | <0.001 |
| D3 |  | xgb | -0.00099 | -0.25% | 0.1728 | -2.34 | 0.019 |

### 画像可用性（行级，评估样本）

| 期间 | 状态 | 行数 | 占比 |
|---|---|---:|---:|
| train | assigned | 1032738 | 0.9639 |
| train | insufficient_history | 36353 | 0.0339 |
| train | interval_break | 2309 | 0.0022 |
| train | market_mismatch | 27 | 0.0000 |
| train | not_listed | 11 | 0.0000 |
| valid | assigned | 185682 | 0.9967 |
| valid | insufficient_history | 371 | 0.0020 |
| valid | interval_break | 230 | 0.0012 |
| valid | not_listed | 5 | 0.0000 |

## NASDAQ

### 验证集指标（每个实验 × K × 模型取验证 RMSE 最优超参数）

| 实验 | K | 模型 | 超参数 | RMSE | MAE | R²_OOS（相对 MA22） | ΔRMSE vs MA22 | ΔRMSE vs D1 |
|---|---|---|---|---:|---:|---:|---:|---:|
| baseline |  | har | default | 0.6801 | 0.4404 | 0.1471 | -0.0563 |  |
| baseline |  | ma22 | default | 0.7364 | 0.4816 | 0.0000 | 0.0000 |  |
| baseline |  | naive_last | default | 0.8437 | 0.5434 | -0.3127 | 0.1073 |  |
| D1 |  | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.6645 | 0.4319 | 0.1858 | -0.0719 |  |
| D1 |  | lasso | alpha=0.0001 | 0.6695 | 0.4337 | 0.1735 | -0.0669 |  |
| D1 |  | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=127 | 0.6641 | 0.4317 | 0.1867 | -0.0723 |  |
| D1 |  | ols | default | 0.6695 | 0.4338 | 0.1735 | -0.0669 |  |
| D1 |  | ridge | alpha=0.1 | 0.6695 | 0.4338 | 0.1735 | -0.0669 |  |
| D1 |  | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.6641 | 0.4316 | 0.1867 | -0.0723 |  |
| D3 |  | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.6622 | 0.4307 | 0.1914 | -0.0742 | -0.0023 |
| D3 |  | lasso | alpha=0.001 | 0.6670 | 0.4324 | 0.1796 | -0.0694 | -0.0025 |
| D3 |  | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 0.6621 | 0.4308 | 0.1917 | -0.0743 | -0.0020 |
| D3 |  | ols | default | 0.6670 | 0.4325 | 0.1796 | -0.0694 | -0.0025 |
| D3 |  | ridge | alpha=1000 | 0.6670 | 0.4325 | 0.1796 | -0.0694 | -0.0025 |
| D3 |  | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.6621 | 0.4306 | 0.1917 | -0.0743 | -0.0020 |
| D2 | 3 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.6632 | 0.4312 | 0.1890 | -0.0732 | -0.0013 |
| D2 | 3 | lasso | alpha=0.0001 | 0.6681 | 0.4331 | 0.1769 | -0.0683 | -0.0014 |
| D2 | 3 | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 0.6631 | 0.4314 | 0.1892 | -0.0733 | -0.0010 |
| D2 | 3 | ols | default | 0.6681 | 0.4331 | 0.1769 | -0.0683 | -0.0014 |
| D2 | 3 | ridge | alpha=0.1 | 0.6681 | 0.4331 | 0.1769 | -0.0683 | -0.0014 |
| D2 | 3 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.6630 | 0.4313 | 0.1894 | -0.0734 | -0.0011 |
| D2 | 5 | catboost | depth=6,l2_leaf_reg=3,learning_rate=0.05 | 0.6634 | 0.4318 | 0.1886 | -0.0731 | -0.0011 |
| D2 | 5 | lasso | alpha=0.0001 | 0.6677 | 0.4328 | 0.1779 | -0.0687 | -0.0018 |
| D2 | 5 | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 0.6629 | 0.4313 | 0.1896 | -0.0735 | -0.0012 |
| D2 | 5 | ols | default | 0.6677 | 0.4328 | 0.1779 | -0.0687 | -0.0018 |
| D2 | 5 | ridge | alpha=100 | 0.6677 | 0.4328 | 0.1779 | -0.0687 | -0.0018 |
| D2 | 5 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.6630 | 0.4312 | 0.1895 | -0.0734 | -0.0011 |
| D2 | 8 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.6629 | 0.4313 | 0.1898 | -0.0735 | -0.0016 |
| D2 | 8 | lasso | alpha=0.0001 | 0.6674 | 0.4327 | 0.1786 | -0.0690 | -0.0021 |
| D2 | 8 | lgbm | learning_rate=0.05,min_child_samples=100,num_leaves=31 | 0.6627 | 0.4312 | 0.1902 | -0.0737 | -0.0015 |
| D2 | 8 | ols | default | 0.6674 | 0.4327 | 0.1786 | -0.0690 | -0.0021 |
| D2 | 8 | ridge | alpha=100 | 0.6674 | 0.4327 | 0.1786 | -0.0690 | -0.0021 |
| D2 | 8 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.6625 | 0.4309 | 0.1907 | -0.0739 | -0.0016 |
| D2 | 10 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.6627 | 0.4312 | 0.1901 | -0.0737 | -0.0017 |
| D2 | 10 | lasso | alpha=0.0001 | 0.6673 | 0.4326 | 0.1788 | -0.0691 | -0.0022 |
| D2 | 10 | lgbm | learning_rate=0.05,min_child_samples=100,num_leaves=31 | 0.6625 | 0.4310 | 0.1907 | -0.0739 | -0.0017 |
| D2 | 10 | ols | default | 0.6673 | 0.4326 | 0.1788 | -0.0691 | -0.0022 |
| D2 | 10 | ridge | alpha=1000 | 0.6673 | 0.4326 | 0.1788 | -0.0691 | -0.0022 |
| D2 | 10 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.6624 | 0.4308 | 0.1909 | -0.0740 | -0.0017 |

### 全部模型族上的暂定选择（预注册规则，τ = 0.5%，只用验证 RMSE）

- **K（只在 D2 内部比较，取各模型最低）**：R(K) = K=3: 0.6630，K=5: 0.6629，K=8: 0.6625，K=10: 0.6624；容忍上限 0.6657。全部 K 在容忍范围内，按最小 K 规则得 **K\* = 3**（误差最低为 K=10，RMSE 0.6624）。
- **实验**：R(D1) = 0.6641，R(D3) = 0.6621，R(D2, K\*=3) = 0.6630；容忍上限 0.6654；在容忍范围内：D1, D3, D2；按 D1 → D3 → D2 取第一个，暂定 **E\* = D1**（不采用画像与聚类）。
- **含义**：选择 D1 不是因为它的验证 RMSE 最低（最低为 D3）；相对 D1 的 RMSE 变化为 D3 -0.30%，D2（K*=3） -0.17%，未超过预注册的 0.5% 实用容忍度。这不表示画像或簇没有信息。
- **模型**：D1 内验证 RMSE 最低的是 xgb learning_rate=0.03,max_depth=8,min_child_weight=100（RMSE 0.6641）。这是本次所含模型族上的暂定配置，不是官方 C_final（未运行历史锚点与 T∪V 重训）。

### 按模型族的同规则结果（design M7 第 7 条）

| 模型族 | K* | E* | 保留结论 | 模型 | 超参数 | RMSE |
|---|---:|---|---|---|---|---:|
| 线性（OLS/Ridge/Lasso） | 3 | D1 | 不采用画像与聚类 | ols | default | 0.6695 |
| LightGBM | 3 | D1 | 不采用画像与聚类 | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=127 | 0.6641 |
| XGBoost | 3 | D1 | 不采用画像与聚类 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.6641 |
| CatBoost | 3 | D1 | 不采用画像与聚类 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 0.6645 |
| 树模型（三类合并） | 3 | D1 | 不采用画像与聚类 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 0.6641 |

### 树模型早停记录（各实验 × K × 模型的最优网格点）

| 实验 | K | 模型 | 超参数 | 最佳树数 | 实际运行轮数 | 停止原因 | 触及上限 |
|---|---|---|---|---:|---:|---|---|
| D1 |  | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 1300 | 1467 | patience | 否 |
| D1 |  | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=127 | 255 | 422 | patience | 否 |
| D1 |  | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 218 | 385 | patience | 否 |
| D3 |  | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 1469 | 1636 | patience | 否 |
| D3 |  | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 1189 | 1356 | patience | 否 |
| D3 |  | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 205 | 372 | patience | 否 |
| D2 | 3 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 1625 | 1792 | patience | 否 |
| D2 | 3 | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 1387 | 1554 | patience | 否 |
| D2 | 3 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 247 | 414 | patience | 否 |
| D2 | 5 | catboost | depth=6,l2_leaf_reg=3,learning_rate=0.05 | 863 | 963 | patience | 否 |
| D2 | 5 | lgbm | learning_rate=0.03,min_child_samples=100,num_leaves=31 | 1076 | 1243 | patience | 否 |
| D2 | 5 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 268 | 435 | patience | 否 |
| D2 | 8 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 1244 | 1411 | patience | 否 |
| D2 | 8 | lgbm | learning_rate=0.05,min_child_samples=100,num_leaves=31 | 688 | 788 | patience | 否 |
| D2 | 8 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 216 | 383 | patience | 否 |
| D2 | 10 | catboost | depth=8,l2_leaf_reg=3,learning_rate=0.03 | 1245 | 1412 | patience | 否 |
| D2 | 10 | lgbm | learning_rate=0.05,min_child_samples=100,num_leaves=31 | 743 | 843 | patience | 否 |
| D2 | 10 | xgb | learning_rate=0.03,max_depth=8,min_child_weight=100 | 223 | 390 | patience | 否 |

全部网格点中触及上限的个数（按模型 × 学习率）：catboost lr=0.03: 0/12；catboost lr=0.05: 0/12；catboost lr=0.1: 0/12；lgbm lr=0.03: 0/24；lgbm lr=0.05: 0/24；lgbm lr=0.1: 0/24；xgb lr=0.03: 0/12；xgb lr=0.05: 0/12；xgb lr=0.1: 0/12。

### 相对 D1 的增量与 DM-NW 检验（探索性）

| 实验 | K | 模型 | ΔRMSE vs D1 | 相对变化 | R²_OOS（相对 MA22） | DM-NW 统计量 | p 值（探索性） |
|---|---|---|---:|---:|---:|---:|---:|
| D2 | 3 | catboost | -0.00128 | -0.19% | 0.1890 | -3.12 | 0.002 |
| D2 | 5 | catboost | -0.00111 | -0.17% | 0.1886 | -1.74 | 0.082 |
| D2 | 8 | catboost | -0.00160 | -0.24% | 0.1898 | -3.06 | 0.002 |
| D2 | 10 | catboost | -0.00173 | -0.26% | 0.1901 | -3.27 | 0.001 |
| D2 | 3 | lasso | -0.00139 | -0.21% | 0.1769 | -7.12 | <0.001 |
| D2 | 5 | lasso | -0.00176 | -0.26% | 0.1779 | -6.07 | <0.001 |
| D2 | 8 | lasso | -0.00206 | -0.31% | 0.1786 | -7.11 | <0.001 |
| D2 | 10 | lasso | -0.00215 | -0.32% | 0.1788 | -7.09 | <0.001 |
| D2 | 3 | lgbm | -0.00101 | -0.15% | 0.1892 | -1.81 | 0.070 |
| D2 | 5 | lgbm | -0.00120 | -0.18% | 0.1896 | -2.30 | 0.021 |
| D2 | 8 | lgbm | -0.00145 | -0.22% | 0.1902 | -2.52 | 0.012 |
| D2 | 10 | lgbm | -0.00166 | -0.25% | 0.1907 | -2.69 | 0.007 |
| D2 | 3 | ols | -0.00139 | -0.21% | 0.1769 | -7.12 | <0.001 |
| D2 | 5 | ols | -0.00176 | -0.26% | 0.1779 | -6.06 | <0.001 |
| D2 | 8 | ols | -0.00206 | -0.31% | 0.1786 | -7.08 | <0.001 |
| D2 | 10 | ols | -0.00215 | -0.32% | 0.1788 | -7.05 | <0.001 |
| D2 | 3 | ridge | -0.00139 | -0.21% | 0.1769 | -7.12 | <0.001 |
| D2 | 5 | ridge | -0.00176 | -0.26% | 0.1779 | -6.06 | <0.001 |
| D2 | 8 | ridge | -0.00206 | -0.31% | 0.1786 | -7.07 | <0.001 |
| D2 | 10 | ridge | -0.00216 | -0.32% | 0.1788 | -6.95 | <0.001 |
| D2 | 3 | xgb | -0.00110 | -0.17% | 0.1894 | -2.56 | 0.010 |
| D2 | 5 | xgb | -0.00111 | -0.17% | 0.1895 | -2.59 | 0.010 |
| D2 | 8 | xgb | -0.00162 | -0.24% | 0.1907 | -3.15 | 0.002 |
| D2 | 10 | xgb | -0.00171 | -0.26% | 0.1909 | -3.27 | 0.001 |
| D3 |  | catboost | -0.00227 | -0.34% | 0.1914 | -3.70 | <0.001 |
| D3 |  | lasso | -0.00247 | -0.37% | 0.1796 | -6.69 | <0.001 |
| D3 |  | lgbm | -0.00204 | -0.31% | 0.1917 | -2.61 | 0.009 |
| D3 |  | ols | -0.00245 | -0.37% | 0.1796 | -7.23 | <0.001 |
| D3 |  | ridge | -0.00247 | -0.37% | 0.1796 | -7.04 | <0.001 |
| D3 |  | xgb | -0.00201 | -0.30% | 0.1917 | -3.21 | 0.001 |

### 画像可用性（行级，评估样本）

| 期间 | 状态 | 行数 | 占比 |
|---|---|---:|---:|
| train | assigned | 1476143 | 0.9624 |
| train | insufficient_history | 56856 | 0.0371 |
| train | interval_break | 811 | 0.0005 |
| train | market_mismatch | 6 | 0.0000 |
| train | not_listed | 17 | 0.0000 |
| valid | assigned | 247337 | 0.9926 |
| valid | insufficient_history | 1371 | 0.0055 |
| valid | interval_break | 465 | 0.0019 |
| valid | not_listed | 13 | 0.0001 |

## 与此前部分实验的复现检查（只报告）

- 对照：`partial-ce8a17618d07`；共同单元格 126 个（市场 × 实验 × K × 模型 × 超参数）。
- RMSE 最大绝对差 4.98e-11，MAE 最大绝对差 4.85e-11；行数不一致的单元格 0 个。
- 代码提交与配置文件不同（新增树模型登记），不承诺逐位一致；差异明细见 reproduction.csv。

## 需要说明的偏差与变更

- **早停乐观偏差**：树模型在 V 上提前停止，又在 V 上比较，因此树模型的验证 RMSE 含轻微乐观偏差。树模型族内 D1/D2/D3 与 K 的比较中大致抵消；跨模型族比较（树对线性、上表“模型”一步）中不抵消，应谨慎解读。
- **网格变更披露**：原设计树模型网格 ≤ 4 点、单一学习率 0.05；2026-11-28 在任何树模型运行之前改为结构网格 × 学习率 {0.03, 0.05, 0.10}，上限轮数与耐心按 1/lr 缩放（design M6/M7b）。
- 触及上限只记录、不延长、不调学习率；最佳树数不按样本量缩放（后续重训固定树数）。

## 验证集检验的性质：探索性

- DM-NW 检验在 V 上进行（117 个交易日）；V 同时用于早停、超参数、K 与实验选择，且多组比较未校正。p 值只具探索性，不参与任何选择；“不显著”不写成“等效”，“显著”也不等于超过实用容忍度。
- 确认性评估只在测试集上进行一次；测试集尚未评估，继续隔离。

## 严格性边界

- 由构造保证：预处理、聚类与模型参数只用 T 拟合；V 只用于早停、打分与暂定选择；测试集的行在读取时即被过滤。读取方式：daily/<market>/<year>.parquet: files starting on/after test_start are not opened; other files are read with pyarrow filters [date < test_start], so test rows are dropped before any pandas frame exists (a straddling file is still physically read). profiles.parquet: pyarrow filter month < month(test_start). After reading, max(date) < test_start is asserted.
- 未由构造保证：候选空间与定义（特征列表、窗口、画像阈值、K、τ、网格与学习率、选择规则）是在看过全期数据摘要后设计的，已在运行前提交；线性部分的 V 结果在树模型网格登记前已被查看（见此前部分实验的 viewing.json）；A1 假设；`research_included_pit` 当日标签条件；数据快照。
- 训练集内的聚类指派属样本内拟合，不作为样本外证据。
- 首次查看本次验证指标的时间：未记录（研究者决定不运行 `view`；首次查看时间不作为发布条件）。

