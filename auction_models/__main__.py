"""python -m auction_models {estimate,run-partial,repeat-check,view,revise,publish,seasonality,run-full,view-full,evaluate-test,publish-full}"""
import argparse

from .partial import publish, revise, run_partial, view


def main(argv=None):
    ap = argparse.ArgumentParser(prog='python -m auction_models')
    sub = ap.add_subparsers(dest='cmd', required=True)
    e = sub.add_parser('estimate', help='timing calibration on training rows (no validation metric) and runtime estimate')
    e.add_argument('config')
    e.add_argument('--data-dir', default=None)
    r = sub.add_parser('run-partial', help='partial run: fit on T, score on V (never loads S); progress without metrics')
    r.add_argument('config', help='partial config, e.g. experiments/daily_v1_prelim_trees.toml')
    r.add_argument('--data-dir', default=None)
    r.add_argument('--compare-with', default=None, help='published partial result dir for a reproduction check')
    r.add_argument('--no-calibration', action='store_true', help='skip the stored runtime estimate')
    c = sub.add_parser('repeat-check', help='fit one point per tree library twice on real data; compare hashes only')
    c.add_argument('config')
    c.add_argument('--data-dir', default=None)
    v = sub.add_parser('view', help='record the first viewing time and print the report')
    v.add_argument('run_dir')
    rv = sub.add_parser('revise', help='derive a revised summary from saved outputs (no refit)')
    rv.add_argument('run_dir')
    rv.add_argument('--name', default='rev1')
    p = sub.add_parser('publish', help='copy summary files (no row-level products) to results/partial-<run_id>/')
    p.add_argument('run_dir')
    p.add_argument('--no-viewing-record', action='store_true',
                   help='publish without viewing.json; README states that the first viewing time was not recorded')
    s = sub.add_parser('seasonality', help='training-period seasonality diagnostics (date < valid_start only)')
    s.add_argument('config')
    s.add_argument('--data-dir', default=None)
    s.add_argument('--publish', action='store_true', help='copy the summary tables to results/seasonality-train-<fp>/')
    f = sub.add_parser('run-full', help='anchors, walk-forward yD_hat, final refit and g_b (date < test_start only)')
    f.add_argument('--daily', default='experiments/daily_v2.toml')
    f.add_argument('--intraday', default='experiments/intraday_v2.toml')
    f.add_argument('--data-dir', default=None)
    vf = sub.add_parser('view-full', help='record the first viewing of a full run and print its validation report')
    vf.add_argument('run_dir')
    et = sub.add_parser('evaluate-test', help='score the frozen models on the test period (once per run)')
    et.add_argument('run_dir')
    et.add_argument('--data-dir', default=None)
    pf = sub.add_parser('publish-full', help='copy summary files of a full run to results/full-<run_id>/')
    pf.add_argument('run_dir')
    a = ap.parse_args(argv)
    if a.cmd == 'estimate':
        from .calibrate import estimate
        estimate(a.config, a.data_dir)
    elif a.cmd == 'run-partial':
        run_partial(a.config, a.data_dir, compare_with=a.compare_with,
                    calibration=False if a.no_calibration else None)
    elif a.cmd == 'repeat-check':
        from .calibrate import repeat_check
        repeat_check(a.config, a.data_dir)
    elif a.cmd == 'run-full':
        from .full import run_full
        run_full(a.daily, a.intraday, a.data_dir)
    elif a.cmd == 'view-full':
        from .full import view_full
        view_full(a.run_dir)
    elif a.cmd == 'evaluate-test':
        from .full import evaluate_test
        evaluate_test(a.run_dir, a.data_dir)
    elif a.cmd == 'publish-full':
        from .full import publish_full
        publish_full(a.run_dir)
    elif a.cmd == 'seasonality':
        from .seasonal import diagnose, publish_diagnostics
        out = diagnose(a.config, a.data_dir)
        if a.publish:
            publish_diagnostics(out)
    elif a.cmd == 'view':
        view(a.run_dir)
    elif a.cmd == 'revise':
        revise(a.run_dir, a.name)
    else:
        publish(a.run_dir, require_viewing=not a.no_viewing_record)


if __name__ == '__main__':
    main()
