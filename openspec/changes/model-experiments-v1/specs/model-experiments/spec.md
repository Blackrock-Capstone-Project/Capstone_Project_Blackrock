## ADDED Requirements

### Requirement: Explicit feature configuration
每个实验的模型输入 SHALL 只由 TOML 配置中 `sets` 展开的列构成。列名 MUST 存在于特征字典且 stage 与实验阶段一致，否则运行失败。系统 MUST NOT 自动纳入未列出的数值列。运行记录 SHALL 保存展开后的列清单及其哈希。

#### Scenario: Unlisted numeric column
- **WHEN** 特征表新增一个未在配置中列出的数值列
- **THEN** 所有模型预测不变

#### Scenario: Wrong stage
- **WHEN** 日频实验配置包含 `q_b`
- **THEN** 运行失败并指出该列

### Requirement: Two-stage information sets and baselines
日频模型 SHALL 预测 `y = log1p(V^A)`；盘中模型 g_b SHALL 以 `{q_b, yD_hat}` 学习 `y − yD_hat`，预测为 `yD_hat + g_b`，每个市场与检查点分别拟合。同一实验内线性与树模型 MUST 使用同一列表。基准 SHALL 固定为：`naive_last = a_last`、`ma22 = a_ma22`、`har` = 训练窗口 OLS(`a_last`,`a_ma5`,`a_ma22`,`dow`,`month_end`,`quarter_end`,`opex`)；盘中 B0（g=0）、B1（g=`q_b`）。NYSE 与 Nasdaq SHALL 分别建模。

#### Scenario: Same columns across model families
- **WHEN** 运行 D2
- **THEN** OLS、Ridge、Lasso、LightGBM、XGBoost、CatBoost 的展开列清单哈希相同

### Requirement: Identical evaluation samples
日频评估样本 SHALL 为 `research_included_pit` 且评估必需 6 列 `core_required` = {`a_last`, `a_ma5`, `a_ma22`, `d_last`, `d_ma22`, `logmcap_lag1`} 全部非缺失的行（该清单写在配置中，区别于 12 列 core 特征；与特征表的 `core_required_complete` 一致，样本只从特征表构造）；盘中另需 `C_b` 有效且 `mu_b` 非缺失。画像缺失或 `unassigned` MUST NOT 改变样本。系统 SHALL 按市场、期间、阶段、检查点记录样本哈希，比较双方哈希不同时 MUST 拒绝比较。

#### Scenario: D1 D2 D3 share rows
- **WHEN** 比较 D1、D2、D3 的验证结果
- **THEN** 三者样本哈希相同

### Requirement: Time splits and single test use
训练 T = [2022-04-01, 2025-01-01)，验证 V = [2025-01-01, 2025-07-01)，测试 S = [2025-07-01, 数据截止]。日频配置 SHALL 在 V 上选择，随后固定配置在 T∪V 上重拟合全部组件（预处理、聚类、模型），在 S 上只评估一次。S 的标签 MUST NOT 用于任何拟合或选择。

#### Scenario: Test labels isolated
- **WHEN** 扰动 S 期间的全部标签
- **THEN** 所有选择结果、artifact 与 S 上的预测不变，只有指标改变

