# Training-period seasonality diagnostics (design M11.2)

Descriptive tables computed on evaluation-sample rows with 2022-04-01 <= date < 2025-01-01 only; the validation and test periods were not read. Used to motivate the annual-cycle experiment D1Y, which was proposed after partial validation results had been viewed (not a pre-registered hypothesis). Nothing here enters any selection.

- `month_year.csv`: market x year x month: rows, securities, sessions, mean y, mean y - a_ma22, mean in-sample HAR residual, session-clustered standard errors.
- `month_repeat.csv`: per calendar month, the HAR residual across years (Jan-Mar: 2 years; Apr-Dec: 3).
- `year_pair_correlation.csv`: correlation of monthly HAR-residual profiles between years.
- `summary.json`: share of session-level HAR-residual variance explained by calendar month and by year-month; leave-one-year-out squared-error reduction from other years' month means.
- `excluded_sessions.csv`: sessions by type; index-rebalance closes (event_day) and XNYS half days are masked upstream and absent from every evaluation sample, so seasonal statements cover ordinary sessions only.
