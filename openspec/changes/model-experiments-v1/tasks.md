## 0. 部分实验：基准与线性模型初步验证（design M10；不替代下列原任务）

- [x] 0.1 `experiments/daily_v1_prelim.toml`（`extends` 完整配置，只缩小范围）；继承与覆盖校验；`run_kind` 进入 run_id；`Data/experiments/partial/<run_id>/`
- [x] 0.2 读取时按日期限制在 T、V（不打开 2026 分区，跨界分区行过滤，读入后断言）；测试：扰动 S 行不改变结果
- [x] 0.3 测试通过后提交代码，再运行：NYSE、Nasdaq × {naive_last, MA22, HAR, D1/D3 × OLS/Ridge/Lasso, D2 × K∈{3,5,8,10} × OLS/Ridge/Lasso}，T 拟合、V 打分
- [x] 0.4 `view` 记录首次查看验证指标的实际时间；线性模型族内暂定 K*、E*
- [x] 0.5 `publish` 汇总结果到 `results/partial-<run_id>/`（不含行级产物）并本地提交

## 1. 配置与数据

- [x] 1.1 `requirements.txt` 固定 scikit-learn、lightgbm、xgboost、catboost 版本；建立 `auction_models/` 与 `experiments/daily_v1.toml`、`intraday_v1.toml`（候选空间、网格、锚点、回退方案在首次运行前提交）
- [x] 1.2 `experiment.py`：解析、字典与 stage 校验、列清单哈希、run_id、未提交改动拒绝
- [ ] 1.3 `data.py`：评估样本、样本哈希、切分、锚点与季度折 （进度：评估样本、样本哈希、切分已完成；锚点与季度折未实现）
- [x] 1.4 测试：未列出数值列不影响预测、stage 错误报错、D1/D2/D3 样本哈希相同
- [x] 1.5 树模型预登记（design M7b，任何树模型运行前提交）：`daily_v1.toml` 各树模型改为结构网格 × `learning_rate = [0.03, 0.05, 0.10]`，`max_rounds`/`patience` 由 `100/lr`、`5/lr` 规则生成（配置中写规则或展开值并校验一致）；CatBoost `one_hot_max_size`（≥ 11）与 `boosting_type`；LightGBM `deterministic` 与 `force_row_wise`/`force_col_wise`；各库线程数；运行时间中位估计比例。配置解析校验这些键；`dow` 类别全集登记在配置中
- [x] 1.6 运行时间预期与进度（design M7c）：工作单元展开与 `plan.json`；`estimate` 子命令（训练窗口、固定少量轮数、无 eval set、不输出指标）与 `timing_calibration.json`；`progress.jsonl` 与控制台进度（已完成/总数、已用、剩余估计，按库校正）；单元级落盘与续跑；测试：进度输出不含指标与早停量、中断续跑结果逐位一致

## 2. 预处理与聚类

- [x] 2.1 `preprocess.py`：窗口内拟合的 winsorize、标准化、中位数填补与缺失指示、one-hot
- [x] 2.2 `cluster.py`：拟合样本、预处理、K-means、编号、artifact、月度指派、`unassigned`
- [x] 2.3 测试：窗口外扰动不改参数、月内归属不变、转板与新股 unassigned、类别全集固定、重复拟合一致

## 3. 模型与流水线