### Requirement: D1 D2 D3 experiments and RMSE-tolerance selection
日频第一版 SHALL 包含 D1（core）、D2（core + `cluster_id`，K∈{3,5,8,10}）、D3（core + 与 D2 相同冻结 winsorize 的两项画像 `pf_lshare`、`pf_dev_std`，不聚类；`pf_dev_ac1` 只作诊断）。选择 SHALL 只依据验证集 log 空间 RMSE，容忍度 τ = 0.5% 预先固定，MUST NOT 依据测试结果修改，MUST NOT 使用 p 值。每个市场分别执行：(1) 每个（实验, 模型, K）取验证 RMSE 最低的超参数；(2) `R(K)` 为 D2 在 K 下各模型最低 RMSE，K* 为满足 `R(K) ≤ (1+τ)·min R` 的最小 K；(3) `R(E)` 为实验 E 各模型最低 RMSE（D2 用 K*），在满足 `R(E) ≤ (1+τ)·min R` 的实验中按 D1 → D3 → D2 顺序取第一个，记 E*；(4) E* 内 RMSE 最低的模型。保留结论 SHALL 直接由 E* 给出（D1：不采用画像与聚类；D3：保留画像、不采用聚类；D2：采用聚类）。全部实验、模型、K 的结果 SHALL 完整报告；显著性检验、置信区间、簇规模与稳定性只用于解释，"不显著" MUST NOT 写成"等效"。结论 MUST 注明市场、模型族与样本，MUST NOT 以簇的可解释性作为预测有效的依据；D2/D3 无增益时 SHALL 表述为"在该市场、模型族与样本下画像未提供额外预测价值"，MUST NOT 据此认定画像只是规模编码；`pf_dev_ac1` 的诊断 SHALL 表述为"自相关长期稳定性较低"。

#### Scenario: Smallest K within tolerance
- **WHEN** NYSE 验证 RMSE 为 K=3: 0.5030，K=5: 0.5010，K=8: 0.5000，K=10: 0.5004
- **THEN** K* = 5（0.5010 ≤ 0.5025，而 0.5030 > 0.5025）

#### Scenario: Experiment order within tolerance
- **WHEN** R(D1)=0.5020，R(D3)=0.5000，R(D2)=0.4990
- **THEN** 容忍上限 0.501495，候选为 D3、D2，按顺序选 D3，结论为"保留画像、不采用聚类"

#### Scenario: p-values ignored
- **WHEN** D2 与 D1 的 DM 检验 p=0.01 但 R(D1) ≤ 1.005·R(D2)
- **THEN** 选择 D1，报告中保留 DM 结果作解释

### Requirement: Rolling-origin selection and walk-forward predictions
锚点 SHALL 为 2023-07-01、2024-01-01、2024-07-01、2025-01-01、2025-07-01。每个锚点 A SHALL 只用 [2022-04-01, A−6 个月) 拟合、[A−6 个月, A) 打分，执行与官方选择相同的完整规则，得到配置 C_A。季度 Q（2023Q3–2025Q2）的 `yD_hat` SHALL 由 C_{A(Q)}（不晚于 Q 起点的最近锚点）在 [2022-04-01, Q 起点) 上重拟合预处理、聚类与模型后产生。任何折 MUST NOT 使用 Q 起点及以后的数据，包括设置禁区的情形。预算 SHALL 固定为：全部选择锚点预计墙钟时间 ≤ 12 小时，预计值 = 首锚点（两市场）实测时间 × Σ_k n_k / n_1（n_k 为锚点 k 内部训练行数）；超出时 SHALL 改用年度日程（锚点 2023-07-01、2024-07-01、2025-07-01；2023Q3–2024Q2 用 2023-07-01 配置，2024Q3–2025Q2 用 2024-07-01 配置）。该决定 SHALL 在首锚点之后、任何后续锚点之前写入 `selection/schedule.json`，只依据耗时，MUST NOT 读取任何锚点的选择结果。每条 `yD_hat` SHALL 记录 `anchor`、`config_id`、`experiment`、`model`、`K`、`fit_start`、`train_cutoff`、`fold` 与 `cluster_artifact_id`。

#### Scenario: Fallback decided by timing only
- **WHEN** 首锚点实测 3 小时且 Σ n_k / n_1 = 4.5
- **THEN** 预计 13.5 小时 > 12 小时，`schedule.json` 记录年度日程，后续只运行 2024-07-01 与 2025-07-01 锚点

#### Scenario: Upstream provenance recorded
- **WHEN** 读取 2024Q2 某行 `yD_hat`
- **THEN** 其 `anchor` = 2024-01-01（半年度日程），`train_cutoff` = 2024-04-01

