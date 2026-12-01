"""Experiment configuration: parsing, partial-run inheritance, column validation, hashes and run identity.

A partial configuration (design M10) `extends` a full configuration and may only narrow its scope:
allowed keys are `extends`, `run_kind` (= "partial"), `title` and `[scope]` with `models` (subset of the
parent's `[models]`), `phase` (= "official_selection") and `periods` (must be exactly train and valid).
Anything else - features, experiments, K, grids, splits, selection parameters, seed - is rejected, so a
partial run can never redefine the study.
"""
import hashlib
import json
import subprocess
import tomllib
from pathlib import Path

import pandas as pd

PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parent

# Columns produced by the experiment layer rather than read from the feature table.
DERIVED = {'daily': {'cluster_id', 'yr_sin', 'yr_cos'}, 'intraday': {'yD_hat'}}   # yr_*: design M11.2 (from date)
# Dictionary stages a model stage may consume.
STAGES = {'daily': {'daily', 'profile'}, 'intraday': {'intraday'}}
PARTIAL_KEYS = {'extends', 'run_kind', 'title', 'scope'}
SCOPE_KEYS = {'models', 'phase', 'periods'}
PARTIAL_PHASES = {'official_selection'}
PARTIAL_PERIODS = ['train', 'valid']


class ConfigError(ValueError):
    pass


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'), default=str)


def _read(path):
    with open(path, 'rb') as fh:
        return tomllib.load(fh)


def load_config(path, dictionary=None):
    """Parse a full or partial configuration; return the resolved dict.

    Keys starting with '_' (source files and their hashes) are provenance and are excluded from
    `config_hash`, so comments or formatting do not change the run identity.
    """
    path = Path(path)
    raw = _read(path)
    if 'extends' in raw:
        extra = set(raw) - PARTIAL_KEYS
        if extra:
            raise ConfigError(f'{path.name}: a partial config may only narrow scope; forbidden keys: {sorted(extra)}')
        if raw.get('run_kind') != 'partial':
            raise ConfigError(f'{path.name}: run_kind must be "partial" when extends is used')
        parent_path = (path.parent / raw['extends']).resolve()
        parent = _read(parent_path)
        if 'extends' in parent:
            raise ConfigError('nested extends is not supported')
        scope = dict(raw.get('scope', {}))
        bad = set(scope) - SCOPE_KEYS
        if bad:
            raise ConfigError(f'{path.name}: unknown [scope] keys {sorted(bad)}')
        models = scope.get('models')
        if not models or not set(models) <= set(parent.get('models', {})):
            raise ConfigError(f'{path.name}: scope.models must be a non-empty subset of the parent [models]')
        if scope.get('phase') not in PARTIAL_PHASES:
            raise ConfigError(f'{path.name}: scope.phase must be one of {sorted(PARTIAL_PHASES)}')
        if scope.get('periods') != PARTIAL_PERIODS:
            raise ConfigError(f'{path.name}: scope.periods must be {PARTIAL_PERIODS}')
        cfg = dict(parent)
        cfg['run_kind'] = 'partial'
        cfg['title'] = raw.get('title', '')
        cfg['scope'] = dict(models=list(models), phase=scope['phase'], periods=list(scope['periods']))
        cfg['_sources'] = {'parent': dict(path=parent_path.name, sha256=sha256_file(parent_path)),
                           'child': dict(path=path.name, sha256=sha256_file(path))}
    else:
        if 'run_kind' in raw or 'scope' in raw:
            raise ConfigError(f'{path.name}: run_kind/scope only allowed in a partial config')
        cfg = dict(raw)
        cfg['run_kind'] = 'full'
        cfg['title'] = ''
        cfg['scope'] = dict(models=list(raw.get('models', {})), phase='full', periods=['train', 'valid', 'test'])
        cfg['_sources'] = {'config': dict(path=path.name, sha256=sha256_file(path))}
    validate_structure(cfg)
    if dictionary is not None:
        validate_columns(cfg, dictionary)
    return cfg


