# 已知限制（部分实验，含树模型）

1. 只做单次 T→V 比较：未运行历史锚点、walk-forward、盘中 g_b、T∪V 重训与测试集评估；K*、E* 与模型为暂定结果。
2. 树模型在 V 上提前停止并在 V 上比较，验证 RMSE 含乐观偏差；跨模型族比较不抵消。
3. 触及上限的网格点：16/288（明细见 early_stopping.csv），按规则不延长。
4. 线性模型只能利用画像与簇的截距/加性平移；树模型可利用交互。结论须按市场、模型族、样本表述。
5. 验证集检验是探索性的；V 约 6 个月，DM-NW 功效有限。
6. 树模型重要性：LightGBM 为 gain、XGBoost 为 total_gain、CatBoost 为 PredictionValuesChange（importance.csv），三者口径不同，不可直接横向比较；SHAP 未计算。
7. 逐位一致只在相同库版本、相同环境与线程数下声明（run.json 的 versions 与 environment）。
8. 测试集隔离方式：daily/<market>/<year>.parquet: files starting on/after test_start are not opened; other files are read with pyarrow filters [date < test_start], so test rows are dropped before any pandas frame exists (a straddling file is still physically read). profiles.parquet: pyarrow filter month < month(test_start). After reading, max(date) < test_start is asserted.
9. 首次查看验证指标的实际时间：未记录（研究者决定不运行 `view`；首次查看时间不作为发布条件）。