#### Scenario: Fold isolation
- **WHEN** 扰动 2024Q2 起点及以后的全部数据
- **THEN** 2024Q1 及以前各折的配置、artifact 与 `yD_hat` 逐位不变

#### Scenario: Config chosen before fold
- **WHEN** 生成 2023Q4 的 `yD_hat`
- **THEN** 使用 2023-07-01 锚点的配置，该配置只依赖 2023-07-01 之前的数据

### Requirement: Intraday residual model schedule
g_b SHALL 在 2023Q3–2024Q4 的 walk-forward 残差上拟合，在 2025Q1–Q2 选择模型与超参数（I0-线性与 I0-LGBM 按同一 τ=0.5% 规则，接近时取线性），在 2023Q3–2025Q2 重拟合后冻结；在 S 上使用日频最终模型（T∪V 重拟合）的 `yD_hat`。g_b 的训练 MUST NOT 使用日频模型对其自身训练数据的拟合值。报告 SHALL 说明 g_b 学习的是逐锚点执行的历史模型选择流程所产生预测的残差（不同季度可来自不同配置），并按锚点分组列出残差统计。

#### Scenario: In-sample daily fit rejected
- **WHEN** g_b 训练集包含由覆盖该日期的日频拟合产生的 `yD_hat`
- **THEN** 运行失败

### Requirement: Strictness disclosure
报告 SHALL 区分由构造保证的时点约束（参数与配置只用预测季度前的数据）与未由构造保证的部分：候选空间与定义的设计、可得性假设 A1、`research_included_pit` 当日标签条件、数据快照、普通训练拟合中的样本内影响。报告 MUST NOT 将 walk-forward 结果描述为"完全严格样本外"。

#### Scenario: Report section
- **WHEN** 生成 `report.md`
- **THEN** 包含严格性边界一节，逐项列出上述内容

### Requirement: Incremental reporting
每个带父实验的实验 SHALL 输出：各模型的 ΔRMSE、ΔMAE、ΔR²_OOS（相对 MA22）及相对父实验的差、DM-NW 检验、按市值五分位、市场、簇、月末/普通日的分组差、新增特征的重要性（树：gain/SHAP；线性：标准化系数），以及样本一致性校验结果。

#### Scenario: D2 versus D1
- **WHEN** 生成增量表
- **THEN** 每个模型族一行，含 DM 统计量与 p 值

### Requirement: Partial experiment runs
系统 SHALL 支持以子配置 `extends` 完整配置的部分实验。子配置 MUST 只能缩小范围（`run_kind="partial"`、`scope.models` 为父配置模型子集、`phase="official_selection"`、`periods` 为 train 与 valid），出现任何改写定义的键 MUST 报错；完整配置文件 MUST NOT 因部分实验修改。`run_kind` SHALL 进入 `run_id`，部分实验写入 `Data/experiments/partial/<run_id>/` 并在每个记录中标明 `run_kind=partial`。部分实验 SHALL 在读取时按日期把数据限制在 T 与 V：起始年份晚于 `test_start` 的分区不打开，跨界分区以行过滤读取且 `date ≥ test_start` 的行不进入内存数据框，读入后断言；运行记录 SHALL 写明该过滤方式。部分实验的 K* 与 E* SHALL 标注为所含模型族内的暂定结果，MUST NOT 表述为全部模型的最终选择。首次查看验证指标的实际时间 SHALL 被记录。发布到 Git 的结果 SHALL 只含汇总文件，MUST NOT 含逐股票日预测、画像或指派表。后续完整实验 SHALL 对相同单元格执行复现检查；只在输入、解析后父配置、代码与依赖版本均相同的条件下要求一致，否则报告差异。

#### Scenario: Override that changes a definition
- **WHEN** 子配置包含 `[clustering] k_candidates = [3, 5]`
- **THEN** 解析失败并指出该键

