"""Window-scoped preprocessing: winsorize, standardize, median imputation with missing indicator, one-hot.

Every parameter is fitted on the rows passed to `fit` (the fit window) and frozen; `transform` never refits.
"""
import numpy as np
import pandas as pd

# Fixed category sets for categorical core columns (dow: 0=Mon .. 4=Fri; reference = first level).
CATEGORIES = {'dow': [0, 1, 2, 3, 4]}


def _floats(x):
    return [None if not np.isfinite(v) else float(v) for v in np.asarray(x, float)]


class Winsor:
    """Per-column quantile clipping fitted on non-missing values."""

    def __init__(self, q=(0.01, 0.99)):
        self.q = tuple(q)

    def fit(self, frame):
        self.columns = list(frame.columns)
        x = frame.to_numpy(float)
        self.lo = np.array([np.quantile(c[np.isfinite(c)], self.q[0]) for c in x.T])
        self.hi = np.array([np.quantile(c[np.isfinite(c)], self.q[1]) for c in x.T])
        return self

    def transform(self, frame):
        x = frame[self.columns].to_numpy(float)
        return pd.DataFrame(np.clip(x, self.lo, self.hi), columns=self.columns, index=frame.index)

    def to_dict(self):
        return dict(q=list(self.q), columns=self.columns, lo=_floats(self.lo), hi=_floats(self.hi))


class Standardizer:
    """z-score with population std; zero-variance columns are centred only (scale 1)."""

    def fit(self, x):
        x = np.asarray(x, float)
        self.mean = x.mean(axis=0)
        sd = x.std(axis=0)
        self.scale = np.where(sd > 0, sd, 1.0)
        return self

    def transform(self, x):
        return (np.asarray(x, float) - self.mean) / self.scale

    def to_dict(self):
        return dict(mean=_floats(self.mean), scale=_floats(self.scale))


class LinearDesign:
    """Design matrix for linear models.

    numeric: used as is (must be complete); bools -> 0/1; categorical: one-hot against a fixed category list,
    dropping the reference level; impute: median-imputed (median of fit rows) with one shared indicator
    column `missing_flag` (1 where the row's `missing_source` is True). All resulting columns are then
    standardized on the fit rows, so Ridge/Lasso penalties are scale-free and coefficients are standardized.
    """

    def __init__(self, numeric=(), boolean=(), categorical=None, impute=(), missing_flag=None, missing_source=None):
        self.numeric, self.boolean = list(numeric), list(boolean)
        self.categorical = dict(categorical or {})   # col -> (levels, reference)
        self.impute = list(impute)
        self.missing_flag, self.missing_source = missing_flag, missing_source

    def _raw(self, df):
        parts, names = [], []
        for c in self.numeric:
            v = df[c].to_numpy(float)
            if np.isnan(v).any():
                raise ValueError(f'numeric column {c} has missing values in the design rows')
            parts.append(v); names.append(c)
        for c in self.boolean:
            parts.append(df[c].to_numpy(bool).astype(float)); names.append(c)
        for c, (levels, ref) in self.categorical.items():
            vals = df[c].to_numpy()
            unknown = ~pd.Series(vals).isin(levels).to_numpy()
            if unknown.any():
                raise ValueError(f'{c}: values outside the fixed category set: {sorted(set(vals[unknown]))[:5]}')
            for lv in levels:
                if lv == ref:
                    continue
                parts.append((vals == lv).astype(float)); names.append(f'{c}={lv}')
        for c in self.impute:
            v = df[c].to_numpy(float)
            parts.append(np.where(np.isnan(v), self.medians[c], v)); names.append(c)
        if self.missing_flag:
            parts.append(df[self.missing_source].to_numpy(bool).astype(float)); names.append(self.missing_flag)
        return np.column_stack(parts) if parts else np.empty((len(df), 0)), names

    def fit(self, df):
        self.medians = {c: float(np.nanmedian(df[c].to_numpy(float))) for c in self.impute}
        raw, self.names = self._raw(df)
        self.std = Standardizer().fit(raw)
        return self

    def transform(self, df):
        raw, names = self._raw(df)
        assert names == self.names
        return self.std.transform(raw)

    def to_dict(self):
        return dict(columns=self.names, numeric=self.numeric, boolean=self.boolean,
                    categorical={c: dict(levels=[str(x) for x in lv], reference=str(ref))
                                 for c, (lv, ref) in self.categorical.items()},
                    impute_medians=self.medians, missing_flag=self.missing_flag, standardize=self.std.to_dict())


