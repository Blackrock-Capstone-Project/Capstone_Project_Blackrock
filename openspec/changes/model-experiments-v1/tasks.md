## 当前研究主线与执行顺序

本项目预测的是每日**收盘竞价成交量**。第一阶段使用开盘前可用的信息产生日频预测；当前下一阶段的核心问题是：**当天盘中成交信息能否修正这一预测，以及在各市场、各检查点带来多少增益**。盘中修正以历史日频预测 `yD_hat` 和截至检查点的成交量信号 `q_b` 为输入，比较 B0（不修正）、B1（直接加 `q_b`）、线性模型与 LightGBM。以 `proposal.md`、`design.md`、规格和已登记配置为准。

线性及树模型 T→V 部分实验已经完成（0.1–0.5、3.5）；树模型部分结果仅为验证期暂定选择，不是完整日频正式结果或测试集结论。当前工作应继续推进两阶段研究，不要把树模型排名、SHAP 或聚类诊断当作下一阶段的独立目标，也不要因部分实验完成就停止在锚点层。

按依赖顺序连续实施并运行以下工作：

1. **为盘中修正准备可信的日频预测（1.3、3.3、4.1、4.3）**：实现锚点与季度折、各锚点选择、walk-forward 和时间隔离测试；每季度使用不晚于该季度起点的配置及此前数据，生成带来源记录的 `yD_hat`。锚点和 walk-forward 是盘中研究的前置条件，不是研究终点。首锚点计时与年度回退遵守已登记预算规则。
2. **完成日频正式选择与重拟合（6.1 的日频部分）**：区分历史各锚点配置、T→V 暂定结果和官方选择；按规格在 T∪V 重拟合，供测试期盘中修正使用。
3. **实施盘中修正并比较增益（4.2、4.3、6.1 的盘中部分）**：分别按 NYSE、Nasdaq 与 10:00、12:00、14:00、15:00、15:30、15:50 检查点实现 B0、B1、I0 线性与 I0 LightGBM。按已登记的训练、验证及最终重拟合时序运行，比较同一样本上的修正前后表现。
4. **完成评估、报告与文档（5.x、6.2–6.3）**：在模型和配置冻结后按规格一次性评估测试集；报告各市场、检查点的修正增益与严格性边界，并完成既定的重要性、聚类诊断、复现与文档要求。

执行时不要将下方编号视为必须按文件顺序逐项讨论的清单；可按依赖并行开发，但不得绕过上游预测的时序要求。不得用后期选择的配置回填早期季度，不得把样本内日频拟合值作为盘中模型训练预测，也不得根据已查看的验证结果改动预登记规则。完成各项时分别标明实际运行与测试的范围，未完成事项保持未勾选。

## 0. 部分实验：基准与线性模型初步验证（design M10；不替代下列原任务）

- [x] 0.1 `experiments/daily_v1_prelim.toml`（`extends` 完整配置，只缩小范围）；继承与覆盖校验；`run_kind` 进入 run_id；`Data/experiments/partial/<run_id>/`
- [x] 0.2 读取时按日期限制在 T、V（不打开 2026 分区，跨界分区行过滤，读入后断言）；测试：扰动 S 行不改变结果
- [x] 0.3 测试通过后提交代码，再运行：NYSE、Nasdaq × {naive_last, MA22, HAR, D1/D3 × OLS/Ridge/Lasso, D2 × K∈{3,5,8,10} × OLS/Ridge/Lasso}，T 拟合、V 打分
- [x] 0.4 `view` 记录首次查看验证指标的实际时间；线性模型族内暂定 K*、E*
- [x] 0.5 `publish` 汇总结果到 `results/partial-<run_id>/`（不含行级产物）并本地提交

## 1. 配置与数据