#### Scenario: Distinct run identity
- **WHEN** 部分实验与完整实验使用同一提交、同一特征版本
- **THEN** 两者 run_id 不同，目录不同

#### Scenario: Test rows never loaded
- **WHEN** 扰动 `date ≥ test_start` 的全部行（标签与特征）
- **THEN** 部分实验的全部 artifact、指标与预测不变

### Requirement: Tree model training rules
日频 LightGBM、XGBoost、CatBoost 的网格 SHALL 为各自结构网格 × 学习率 {0.03, 0.05, 0.10}，每个学习率的 `max_rounds = ceil(100/lr)`、`patience = ceil(5/lr)`；网格与规则 MUST 在任何树模型运行前写入 TOML 并提交，MUST NOT 因触及上限、耗时或任何结果事后修改。提前停止 SHALL 只在选择阶段进行，早停集为该锚点的内部验证集（与选择评分同一样本哈希），指标为 log 空间 RMSE。冻结量 SHALL 为 `(lr, best_n_trees)`，`best_n_trees` 为最佳迭代所用树数（1-based，三个库统一换算）。walk-forward 折与 T∪V 最终重训 SHALL 不传 eval set、不提前停止，按冻结值固定训练 `best_n_trees` 棵树，MUST NOT 按样本量缩放轮数；缩放敏感性如做，只作诊断，MUST NOT 参与选择或据测试集修改正式配置。每次早停拟合 SHALL 分别记录 `n_rounds_run`、`best_n_trees`、`stop_reason ∈ {patience, max_rounds}` 与 `hit_cap = (stop_reason == max_rounds)`；触及上限只记录。报告 SHALL 说明早停与选择共用验证集带来的乐观偏差。

#### Scenario: Cap reached before patience
- **WHEN** lr = 0.05 的拟合运行到 2000 轮，最佳为第 1950 轮
- **THEN** 记录 `n_rounds_run = 2000`、`best_n_trees = 1950`、`stop_reason = max_rounds`、`hit_cap = true`

#### Scenario: Early stop by patience
- **WHEN** lr = 0.10 的拟合最佳为第 400 轮，第 450 轮停止
- **THEN** 记录 `n_rounds_run = 450`、`best_n_trees = 400`、`stop_reason = patience`、`hit_cap = false`

#### Scenario: Frozen trees on refit
- **WHEN** 锚点配置为 XGBoost、lr = 0.03、`best_n_trees = 1200`，执行该锚点之后的折重拟合
- **THEN** 训练不使用 eval set，最终模型恰有 1200 棵树、学习率 0.03

#### Scenario: Best-iteration indexing consistent
- **WHEN** 三个库在同一合成数据上早停
- **THEN** 以 `best_n_trees` 截断后的预测与各库“最佳模型”的预测逐位相同

### Requirement: Categorical features in tree models
`cluster_id` 与 `dow` 在树模型中 SHALL 作为类别特征经各库原生接口传入，MUST NOT 作为连续数值。类别全集 SHALL 由配置与聚类 artifact 固定。CatBoost 的 `one_hot_max_size` SHALL 在 TOML 中固定且不小于 11，每次拟合 MUST 断言每个类别特征的取值数不超过该阈值（否则报错），使这两个特征走 one-hot、不计算 Ctr；`boosting_type` SHALL 显式指定。全集内但训练窗口无样本的类别 SHALL 被允许并记录；超出固定全集的值 MUST 报错，MUST NOT 映射为 `unassigned`。

#### Scenario: Value outside the fixed set
- **WHEN** 预测数据中 `dow = 5`，或出现 artifact 未登记的簇号
- **THEN** 三个库的拟合或预测都报错并指出列与取值

#### Scenario: Empty cluster in a fold
- **WHEN** 某早期折训练窗口内簇 7 没有行
- **THEN** 拟合成功，类别全集不变，记录该类别无样本