def design_for(columns, frame_dtypes, cluster_levels=None, cluster_reference=None, impute=(), missing_source=None):
    """Classify configured columns into a LinearDesign (column roles follow dtype and the fixed category sets)."""
    numeric, boolean, categorical = [], [], {}
    for c in columns:
        if c == 'cluster_id':
            categorical[c] = (list(cluster_levels), cluster_reference)
        elif c in CATEGORIES:
            categorical[c] = (CATEGORIES[c], CATEGORIES[c][0])
        elif c in impute:
            continue
        elif frame_dtypes[c] == bool:
            boolean.append(c)
        else:
            numeric.append(c)
    imp = [c for c in columns if c in impute]
    return LinearDesign(numeric, boolean, categorical, imp, 'pf_missing' if imp else None,
                        missing_source if imp else None)


class TreeDesign:
    """Input frame for tree models (design M7b): configured columns in order, no scaling or imputation.

    numeric: float, must be complete unless listed in `nan_ok` (profiles: NaN passed to the tree as is);
    boolean -> 0/1 float; categorical: values must lie in the fixed category set (else ValueError, never mapped to
    'unassigned'); labels are strings. For lgbm / xgb the column is a pandas Categorical with the full fixed
    category list (so codes do not depend on which levels a window happens to contain); for catboost it is a
    plain string column passed through `cat_features`.
    """

    def __init__(self, columns, numeric, boolean, categorical, nan_ok=()):
        self.columns, self.numeric, self.boolean = list(columns), list(numeric), list(boolean)
        self.categorical = {c: [str(v) for v in lv] for c, lv in categorical.items()}
        self.nan_ok = list(nan_ok)

    def _labels(self, df, c):
        vals = pd.Series(df[c].to_numpy()).astype(str)
        unknown = ~vals.isin(self.categorical[c]).to_numpy()
        if unknown.any():
            raise ValueError(f'{c}: values outside the fixed category set: {sorted(set(vals[unknown]))[:5]}')
        return vals.to_numpy(object)

    def frame(self, df, library):
        out = {}
        for c in self.columns:
            if c in self.categorical:
                lab = self._labels(df, c)
                out[c] = lab if library == 'catboost' else pd.Categorical(lab, categories=self.categorical[c])
            elif c in self.boolean:
                out[c] = df[c].to_numpy(bool).astype(float)
            else:
                v = df[c].to_numpy(float)
                if c not in self.nan_ok and np.isnan(v).any():
                    raise ValueError(f'numeric column {c} has missing values in the design rows')
                out[c] = v
        return pd.DataFrame(out, columns=self.columns)

    def empty_levels(self, df):
        """Levels of the fixed set without rows in `df` (allowed; recorded)."""
        return {c: [lv for lv in levels if lv not in set(self._labels(df, c))] for c, levels in self.categorical.items()}

    def cat_features(self):
        return [c for c in self.columns if c in self.categorical]

    def to_dict(self):
        return dict(columns=self.columns, numeric=self.numeric, boolean=self.boolean, categorical=self.categorical,
                    nan_passed=self.nan_ok, scaling='none', imputation='none (NaN passed to the tree)')


def tree_design_for(columns, frame_dtypes, cluster_levels=None, dow_levels=None, nan_ok=()):
    numeric, boolean, categorical = [], [], {}
    for c in columns:
        if c == 'cluster_id':
            categorical[c] = list(cluster_levels)
        elif c == 'dow':
            categorical[c] = list(dow_levels if dow_levels is not None else CATEGORIES['dow'])
        elif frame_dtypes[c] == bool:
            boolean.append(c)
        else:
            numeric.append(c)
    return TreeDesign(columns, numeric, boolean, categorical, [c for c in columns if c in nan_ok])