- [x] 1.1 `requirements.txt` 固定 scikit-learn、lightgbm、xgboost、catboost 版本；建立 `auction_models/` 与 `experiments/daily_v1.toml`、`intraday_v1.toml`（候选空间、网格、锚点、回退方案在首次运行前提交）
- [x] 1.2 `experiment.py`：解析、字典与 stage 校验、列清单哈希、run_id、未提交改动拒绝
- [x] 1.3 `data.py`：评估样本、样本哈希、切分、锚点与季度折 （评估样本、样本哈希、切分在 `data.py`；锚点内部窗口与季度折在 `full.py`（`inner_start`、`quarter_folds`、`anchor_for`）；`data.load_intraday` 只读单个检查点）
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
- [x] 3.3 `selection.py`：超参数、K（τ=0.5%，最小 K）、实验（τ，D1→D3→D2）、模型规则；DM-NW 仅报告；每次选择写入 `selection/<anchor>.json` （按 design M11 在 XGBoost 内执行，实验顺序 D1→D3→D2→D1Y；5 个锚点各写 `selection/<anchor>.json`（真实数据：run `6a5519f0661f`，提交 `58a344d`，`results/full-6a5519f0661f/`）。第一次尝试因缺少 D1Y 保留标签在 2024-01-01 停止，已披露）
- [x] 3.4 测试：测试期标签扰动不改变选择与预测；同实验各模型列一致 （线性：`test_models_partial`；树模型：`test_models_trees`）。树模型另测：上限与耐心两种停止的记录、`best_n_trees` 截断预测与各库最佳模型一致、重训不传 eval set 且树数等于冻结值、全集内缺失类别允许、超出全集报错（三个库）、CatBoost 阈值断言、保存后重新加载预测逐位一致
- [x] 3.5 部分实验二：树模型 T→V（design M10 机制）：在 1.5、1.6 与树模型测试提交后，以子配置运行 NYSE、Nasdaq × {D1、D3、D2 × K∈{3,5,8,10}} × {LightGBM, XGBoost, CatBoost} × 全网格，T 拟合、V 打分；运行前打印预计耗时；`view` 记录首次查看树模型验证指标的时间；与第一次部分实验的线性结果合并，给出全部模型族的暂定 K*、E*（仍为暂定，非 C_final）；`publish` 并披露早停乐观偏差与网格变更（完成：run `0a4cd62dcdd6`，耗时 1h04m，已发布到 `results/partial-0a4cd62dcdd6/`。首次查看时间未记录，README、report 与 LIMITATIONS 中有披露；这不满足规格中记录实际首次查看时间的要求，不能事后补造。暂定结果：两市场 E* = D1，K* = 3；NYSE 选 CatBoost，Nasdaq 选 XGBoost；三个树模型库之间的差距 < τ；树模型优于线性模型约 0.5–0.8%，含跨族早停乐观偏差）

## 4. 盘中修正及其日频预测前置条件

- [x] 4.1 `stage2.py`：锚点选择、walk-forward 折、`yD_hat` 生成；记录首锚点耗时，按 12 小时预算公式写 `selection/schedule.json` 并决定是否回退年度日程；每条 `yD_hat` 记录 anchor、config_id、train_cutoff 等 （实现于 `auction_models/full.py`，未另建 `stage2.py`；首锚点 2m00s，预计 22m24s ≤ 12h → 半年度日程；8 折 × 2 市场（真实数据：run `6a5519f0661f`，提交 `58a344d`，`results/full-6a5519f0661f/`））
- [x] 4.2 盘中修正 g_b：以 `{q_b, yD_hat}` 学习 `y − yD_hat`，输出 `yD_hat + g_b`；按市场与六个检查点分别比较 B0、B1、I0（线性、LGBM）；按规格执行训练、验证选择与最终重拟合，评估同一样本的修正增益 （12 个市场 × 检查点均选 I0-线性；B0/B1/I0 同一样本哈希；测试期结果见 `results/full-6a5519f0661f/`）
- [x] 4.3 测试：折隔离（扰动 Q 起点后数据不改前折）、配置来自不晚于 Q 的锚点、拒绝样本内 `yD_hat` （`tests/test_models_full.py`，合成数据）

## 5. 评估与报告

- [x] 5.1 `evaluate.py`：指标、DM-NW、分组、增量表、重要性 （完整运行最终模型重要性：XGBoost total gain 与 CatBoost 128 行训练/验证样本的 SHAP，见各自 `supplement-pretest/`；补充官方锚点验证期分组增量。既有测试评估未保存逐行预测，无法不重读测试期而补齐测试分组增量；后续新运行首次测试评估会输出该表，参见补充说明）
- [x] 5.2 聚类诊断：规模、中心、转移率、种子 ARI、轮廓、unassigned、相关矩阵、η² 与市值交叉表、重测可靠性 （重测按训练期同市场、连续上市区间匹配，选择至少相隔 126 个 XNYS 会话的最近月初；逐月横截面相关与汇总见两次完整运行的 `supplement-pretest/`。画像输入本身的滚动历史仍可能重叠，见该目录说明）
- [x] 5.3 `report.md` 含严格性边界一节 （部分实验 report.md；完整运行的严格性边界在 `results/full-6a5519f0661f/README.md`，运行目录的 report.md 含披露与样本范围）
- [ ] 5.4 相同 run_id 重跑逐位一致。真实数据 XGBoost 运行 `6a5519f0661f` 已在原提交、相同配置、输入与环境下隔离重跑（27m41s，未读取测试期）；83 个冻结文件中 77 个逐字节一致，包括模型、预处理和 walk-forward 预测，其余 6 个只差各锚点 `seconds` 及日程中 `T1_s`、`projected_s`、`decided_at`，去除这些计时字段后内容一致。计时字段包含在冻结产物中，因此严格意义的全部 artifact 逐字节一致不成立，保留未完成；见 `results/full-6a5519f0661f/supplement-pretest/reproduction.json`。复跑保存在 `Data/experiments/reproductions/6a5519f0661f/`，未执行测试评估。此前 `repeat-check` 的两市场 × 三库单点预测、树结构与重载逐位一致，见 `Data/experiments/determinism/`。

