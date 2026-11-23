# PARTIAL RUN — 基准与线性模型初步验证结果

run_kind = partial, run_id = ce8a17618d07

本目录是部分实验：只含基准（naive_last、MA22、HAR）与线性模型（OLS、Ridge、Lasso），在训练集 T 拟合、验证集 V 比较。不含树模型、历史锚点、walk-forward、盘中模型与测试集；K* 与 E* 为线性模型族内的暂定结果，不是全部模型的最终选择。不得与完整实验的 run_id 混用。
