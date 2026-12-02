# Equity Closing Auction — WRDS 数据模块

从 WRDS 获取自 **2022-01-03** 起的 NYSE/Nasdaq 日频（Compustat）与 TAQ 日内汇总，校验、版本化后生成收盘竞价成交量预测的研究样本。所有命令在仓库根目录运行；需要拥有 Compustat 与 TAQ 权限的 WRDS 账号，运行时输入账号与隐藏密码，需要时完成 Duo 批准，模块不保存凭证。

```bash
python3.13 -m venv .venv-forecast
.venv-forecast/bin/python -m pip install -r requirements.txt
.venv-forecast/bin/python -m unittest                      # 离线测试
.venv-forecast/bin/python -m auction_data check            # 只读：登录、权限与发布日期
.venv-forecast/bin/python -m auction_data update           # 下载/补洞/刷新 + 处理
.venv-forecast/bin/python -m auction_data process          # 离线处理（同一输入复用已有版本）
.venv-forecast/bin/python -m auction_data audit            # raw 完整性
.venv-forecast/bin/python -m auction_data compare --old <旧快照或版本目录> --new <新快照或版本目录> --out <输出目录>
.venv-forecast/bin/python -m auction_features build    # 特征面板：固定 processed 版本、构建或复用
.venv-forecast/bin/python -m auction_features verify   # 只读校验当前特征版本
.venv-forecast/bin/python -m auction_features report   # 重算质量报告到 Data/features/reports/（不改版本目录）
AUCTION_FEATURES_REALDATA=1 .venv-forecast/bin/python -m unittest tests.test_features_realdata  # 真实数据验收
# 两阶段模型（model-experiments-v1，design M11；正式运行要求工作区无未提交改动）
.venv-forecast/bin/python -m auction_models seasonality experiments/daily_v2.toml --publish  # 训练期季节性诊断
.venv-forecast/bin/python -m auction_models run-full              # 锚点、walk-forward、最终重拟合、g_b（不读测试期）
.venv-forecast/bin/python -m auction_models run-full --daily experiments/daily_v2_catboost.toml --intraday experiments/intraday_v2_catboost.toml   # CatBoost 对照（design M12）
.venv-forecast/bin/python -m auction_models view-full <run_dir>   # 记录首次查看并打印验证报告
.venv-forecast/bin/python -m auction_models evaluate-test <run_dir>  # 冻结模型的测试集评估（每次运行只能一次）
.venv-forecast/bin/python -m auction_models publish-full <run_dir>   # 汇总文件发布到 results/full-<run_id>/
```

也可以用 [notebook](notebooks/download_wrds.ipynb) 逐 cell 执行首次下载、离线处理、更新与预览。

## 文档

| 文档 | 内容 |
|---|---|
| [数据报告](docs/DATA_REPORT.md) | 数据源、范围、身份匹配、标签、筛选、事件日、PIT 与事后口径、暂缓证券、处理结果、质量检查、已知限制 |
| [数据流程说明](docs/WRDS_DATA_PIPELINE.md) | 输出契约、更新与失败恢复、认证与隐私、研究样本口径 |
| [复现与差异核查](docs/REPRODUCIBILITY.md) | 干净 checkout 复现、运行验证、确定性范围、重新下载后的差异识别与解释 |
| [特征面板](docs/FEATURES.md) | 特征口径、时点、拆股一致性与字段字典（由代码生成） |
| [模型框架](docs/MODEL_FRAMEWORK.md) | 两阶段模型（日频 XGBoost + 盘中修正 g_b）、时序隔离、选择规则、方向变更披露与结果位置 |
| [K-means 文献与设计说明](docs/KMEANS_RESEARCH_AND_DESIGN_BRIEF.md) | 文献核对状态与聚类设计建议 |
| [待核实事项](docs/OPEN_ITEMS.md) | 未验证事件日期、待改进与后续项 |
| [规格](openspec/specs/) | `wrds-data-pipeline`、`auction-research-dataset`、`reproducible-runs` |

## 结构

```
auction_data/          python -m auction_data
  settings.py          版本、市场代码、检查点、场所常量
  trading_calendar.py  XNYS 会话、收盘时间、半日市
  storage.py           原子写入、raw 分区与元数据、指纹、写锁、表校验
  wrds_auth.py         运行时登录（不保存凭证）
  wrds_queries.py      Compustat 日频/历史标识与 TAQ 汇总 SQL、来源校验
  pipeline.py          update / process / audit 入口，分区计划与执行
  identity.py          Compustat↔TAQ 符号键、证券类型、逐证券上市网格与匹配
  labels.py            上市场所收盘竞价标签与场所对账
  events.py            指数再平衡执行日与半日市屏蔽
  eligibility.py       有效日、10 日 6 有效、事后 5%、严格 PIT、研究纳入
  splits.py            AJEXDI 拆股换算与未决标记
  build.py             日频清洗、逐证券流式构建、日内检查点
  publish.py           版本目录、读盘校验、wrds_current 原子切换
  report.py            质量报告；dictionary.py 字段字典；compare.py 快照比较
  reference/index_events.csv   已核验的指数事件清单（规则输入）
auction_features/      python -m auction_features（只读 processed，不做拟合）
  panel.py             固定输入版本、历史面板、可用条件、连续市场区间、拆股与因子
  windows.py           会话窗口纯函数；daily.py / intraday.py / profiles.py 三类特征
  dictionary.py        特征字典（唯一来源）；build.py 发布与复用；report.py 质量报告
auction_models/        python -m auction_models（两阶段模型；只读特征版本）
  experiment.py        配置解析、继承、校验、run_id；data.py 样本、切分、读取过滤（含盘中单检查点读取）
  preprocess.py / cluster.py   窗口内预处理与 K-means；models.py 基准、线性与三类树模型接口
  pipeline.py          fit_daily 与树模型输入；selection.py 预登记选择规则；seasonal.py 年度位置与季节性诊断
  partial.py           部分实验（T→V）；full.py 完整运行（锚点、walk-forward、最终重拟合、g_b、一次性测试）
experiments/           模型实验配置：daily_v1/intraday_v1（预注册）、daily_v1_prelim*（部分实验）、
                       daily_v2/intraday_v2（design M11：统一 XGBoost、年度扩展 D1Y）
results/               受版本控制的汇总结果（部分实验、季节性诊断、完整运行）；行级产物只在 Data/
tests/                 离线测试（模拟 WRDS）
notebooks/             下载与更新 notebook
docs/                  文档；docs/reference/ 课题报告
openspec/              规格与已归档变更
```

`Data/`（raw 分区、处理版本、特征版本、运行报告）全部被 Git 忽略。研究训练使用 `Data/processed/us_wrds_quality/research_sample.csv.gz` 中 `research_included_pit` 为真的行；每次实验记录所用筛选条件、处理版本目录与 Git 提交。
