# 已知限制（部分实验）

1. 只含基准与线性模型族。K* 与 E* 是线性模型族内按预注册规则得到的暂定结果，不是官方 C_final，不代表全部模型中的胜者；树模型运行后按同一规则在全部模型上重新执行，结论可能改变。
2. 只做单次 T→V 比较：未运行历史锚点、walk-forward、盘中 g_b、T∪V 重训与测试集评估。
3. 线性模型只能利用画像与簇的截距/加性平移，不能利用交互（如 `pf_dev_std` 调节偏离可信度）；D2/D3 在线性模型族下的增益低于容忍度时，只能说明在该市场、线性模型族与样本下画像未提供超过容忍度的额外预测价值。
4. 验证集检验是探索性的：V 同时用于选择，检验在查看指标后整理，多组比较未校正；V 约 6 个月，DM-NW 功效有限；p 值不参与选择，“不显著”不写成“等效”，“显著”也不等于超过实用容忍度。
5. R² 有两种口径：主要指标为相对 MA22 的 R²_OOS；训练均值基准的 R²_OOS 主要反映水平可预测性（MA22 也约 0.93），不宜用于比较模型间的增益。
6. 训练集行的簇指派与 D3 画像预处理参数在 T 上拟合，训练期内属样本内；验证期为冻结参数下的样本外。
7. 诊断缺项：画像重测可靠性、`pf_dev_ac1`/`pf_dollar_auc` 的诊断相关、树模型重要性（gain/SHAP）本批未计算；线性重要性以标准化系数给出（coefficients.csv）。
8. 测试集隔离方式：daily/<market>/<year>.parquet: files starting on/after test_start are not opened; other files are read with pyarrow filters [date < test_start], so test rows are dropped before any pandas frame exists (a straddling file is still physically read). profiles.parquet: pyarrow filter month < month(test_start). After reading, max(date) < test_start is asserted. 不为避免物理读取而重构存储。
9. 与后续完整实验的对照：在相同特征输入、相同解析后父配置、相同代码与依赖版本下，完整实验应复现本批相同单元格；代码或依赖版本不同时不承诺逐位一致，只报告差异及原因。
10. 严格性边界见 report.md：候选空间在看过全期数据摘要后设计；A1 假设；`research_included_pit` 当日标签条件；数据快照。
11. Lasso 未收敛的网格点：0 个。
12. 最优超参数落在预注册网格端点的组合：19 个（NASDAQ D1 ridge alpha=0.1；NASDAQ D3 ridge alpha=1000；NASDAQ D2 K=3 ridge alpha=0.1；NASDAQ D2 K=10 ridge alpha=1000；NYSE D1 ridge alpha=0.1；NYSE D2 K=3 ridge alpha=0.1；NYSE D2 K=5 ridge alpha=0.1；NYSE D2 K=8 ridge alpha=0.1；NYSE D2 K=10 ridge alpha=0.1；NASDAQ D1 lasso alpha=0.0001；NASDAQ D2 K=3 lasso alpha=0.0001；NASDAQ D2 K=5 lasso alpha=0.0001；NASDAQ D2 K=8 lasso alpha=0.0001；NASDAQ D2 K=10 lasso alpha=0.0001；NYSE D1 lasso alpha=0.0001；NYSE D2 K=3 lasso alpha=0.0001；NYSE D2 K=5 lasso alpha=0.0001；NYSE D2 K=8 lasso alpha=0.0001；NYSE D2 K=10 lasso alpha=0.0001）。同一实验内 OLS、Ridge、Lasso 的验证 RMSE 几乎相同，因此不影响结论；网格按预注册保持不变。
13. 首次查看验证指标的实际时间记录在 viewing.json。