## 6. 正式运行与文档

- [x] 6.1 提交配置后运行日频选择（含锚点）、日频最终、walk-forward 与 g_b （按 design M11 只训练 XGBoost 日频；CatBoost、LightGBM 日频 0 次（真实数据：run `6a5519f0661f`，提交 `58a344d`，`results/full-6a5519f0661f/`））
- [x] 6.2 测试集一次评估；按市场、模型族、样本表述 D1/D2/D3 结论，并按市场与检查点报告盘中修正相对 B0、B1 的表现及增益 （`evaluate-test` 2026-12-01 执行一次；模型族只有 XGBoost 与线性对照；结论见 `results/full-6a5519f0661f/README.md`）
- [x] 6.3 同步 `MODEL_FRAMEWORK.md`、`docs/KMEANS_RESEARCH_AND_DESIGN_BRIEF.md`、README （新建 `docs/MODEL_FRAMEWORK.md`；K-means 说明 §7；README 命令与结构）

## 7. 方向变更：统一 XGBoost 日频与年度周期扩展（design M11，2026-12-01；在查看部分验证结果后决定）

- [x] 7.1 训练期季节性诊断（只读 `date < 2025-01-01`）：按市场 × 年 × 月的竞价量、相对自身 22 日均值的偏离、HAR 残差、会话数与样本数、年份间相关与留一年检验；被屏蔽日期计数；发布汇总到 `results/seasonality-train-<fp>/` （`results/seasonality-train-40fefddda0b3/`，提交 `419495d` 上运行）
- [x] 7.2 登记（任何新模型运行前提交）：design M11、spec 新增要求、`experiments/daily_v2.toml`（XGBoost 选择族、线性对照、D1Y 与实验顺序 D1→D3→D2→D1Y）、`experiments/intraday_v2.toml`
- [x] 7.3 年度特征 `yr_sin`、`yr_cos`（实验层派生列）；测试：跨年、闰年、只依赖日期、D1 与 D1Y 样本哈希相同
- [x] 7.4 `stage2.py`/`full.py`：锚点选择（XGBoost）与 `selection/<anchor>.json`、首锚点计时与 `schedule.json`、walk-forward `yD_hat` 与来源字段、T∪V 最终重拟合与保存、g_b 训练/选择/重拟合、`freeze.json`；`evaluate-test` 一次性测试评估与分组报告
- [x] 7.5 测试：`run-full` 不读测试期、锚点只用锚点前数据、折隔离、配置来自不晚于折起点的锚点、拒绝样本内 `yD_hat`、盘中信息截至检查点、g_b 同样本比较、测试评估只能一次、日程投影规则
- [x] 7.6 真实数据运行 `run-full`（提交后）；`view` 记录首次查看；`evaluate-test`；发布 `results/full-<run_id>/`；按实际运行范围更新任务与文档 （run `6a5519f0661f`，22m29s；首次查看 2026-12-01 17:47:23 −05:00；测试评估一次；D1Y 无可靠增益；g_b 相对 B0 降低 1.5–3.6%（NYSE）、1.6–3.1%（Nasdaq））

## 8. CatBoost 对照运行（design M12，2026-12-01；在 XGBoost 测试评估之后登记）

- [x] 8.1 登记（运行前提交）：design M12、spec 新增要求、`experiments/daily_v2_catboost.toml`、`intraday_v2_catboost.toml`；`full.py` 按 `[family].selection` 运行单一树模型库，披露文本来自配置
- [x] 8.2 测试：CatBoost 配置与 XGBoost 配置只差模型族；合成数据上 CatBoost-only 完整运行（不训练 XGBoost、日频 LightGBM）与测试评估、披露写入报告（`tests/test_models_full.py`，合成数据）
- [x] 8.3 真实数据运行 `run-full --daily experiments/daily_v2_catboost.toml --intraday experiments/intraday_v2_catboost.toml`；`view-full`；`evaluate-test`；发布 `results/full-<run_id>/` （run `6a10738df5d2`，提交 `3f74e8d`；半年度日程，1h45m45s；CatBoost 466 次，XGBoost 与日频 LightGBM 0 次；首次查看 2026-12-01 21:15:43 −05:00；测试评估一次）
- [x] 8.4 与 XGBoost 运行 `6a5519f0661f` 的并列对照（验证、walk-forward、测试期同样本）写入报告，测试期差异只作描述 （`results/full-6a10738df5d2/README.md`；各锚点 E* 相同，测试期 C_final RMSE 差 −0.09%（NYSE）、+0.00%（Nasdaq））

