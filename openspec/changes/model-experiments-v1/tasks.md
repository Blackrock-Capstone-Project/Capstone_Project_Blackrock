## 0. 部分实验：基准与线性模型初步验证（design M10；不替代下列原任务）

- [x] 0.1 `experiments/daily_v1_prelim.toml`（`extends` 完整配置，只缩小范围）；继承与覆盖校验；`run_kind` 进入 run_id；`Data/experiments/partial/<run_id>/`
- [x] 0.2 读取时按日期限制在 T、V（不打开 2026 分区，跨界分区行过滤，读入后断言）；测试：扰动 S 行不改变结果
- [ ] 0.3 测试通过后提交代码，再运行：NYSE、Nasdaq × {naive_last, MA22, HAR, D1/D3 × OLS/Ridge/Lasso, D2 × K∈{3,5,8,10} × OLS/Ridge/Lasso}，T 拟合、V 打分
- [ ] 0.4 `view` 记录首次查看验证指标的实际时间；线性模型族内暂定 K*、E*
- [ ] 0.5 `publish` 汇总结果到 `results/partial-<run_id>/`（不含行级产物）并本地提交

## 1. 配置与数据

- [x] 1.1 `requirements.txt` 固定 scikit-learn、lightgbm、xgboost、catboost 版本；建立 `auction_models/` 与 `experiments/daily_v1.toml`、`intraday_v1.toml`（候选空间、网格、锚点、回退方案在首次运行前提交）
- [x] 1.2 `experiment.py`：解析、字典与 stage 校验、列清单哈希、run_id、未提交改动拒绝
- [ ] 1.3 `data.py`：评估样本、样本哈希、切分、锚点与季度折 （进度：评估样本、样本哈希、切分已完成；锚点与季度折未实现）
- [x] 1.4 测试：未列出数值列不影响预测、stage 错误报错、D1/D2/D3 样本哈希相同

## 2. 预处理与聚类

- [x] 2.1 `preprocess.py`：窗口内拟合的 winsorize、标准化、中位数填补与缺失指示、one-hot
- [x] 2.2 `cluster.py`：拟合样本、预处理、K-means、编号、artifact、月度指派、`unassigned`
- [x] 2.3 测试：窗口外扰动不改参数、月内归属不变、转板与新股 unassigned、类别全集固定、重复拟合一致

## 3. 模型与流水线

- [ ] 3.1 `models.py`：naive_last、MA22、HAR 与六类模型统一接口（类别编码按模型族） （进度：naive_last、MA22、HAR、OLS、Ridge、Lasso 已完成；三类树模型未实现，调用时报 NotImplementedError）
- [ ] 3.2 `pipeline.py`：`fit_daily(config, 窗口)` 为唯一拟合入口 （进度：线性模型族的 `fit_daily` 已完成；树模型原生类别编码未接入）
- [ ] 3.3 `selection.py`：超参数、K（τ=0.5%，最小 K）、实验（τ，D1→D3→D2）、模型规则；DM-NW 仅报告；每次选择写入 `selection/<anchor>.json` （进度：选择规则已实现，并在线性模型族内运行，写入 `selection.json`；按锚点的 `selection/<anchor>.json` 未实现）
- [ ] 3.4 测试：测试期标签扰动不改变选择与预测；同实验各模型列一致 （进度：线性部分已覆盖——扰动 S 行不改变结果、同实验各模型列清单哈希相同；树模型未覆盖）

## 4. 滚动原点与盘中

- [ ] 4.1 `stage2.py`：锚点选择、walk-forward 折、`yD_hat` 生成；记录首锚点耗时，按 12 小时预算公式写 `selection/schedule.json` 并决定是否回退年度日程；每条 `yD_hat` 记录 anchor、config_id、train_cutoff 等
- [ ] 4.2 g_b：B0、B1、I0（线性、LGBM），按市场与检查点；训练/选择/最终时序
- [ ] 4.3 测试：折隔离（扰动 Q 起点后数据不改前折）、配置来自不晚于 Q 的锚点、拒绝样本内 `yD_hat`

## 5. 评估与报告

- [ ] 5.1 `evaluate.py`：指标、DM-NW、分组、增量表、重要性 （进度：指标、DM-NW、分组、增量表、标准化系数已完成；树模型重要性 gain/SHAP 未做）
- [ ] 5.2 聚类诊断：规模、中心、转移率、种子 ARI、轮廓、unassigned、相关矩阵、η² 与市值交叉表、重测可靠性 （进度：重测可靠性以外的各项已完成）
- [ ] 5.3 `report.md` 含严格性边界一节 （进度：部分实验的 report.md 已含严格性边界一节；完整实验报告未做）
- [ ] 5.4 相同 run_id 重跑逐位一致 （进度：合成数据上，同输入、同代码重跑的 artifact 与预测逐位一致；完整实验未验证）

## 6. 正式运行与文档

- [ ] 6.1 提交配置后运行日频选择（含锚点）、日频最终、walk-forward 与 g_b
- [ ] 6.2 测试集一次评估；按市场、模型族、样本表述 D1/D2/D3 结论
- [ ] 6.3 同步 `MODEL_FRAMEWORK.md`、`docs/KMEANS_RESEARCH_AND_DESIGN_BRIEF.md`、README