#### Scenario: CatBoost threshold guard
- **WHEN** `cluster_id` 的取值数超过 `one_hot_max_size`
- **THEN** 拟合报错，而不是改用目标统计编码

#### Scenario: Save and reload
- **WHEN** 树模型保存后重新加载并对同一数据预测
- **THEN** 预测与内存中模型逐位相同，类别映射一致

### Requirement: Runtime estimate and progress
正式与部分实验运行 SHALL 在开始前展开全部拟合单元并写入 `plan.json`，给出各阶段与总计的预计墙钟时间（上界与中位估计）；`estimate` 子命令 SHALL 只用训练窗口、固定少量轮数、不传 eval set 测得计时校准。运行中每完成一个单元 SHALL 向 `progress.jsonl` 追加记录并在控制台打印已完成/总数、已用时间与剩余时间估计，剩余时间按已完成单元的实测/预计比校正。控制台与 `progress.jsonl` MUST NOT 含任何验证或测试指标，MUST NOT 含 `best_n_trees`、`n_rounds_run`、`stop_reason` 或所选超参数。进度与预计时间 MUST NOT 参与任何选择、网格或日程决定（年度回退仍只按首锚点实测 `T1`）。运行中断后续跑 SHALL 跳过已完成单元并得到与不中断相同的结果。

#### Scenario: Plan before run
- **WHEN** 启动一次锚点选择运行
- **THEN** 计算开始前打印并写入单元总数与预计墙钟时间

#### Scenario: No metrics in progress
- **WHEN** 检查 `progress.jsonl` 与控制台输出
- **THEN** 只出现单元标识、计数与耗时，不出现 RMSE、MAE、R² 或早停轮数

#### Scenario: Resume after interruption
- **WHEN** 运行在完成 40% 单元后中断并续跑
- **THEN** 进度从已完成数继续，最终 artifact 与预测和一次跑完逐位相同

### Requirement: Reproducible runs
`run_id` SHALL 由解析后配置、特征指纹与 git 提交确定；工作区有未提交改动时 MUST 拒绝正式运行。运行目录 SHALL 保存配置、包版本、种子、样本哈希、聚类与预处理 artifact、各锚点选择记录、预测、指标与报告；`run.json` SHALL 记录库版本、Python、OS、CPU、线程数与各库确定性参数（LightGBM `deterministic` 与显式的 `force_row_wise`/`force_col_wise`）。相同 `run_id` 在相同库版本、相同环境、相同线程数下重跑 MUST 得到逐位相同的 artifact 与预测，该性质 SHALL 在真实数据上实际重复运行验证，不能只凭固定种子与线程数声明。

#### Scenario: Dirty worktree
- **WHEN** 存在未提交修改时执行正式运行
- **THEN** 运行拒绝并提示提交

#### Scenario: Repeat on real data
- **WHEN** 在真实数据 T→V 上对每个树模型库各取一个配置重复拟合两次
- **THEN** 两次的预测哈希相同，导出的树结构（JSON）哈希相同

### Requirement: Unified XGBoost daily family (2026-12-01, design M11)
完整运行的日频阶段 SHALL 只训练并选择 XGBoost；NYSE 与 Nasdaq SHALL 分别拟合与选择，参数不共享。每个锚点（含官方选择）SHALL 在 XGBoost 内执行与 M7 相同的超参数、K、实验规则。CatBoost 与 LightGBM 日频候选本轮 MUST NOT 训练，其代码接口 SHALL 保留。基准（naive_last、MA22、HAR）与线性对照（D1 × OLS/Ridge/Lasso）SHALL 被报告且 MUST NOT 参与选择。报告 SHALL 披露该方向是在查看部分验证结果后由研究者确定的，MUST NOT 将其表述为“各市场取最低 RMSE”规则的结果；此前部分实验的结果与发布 SHALL 保持不变。

