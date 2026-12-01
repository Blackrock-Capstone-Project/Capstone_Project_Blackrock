# PARTIAL RUN — 基准、线性与树模型 T→V 比较

run_kind = partial, run_id = 0a4cd62dcdd6

本目录是部分实验：含基准（naive_last、MA22、HAR）、线性模型（OLS、Ridge、Lasso）与树模型（LightGBM、XGBoost、CatBoost），在训练集 T 拟合、验证集 V 比较（树模型在 V 上提前停止）。不含历史锚点、walk-forward、盘中模型、T∪V 重训与测试集；K* 与 E* 为本次所含模型族上的暂定结果，不是官方 C_final。不得与完整实验的 run_id 混用。
