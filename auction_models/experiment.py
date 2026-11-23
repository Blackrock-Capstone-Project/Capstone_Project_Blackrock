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
DERIVED = {'daily': {'cluster_id'}, 'intraday': {'yD_hat'}}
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