#### Scenario: No CatBoost training
- **WHEN** 执行完整运行
- **THEN** `timing.json` 中 CatBoost 与 LightGBM 日频拟合次数为 0，所有 `selection/<anchor>.json` 的模型族只有 xgb

#### Scenario: Linear controls are not selectable
- **WHEN** 线性对照的验证 RMSE 低于全部 XGBoost 候选
- **THEN** C_final 仍为 XGBoost 配置，线性结果只出现在对照表中

### Requirement: Annual-cycle extension D1Y
实验 D1Y SHALL 为 core 加 `yr_sin = sin(2π·frac)`、`yr_cos = cos(2π·frac)`，`frac = (day_of_year − 1)/days_in_year`（闰年 366），只由日期计算。D1 SHALL 保留为对照；D1 与 D1Y SHALL 在相同窗口与相同样本（样本哈希相同）上比较。实验顺序 SHALL 为 D1 → D3 → D2 → D1Y。报告 SHALL 注明 D1Y 是查看部分验证结果后提出的新实验，并注明评估样本不含已屏蔽的指数再平衡日与半日市，季节性结论不得推广到这些日期。测试集结果 MUST NOT 用于选择或修改年度特征。

#### Scenario: Year boundary
- **WHEN** 计算 2024-12-31 与 2025-01-02 的年度位置
- **THEN** 2024-12-31 的 frac = 365/366，2025-01-02 的 frac = 1/365，两者在单位圆上的距离与相邻日相当

#### Scenario: Same sample
- **WHEN** 比较 D1 与 D1Y
- **THEN** 两者样本哈希相同

### Requirement: Frozen models and single test evaluation
完整运行 SHALL 在不读取任何 `date ≥ test_start` 行的前提下完成锚点选择、walk-forward、日频最终重拟合与 g_b 选择和重拟合，保存全部模型与 artifact 并在 `freeze.json` 记录哈希。测试评估 SHALL 由单独命令执行一次：校验冻结哈希，读取测试期，用保存的模型预测；再次执行 MUST 被拒绝。测试报告 SHALL 按市场 × 检查点给出 B0、B1、I0-线性、I0-LGBM 与所选 g_b 的表现及相对 B0、B1 的增益，并按市场、月份、季度、市值、活跃度与极端成交量分组给出样本数、误差与高估/低估方向；分组结果 MUST NOT 用于调参。

#### Scenario: Run never reads the test period
- **WHEN** 扰动 `date ≥ test_start` 的全部日频、画像与盘中数据
- **THEN** `run-full` 的全部选择、`yD_hat`、保存模型与 `freeze.json` 不变

#### Scenario: Second test evaluation
- **WHEN** 对同一运行目录第二次执行 `evaluate-test`
- **THEN** 命令拒绝执行

#### Scenario: Intraday information cut at the checkpoint
- **WHEN** 扰动某日晚于检查点 b 的盘中数据（其他检查点的 `C_b`、`q_b`）
- **THEN** 该日检查点 b 的 g_b 预测不变

### Requirement: CatBoost comparison run after the XGBoost test evaluation (2026-12-01, design M12)
The system SHALL support a full run whose only daily tree family is CatBoost (`experiments/daily_v2_catboost.toml`), identical to the M11 procedure in every other setting, and every report of it SHALL disclose that it was registered after the XGBoost test evaluation had been viewed, that it does not replace the frozen XGBoost C_final, and that its test evaluation is a second read of the same test period.

#### Scenario: Same procedure, different family
- **WHEN** the CatBoost comparison run executes
- **THEN** every anchor, fold and final tree fit is CatBoost, no XGBoost or daily LightGBM model is trained, and samples, features, experiments, selection rule, schedule rule, g_b design and freeze are those of daily_v2.toml / intraday_v2.toml

#### Scenario: Descriptive comparison only
- **WHEN** CatBoost and XGBoost test results are reported side by side
- **THEN** the report states that the CatBoost test numbers cannot select the daily family, features or rules, and the XGBoost C_final stays the frozen M11 result

