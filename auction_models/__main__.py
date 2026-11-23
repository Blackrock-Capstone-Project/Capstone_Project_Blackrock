"""python -m auction_models {run-partial,view,revise,publish}"""
import argparse

from .partial import publish, revise, run_partial, view


def main(argv=None):
    ap = argparse.ArgumentParser(prog='python -m auction_models')
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('run-partial', help='baselines + linear family, fit on T, scored on V (never loads S)')
    r.add_argument('config', help='partial config, e.g. experiments/daily_v1_prelim.toml')
    r.add_argument('--data-dir', default=None)
    v = sub.add_parser('view', help='record the first viewing time and print the report')
    v.add_argument('run_dir')
    rv = sub.add_parser('revise', help='derive a revised summary from saved outputs (no refit)')
    rv.add_argument('run_dir')
    rv.add_argument('--name', default='rev1')
    p = sub.add_parser('publish', help='copy summary files (no row-level products) to results/partial-<run_id>/')
    p.add_argument('run_dir')
    a = ap.parse_args(argv)
    if a.cmd == 'run-partial':
        run_partial(a.config, a.data_dir)
    elif a.cmd == 'view':
        view(a.run_dir)
    elif a.cmd == 'revise':
        revise(a.run_dir, a.name)
    else:
        publish(a.run_dir)


if __name__ == '__main__':
    main()