def validate_structure(cfg):
    sets = cfg.get('feature_sets', {})
    for exp in cfg.get('experiment', []):
        for s in exp['sets']:
            if s not in sets:
                raise ConfigError(f'experiment {exp["id"]}: unknown feature set {s}')
    clu = cfg.get('clustering')
    if clu is not None and 'profiles' in sets and clu['profiles'] != sets['profiles']:
        raise ConfigError('clustering.profiles must equal feature_sets.profiles')
    if cfg.get('stage') == 'daily' and any(m in cfg.get('models', {}) for m in TREE_FAMILIES):
        validate_trees(cfg)
    if 'annual' in sets and list(sets['annual']) != ['yr_sin', 'yr_cos']:
        raise ConfigError('feature_sets.annual must be ["yr_sin", "yr_cos"] (design M11.2)')
    sel = cfg.get('selection', {})
    if cfg.get('stage') == 'daily' and 'experiment_order' in sel:
        ids = [e['id'] for e in cfg.get('experiment', [])]
        if sorted(sel['experiment_order']) != sorted(ids):
            raise ConfigError(f'selection.experiment_order {sel["experiment_order"]} must list every experiment {ids}')
    fam = cfg.get('family')
    if fam is not None:
        models = set(cfg.get('models', {}))
        for key in ('selection', 'linear_controls'):
            if not set(fam.get(key, [])) <= models:
                raise ConfigError(f'family.{key} must be configured models')
        if set(fam['selection']) & set(LINEAR_FAMILIES) or not fam['selection']:
            raise ConfigError('family.selection must be a non-empty set of tree families')
        if set(fam.get('not_trained', [])) & models:
            raise ConfigError('family.not_trained models must not have a [models] table in this config')


TREE_FAMILIES = ('lgbm', 'xgb', 'catboost')
LINEAR_FAMILIES = ('ols', 'ridge', 'lasso')
TREE_KEYS = {'learning_rate', 'rounds_per_lr', 'patience_per_lr', 'max_rounds', 'patience', 'metric', 'threads',
             'categorical', 'dow_levels', 'estimate_median_fraction'}
TREE_PARAMS = {'lgbm': {'deterministic', 'force_row_wise', 'force_col_wise'}, 'xgb': {'tree_method'},
               'catboost': {'one_hot_max_size', 'boosting_type'}}


def scaled(per_lr, lr):
    """ceil(per_lr / lr), robust to binary floating point (100 / 0.05 is 2000, not 2000.0000000001)."""
    import math
    return int(math.ceil(round(per_lr / lr, 9)))


def validate_trees(cfg):
    """Design M7b: learning-rate grid, 1/lr scaled max_rounds and patience, fixed categorical and determinism keys."""
    t = cfg.get('trees')
    if t is None:
        raise ConfigError('tree models need a [trees] table (design M7b)')
    missing, extra = TREE_KEYS - set(t), set(t) - TREE_KEYS
    if missing or extra:
        raise ConfigError(f'[trees]: missing {sorted(missing)}, unknown {sorted(extra)}')
    lrs = [float(x) for x in t['learning_rate']]
    if not lrs or len(set(lrs)) != len(lrs) or any(not 0 < x < 1 for x in lrs):
        raise ConfigError('[trees].learning_rate must be distinct values in (0, 1)')
    if len(t['max_rounds']) != len(lrs) or len(t['patience']) != len(lrs):
        raise ConfigError('[trees].max_rounds and patience must align with learning_rate')
    for lr, mr, pa in zip(lrs, t['max_rounds'], t['patience']):
        if mr != scaled(t['rounds_per_lr'], lr) or pa != scaled(t['patience_per_lr'], lr):
            raise ConfigError(f'[trees] lr={lr}: max_rounds/patience must be ceil({t["rounds_per_lr"]}/lr)='
                              f'{scaled(t["rounds_per_lr"], lr)} / ceil({t["patience_per_lr"]}/lr)='
                              f'{scaled(t["patience_per_lr"], lr)}, got {mr} / {pa}')
    if t['metric'] != 'rmse' or cfg.get('selection', {}).get('metric') != 'rmse':
        raise ConfigError('early stopping and selection must both use rmse')
    if not isinstance(t['threads'], int) or t['threads'] < 1:
        raise ConfigError('[trees].threads must be a positive integer')
    if list(t['dow_levels']) != [0, 1, 2, 3, 4]:
        raise ConfigError('[trees].dow_levels must be 0..4 (Mon..Fri)')
    for m in TREE_FAMILIES:
        spec = cfg['models'].get(m)
        if spec is None:
            continue
        if set(spec) != {'grid', 'params'} or not spec['grid']:
            raise ConfigError(f'[models.{m}] must have exactly grid and params (learning rate and rounds come from [trees])')
        if set(spec['params']) != TREE_PARAMS[m]:
            raise ConfigError(f'[models.{m}].params must be exactly {sorted(TREE_PARAMS[m])}')
    lg = cfg['models'].get('lgbm')
    if lg is not None:
        p = lg['params']
        if p['deterministic'] is not True or bool(p['force_row_wise']) == bool(p['force_col_wise']):
            raise ConfigError('lgbm: deterministic = true and exactly one of force_row_wise / force_col_wise')
    cb = cfg['models'].get('catboost')
    if cb is not None:
        k_max = max(cfg['clustering']['k_candidates']) + 1          # clusters + unassigned
        if cb['params']['one_hot_max_size'] < max(k_max, len(t['dow_levels'])):
            raise ConfigError(f'catboost one_hot_max_size must be >= {k_max} so cluster_id is one-hot (no Ctr)')