- [x] 3.1 `models.py`：naive_last、MA22、HAR 与六类模型统一接口（类别编码按模型族）。树模型按 design M7b：早停拟合（早停集 = 内部验证，log RMSE）与固定树数拟合两种模式；`best_n_trees` 1-based 统一换算；记录 `n_rounds_run`、`best_n_trees`、`stop_reason`、`hit_cap`；确定性参数
- [x] 3.2 `pipeline.py`：`fit_daily(config, 窗口)` 为唯一拟合入口。树模型路径：`cluster_id`、`dow` 以原生类别传入，类别全集来自配置与 artifact；超出全集报错；CatBoost 阈值断言与 `unassigned` 字符串类别；画像 NaN 直接传入
- [ ] 3.3 `selection.py`：超参数、K（τ=0.5%，最小 K）、实验（τ，D1→D3→D2）、模型规则；DM-NW 仅报告；每次选择写入 `selection/<anchor>.json` （进度：选择规则已实现，并在线性模型族内运行，写入 `selection.json`；按锚点的 `selection/<anchor>.json` 未实现）
- [x] 3.4 测试：测试期标签扰动不改变选择与预测；同实验各模型列一致 （线性：`test_models_partial`；树模型：`test_models_trees`）。树模型另测：上限与耐心两种停止的记录、`best_n_trees` 截断预测与各库最佳模型一致、重训不传 eval set 且树数等于冻结值、全集内缺失类别允许、超出全集报错（三个库）、CatBoost 阈值断言、保存后重新加载预测逐位一致
- [x] 3.5 部分实验二：树模型 T→V（design M10 机制）：在 1.5、1.6 与树模型测试提交后，以子配置运行 NYSE、Nasdaq × {D1、D3、D2 × K∈{3,5,8,10}} × {LightGBM, XGBoost, CatBoost} × 全网格，T 拟合、V 打分；运行前打印预计耗时；`view` 记录首次查看树模型验证指标的时间；与第一次部分实验的线性结果合并，给出全部模型族的暂定 K*、E*（仍为暂定，非 C_final）；`publish` 并披露早停乐观偏差与网格变更（完成：run `0a4cd62dcdd6`，耗时 1h04m，已发布到 `results/partial-0a4cd62dcdd6/`。研究者决定不运行 `view`，首次查看时间未记录，README、report 与 LIMITATIONS 中已披露。暂定结果：两市场 E* = D1，K* = 3；NYSE 选 CatBoost，Nasdaq 选 XGBoost；三个树模型库之间的差距 < τ；树模型优于线性模型约 0.5–0.8%，含跨族早停乐观偏差）

## 4. 滚动原点与盘中

- [ ] 4.1 `stage2.py`：锚点选择、walk-forward 折、`yD_hat` 生成；记录首锚点耗时，按 12 小时预算公式写 `selection/schedule.json` 并决定是否回退年度日程；每条 `yD_hat` 记录 anchor、config_id、train_cutoff 等
- [ ] 4.2 g_b：B0、B1、I0（线性、LGBM），按市场与检查点；训练/选择/最终时序
- [ ] 4.3 测试：折隔离（扰动 Q 起点后数据不改前折）、配置来自不晚于 Q 的锚点、拒绝样本内 `yD_hat`

## 5. 评估与报告

- [ ] 5.1 `evaluate.py`：指标、DM-NW、分组、增量表、重要性 （进度：指标、DM-NW、分组、增量表、标准化系数已完成；树模型重要性 gain/SHAP 未做）
- [ ] 5.2 聚类诊断：规模、中心、转移率、种子 ARI、轮廓、unassigned、相关矩阵、η² 与市值交叉表、重测可靠性 （进度：重测可靠性以外的各项已完成）
- [ ] 5.3 `report.md` 含严格性边界一节 （进度：部分实验的 report.md 已含严格性边界一节；完整实验报告未做）
- [ ] 5.4 相同 run_id 重跑逐位一致 （进度：合成数据上，同输入、同代码重跑的 artifact 与预测逐位一致；完整实验未验证）。补充：`run.json` 记录库版本、Python、OS、CPU、线程数与确定性参数；在真实数据 T→V 上每个树模型库取一个配置重复拟合，比对预测哈希与树结构 JSON 哈希；逐位一致只在相同版本、环境、线程数下声明（进度：`repeat-check` 已在真实数据上通过——两市场 × 三库，预测、树结构与保存后重新加载均逐位一致，见 `Data/experiments/determinism/`；完整实验重跑未验证）

## 6. 正式运行与文档

- [ ] 6.1 提交配置后运行日频选择（含锚点）、日频最终、walk-forward 与 g_b
- [ ] 6.2 测试集一次评估；按市场、模型族、样本表述 D1/D2/D3 结论
- [ ] 6.3 同步 `MODEL_FRAMEWORK.md`、`docs/KMEANS_RESEARCH_AND_DESIGN_BRIEF.md`、README
