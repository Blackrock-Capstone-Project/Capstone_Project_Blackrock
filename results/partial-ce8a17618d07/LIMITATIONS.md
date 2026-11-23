# 已知限制（部分实验）

1. 只含基准与线性模型族。K* 与 E* 是线性模型族内按预注册规则得到的暂定结果，不是官方 C_final，不代表全部模型中的胜者；树模型运行后按同一规则在全部模型上重新执行，结论可能改变。
2. 只做单次 T→V 比较：未运行历史锚点、walk-forward、盘中 g_b、T∪V 重训与测试集评估。
3. 线性模型只能利用画像与簇的截距/加性平移，不能利用交互（如 `pf_dev_std` 调节偏离可信度）；D2/D3 在线性模型族下无增益时，只能说明在该市场、线性模型族与样本下画像未提供额外预测价值。
4. V 约 6 个月，DM-NW 检验功效有限；p 值不参与选择，"不显著"不写成"等效"。
5. 训练集行的簇指派与 D3 画像预处理参数在 T 上拟合，训练期内属样本内；验证期为冻结参数下的样本外。
6. 诊断缺项：画像重测可靠性、`pf_dev_ac1`/`pf_dollar_auc` 的诊断相关、树模型重要性（gain/SHAP）本批未计算；线性重要性以标准化系数给出（coefficients.csv）。
7. 测试集隔离方式：daily/<market>/<year>.parquet: files starting on/after test_start are not opened; other files are read with pyarrow filters [date < test_start], so test rows are dropped before any pandas frame exists (a straddling file is still physically read). profiles.parquet: pyarrow filter month < month(test_start). After reading, max(date) < test_start is asserted. 不为避免物理读取而重构存储。
8. 与后续完整实验的对照：在相同特征输入、相同解析后父配置、相同代码与依赖版本下，完整实验应复现本批相同单元格；代码或依赖版本不同时不承诺逐位一致，只报告差异及原因。
9. 严格性边界见 report.md：候选空间在看过全期数据摘要后设计；A1 假设；`research_included_pit` 当日标签条件；数据快照。
10. Lasso 未收敛的网格点：0 个。
11. 首次查看验证指标的实际时间记录在 viewing.json。