def all_columns(cfg):
    cols = [c for s in cfg.get('feature_sets', {}).values() for c in s]
    for v in cfg.get('baselines', {}).values():
        cols += v if isinstance(v, list) else ([v] if v not in ('zero',) else [])
    cols += cfg.get('sample', {}).get('core_required', [])
    cols += cfg.get('clustering', {}).get('profiles', [])
    return list(dict.fromkeys(cols))


def validate_columns(cfg, dictionary):
    """Every listed column must be in the feature dictionary with a stage the model stage may use."""
    if isinstance(dictionary, (str, Path)):
        dictionary = pd.read_csv(dictionary)
    stage_of = dict(zip(dictionary.field, dictionary.stage))
    stage = cfg['stage']
    for col in all_columns(cfg):
        if col in DERIVED.get(stage, set()):
            continue
        if col not in stage_of:
            raise ConfigError(f'column {col!r} is not in the feature dictionary')
        if stage_of[col] not in STAGES[stage]:
            raise ConfigError(f'column {col!r} has stage {stage_of[col]!r}, not usable in a {stage} model')


def expand(cfg, experiment_id):
    exp = next((e for e in cfg['experiment'] if e['id'] == experiment_id), None)
    if exp is None:
        raise ConfigError(f'unknown experiment {experiment_id}')
    return list(dict.fromkeys(c for s in exp['sets'] for c in cfg['feature_sets'][s]))


def column_hash(columns):
    return hashlib.sha256(canonical(list(columns)).encode()).hexdigest()


def public(cfg):
    return {k: v for k, v in cfg.items() if not k.startswith('_')}


def config_hash(cfg):
    return hashlib.sha256(canonical(public(cfg)).encode()).hexdigest()


def run_id(cfg, feature_fingerprint, commit):
    payload = dict(run_kind=cfg['run_kind'], config=public(cfg), feature_fingerprint=feature_fingerprint,
                   commit=commit)
    return hashlib.sha256(canonical(payload).encode()).hexdigest()[:12]


def git_state(root=ROOT):
    try:
        commit = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root, capture_output=True, text=True,
                                check=True).stdout.strip()
        dirty = bool(subprocess.run(['git', 'status', '--porcelain'], cwd=root, capture_output=True, text=True,
                                    check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        commit, dirty = None, None
    return dict(commit=commit, dirty=dirty)


def require_clean(state):
    if state['commit'] is None or state['dirty']:
        raise ConfigError('working tree has uncommitted changes (or is not a git checkout); commit before a formal run')
