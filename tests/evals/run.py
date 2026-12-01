"""Inspan host behavior evals. See docs/evals.md.

  python3 tests/evals/run.py --host claude|codex|reference (--task ID [--task ID ...] | --all) --out DIR
  python3 tests/evals/run.py --list
  python3 tests/evals/run.py --check-tasks
  python3 tests/evals/run.py --rescore DIR
  python3 tests/evals/run.py --compare BEFORE AFTER [--out FILE] [--format markdown|json]

Exit codes: 0 every task passed (or the mode succeeded), 1 a task failed its checks (or --check-tasks
found a problem), 2 a harness error (stderr JSON {"error": {"code", "message"}}).
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from inspan_evals import EvalError  # noqa: E402
from inspan_evals.build import build_project  # noqa: E402
from inspan_evals.hosts import HOSTS  # noqa: E402
from inspan_evals.report import compare, comparison_markdown, load_summary  # noqa: E402
from inspan_evals.runner import rescore, run  # noqa: E402
from inspan_evals.tasks import load_task, task_ids  # noqa: E402


class Parser(argparse.ArgumentParser):
    """Usage errors are harness errors too: INVALID_INPUT as JSON on stderr, exit 2."""

    def error(self, message):
        raise EvalError('INVALID_INPUT', message)


def parser():
    p = Parser(prog='tests/evals/run.py', description='Run and score Inspan host behavior evals.')
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--list', action='store_true', help='list the tasks')
    mode.add_argument('--check-tasks', action='store_true', help='check every task definition and build its project')
    mode.add_argument('--rescore', metavar='DIR', help='score a saved run again without running a host')
    mode.add_argument('--compare', nargs=2, metavar=('BEFORE', 'AFTER'), help='compare two runs')
    p.add_argument('--host', help=f'{", ".join(HOSTS[:-1])} or {HOSTS[-1]} (the scripted reference solution)')
    p.add_argument('--task', action='append', default=[], metavar='ID', help='task to run (repeatable)')
    p.add_argument('--all', action='store_true', help='run every task')
    p.add_argument('--out', help='new or empty output folder (with --compare: a new markdown or JSON file)')
    p.add_argument('--host-command', metavar='PATH', help='host executable (default: claude or codex on PATH)')
    p.add_argument('--host-args', metavar='ARGS', help='replace the default host flags after the fixed head')
    p.add_argument('--model', help='model passed to the host as --model')
    p.add_argument('--timeout', type=int, default=1800, metavar='SECONDS', help='per-task session limit (default 1800)')
    p.add_argument('--inspan', metavar='PATH', help='inspan CLI the host calls (default: this checkout)')
    p.add_argument('--keep-workdir', action='store_true', help='keep the temporary working folders')
    p.add_argument('--format', choices=('markdown', 'json'), default='markdown', help='--compare output format')
    return p


def emit(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def check_tasks():
    problems = {}
    for task_id in task_ids():
        try:
            task = load_task(task_id)
        except EvalError as exc:
            problems[task_id] = [str(exc)]
            continue
        with tempfile.TemporaryDirectory(prefix='inspan-eval-check-') as temp:
            try:
                build_project(task, Path(temp) / 'app')
            except Exception as exc:  # report every task, not only the first broken one
                problems[task_id] = [f'{type(exc).__name__}: {exc}']
    emit({'kind': 'eval_task_check', 'tasks': len(task_ids()), 'problems': problems})
    return 1 if problems else 0


def main(argv=None):
    args = parser().parse_args(argv)
    if args.list:
        rows = []
        for task_id in task_ids():
            task = load_task(task_id)
            rows.append({'id': task_id, 'category': task['category'], 'language': task['language'],
                         'outcome': task['outcome'], 'title': task['title']})
        emit({'kind': 'eval_tasks', 'tasks': rows})
        return 0
    if args.check_tasks:
        return check_tasks()
    if args.rescore:
        summary = rescore(args.rescore)
        emit({'status': 'rescored', 'out': args.rescore, 'passed': summary['totals']['passed'],
              'tasks': summary['totals']['tasks'], 'scored': summary['totals']['scored'],
              'notScored': summary['run']['notScored']})
        return 0 if summary['totals']['passed'] == summary['totals']['tasks'] else 1
    if args.compare:
        result = compare(load_summary(args.compare[0]), load_summary(args.compare[1]))
        text = (json.dumps(result, ensure_ascii=False, indent=2) + '\n' if args.format == 'json'
                else comparison_markdown(result))
        if args.out:
            try:
                with open(args.out, 'x', encoding='utf-8') as handle:
                    handle.write(text)
            except OSError as exc:
                raise EvalError('OUTPUT_EXISTS', f'--out must be a new file: {exc}') from None
            emit({'status': 'compared', 'out': args.out, 'format': args.format, 'counts': result['counts']})
        else:
            sys.stdout.write(text)
        return 0
    if not args.host or not args.out or bool(args.task) == args.all:
        raise EvalError('INVALID_INPUT', 'a run needs --host, --out and either --task ID or --all')
    summary = run(task_ids() if args.all else args.task, args.host, Path(args.out),
                  host_command_path=args.host_command, model=args.model, host_args=args.host_args,
                  timeout=args.timeout, inspan=args.inspan, keep_workdir=args.keep_workdir)
    emit({'status': 'completed', 'out': str(args.out), 'summary': str(Path(args.out) / 'summary.md'),
          'passed': summary['totals']['passed'], 'tasks': summary['totals']['tasks'],
          'results': [{'taskId': row['taskId'], 'passed': row['passed'], 'outcome': row['outcome']}
                      for row in summary['tasks']]})
    return 0 if summary['totals']['passed'] == summary['totals']['tasks'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except EvalError as exc:
        sys.stderr.write(json.dumps(exc.as_dict(), ensure_ascii=False) + '\n')
        sys.exit(2)
