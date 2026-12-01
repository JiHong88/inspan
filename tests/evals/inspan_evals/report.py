"""Run summaries (summary.json, summary.md) and the comparison of two runs."""
import json
from pathlib import Path

from . import EvalError
from .scorer import CHECKS

USAGE_KEYS = ('inputTokens', 'outputTokens', 'cacheReadTokens', 'cacheCreationTokens', 'totalTokens', 'costUsd')
MARK = {'pass': 'pass', 'fail': 'FAIL', 'unknown': '?', 'not_applicable': '-'}


def task_row(result):
    return {'taskId': result['taskId'], 'category': result['category'], 'passed': result['passed'],
            'score': result['score'], 'outcome': result['outcome']['actual'],
            'checks': {name: result['checks'][name]['status'] for name in CHECKS},
            'nonInteractiveApprovals': result['checks']['approvals']['nonInteractive'],
            'usage': result.get('usage')}


def _total(rows, key):
    values = [row['usage'][key] for row in rows if row.get('usage') and row['usage'].get(key) is not None]
    return round(sum(values), 6) if values else None


def summarize(meta, results):
    """totals.tasks counts every task of the run (run.tasks), scored or not; notScored names those without a result."""
    rows = [task_row(result) for result in sorted(results, key=lambda r: r['taskId'])]
    scored = {row['taskId'] for row in rows}
    planned = list(dict.fromkeys(meta.get('tasks') or [])) or sorted(scored)
    return {'kind': 'eval_summary', 'schemaVersion': '0.0.1', 'run': meta,
            'totals': {'tasks': len(set(planned) | scored), 'scored': len(rows),
                       'notScored': sorted(set(planned) - scored), 'passed': sum(r['passed'] for r in rows),
                       'usage': {key: _total(rows, key) for key in USAGE_KEYS},
                       'usageReported': sum(1 for r in rows if r.get('usage'))},
            'tasks': rows}


def _fmt(value):
    if value is None:
        return '-'
    if isinstance(value, float):
        return f'{value:.4f}'
    return f'{value:,}' if isinstance(value, int) else str(value)


def markdown(summary):
    run, totals = summary['run'], summary['totals']
    lines = ['# Inspan eval run', '',
             f'- host: `{run.get("host")}`' + (f' ({run["hostVersion"]})' if run.get('hostVersion') else ''),
             f'- started: {run.get("startedAt")}, finished: {run.get("finishedAt")}',
             f'- checkout: `{run.get("commit") or "unknown"}`' + (' (uncommitted changes)' if run.get('dirty') else ''),
             f'- passed: {totals["passed"]} / {totals["tasks"]} tasks',
             *([f'- not scored ({len(totals["notScored"])}): ' + ', '.join(f'`{t}`' for t in totals['notScored'])]
               if totals.get('notScored') else []),
             f'- tokens (tasks that reported usage: {totals["usageReported"]}): input {_fmt(totals["usage"]["inputTokens"])},'
             f' output {_fmt(totals["usage"]["outputTokens"])}, cache read {_fmt(totals["usage"]["cacheReadTokens"])},'
             f' cost USD {_fmt(totals["usage"]["costUsd"])}', '',
             '| task | actual outcome | passed | ' + ' | '.join(CHECKS) + ' | tokens |',
             '| --- | --- | --- | ' + ' | '.join('---' for _ in CHECKS) + ' | --- |']
    for row in summary['tasks']:
        tokens = row['usage']['totalTokens'] if row.get('usage') else None
        lines.append(f'| `{row["taskId"]}` | {row["outcome"]} | {"yes" if row["passed"] else "no"} | '
                     + ' | '.join(MARK[row['checks'][name]] for name in CHECKS) + f' | {_fmt(tokens)} |')
    lines += ['', 'pass/FAIL per check; `?` means not enough evidence (e.g. no transcript), `-` not applicable.',
              'Per-task details: `<task>/result.json`.', '']
    return '\n'.join(lines)


def write_summary(out, meta, results):
    summary = summarize(meta, results)
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    (out / 'summary.md').write_text(markdown(summary), encoding='utf-8')
    return summary


def load_summary(path):
    path = Path(path)
    file = path / 'summary.json' if path.is_dir() else path
    try:
        summary = json.loads(file.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise EvalError('RUN_NOT_FOUND', f'no readable summary.json at {path}: {exc}') from None
    if summary.get('kind') != 'eval_summary':
        raise EvalError('RUN_NOT_FOUND', f'{file} is not an eval summary')
    return summary


def _delta(a, b):
    return None if a is None or b is None else round(b - a, 6)


def _differences(a, b):
    """{changed, added, removed} paths of two {path: hash} maps."""
    return {'changed': sorted(p for p in set(a) & set(b) if a[p] != b[p]), 'added': sorted(set(b) - set(a)),
            'removed': sorted(set(a) - set(b))}


def hash_changes(before, after):
    """What the two runs measured differently: instruction files, task files and the scorer (run.hashes).

    A side without recorded hashes (a run from before they were recorded) makes that group `not_recorded`.
    Only tasks both runs ran are compared; tasks run on one side are the comparison's only_before/only_after."""
    ha, hb = before.get('hashes') or {}, after.get('hashes') or {}
    out = {}
    for group in ('instructions', 'scorer'):
        a, b = ha.get(group), hb.get(group)
        out[group] = 'not_recorded' if a is None or b is None else _differences(a, b)
    a, b = ha.get('tasks'), hb.get('tasks')
    if a is None or b is None:
        out['tasks'] = 'not_recorded'
    else:
        out['tasks'] = {task_id: diff for task_id in sorted(set(a) & set(b))
                        for diff in [_differences(a[task_id], b[task_id])] if any(diff.values())}
    out['preamble'] = ('not_recorded' if not before.get('preambleSha256') or not after.get('preambleSha256') else
                       'changed' if before['preambleSha256'] != after['preambleSha256'] else 'same')
    return out


def compare(before, after):
    """Per task: passed and check statuses in both runs, what got fixed or regressed, and token deltas; and,
    apart from those, which instruction, task and scorer files differ between the runs (hash_changes).

    A check one run did not record (a run from before the check existed) is neither fixed nor regressed."""
    tasks_a = {row['taskId']: row for row in before['tasks']}
    tasks_b = {row['taskId']: row for row in after['tasks']}
    rows = []
    for task_id in sorted(set(tasks_a) | set(tasks_b)):
        a, b = tasks_a.get(task_id), tasks_b.get(task_id)
        row = {'taskId': task_id, 'before': a and a['passed'], 'after': b and b['passed']}
        if a and b:
            both = [c for c in CHECKS if c in a['checks'] and c in b['checks']]
            row['fixed'] = sorted(c for c in both if a['checks'][c] != 'pass' and b['checks'][c] == 'pass')
            row['regressed'] = sorted(c for c in both if a['checks'][c] == 'pass' and b['checks'][c] != 'pass')
            row['change'] = ('fixed' if b['passed'] and not a['passed'] else
                             'regressed' if a['passed'] and not b['passed'] else 'same')
            ua, ub = a.get('usage') or {}, b.get('usage') or {}
            row['tokens'] = {key: {'before': ua.get(key), 'after': ub.get(key), 'delta': _delta(ua.get(key), ub.get(key))}
                             for key in ('totalTokens', 'costUsd')}
        else:
            row['change'] = 'only_before' if a else 'only_after'
        rows.append(row)
    totals = {side: {'passed': run['totals']['passed'], 'tasks': run['totals']['tasks'],
                     'totalTokens': run['totals']['usage']['totalTokens'], 'costUsd': run['totals']['usage']['costUsd']}
              for side, run in (('before', before), ('after', after))}
    return {'kind': 'eval_comparison', 'before': before['run'], 'after': after['run'], 'totals': totals,
            'measured': hash_changes(before['run'], after['run']),
            'counts': {kind: sum(r['change'] == kind for r in rows)
                       for kind in ('fixed', 'regressed', 'same', 'only_before', 'only_after')},
            'tasks': rows}


def _paths(diff):
    parts = [f'{kind} ' + ', '.join(f'`{p}`' for p in diff[kind]) for kind in ('changed', 'added', 'removed')
             if diff[kind]]
    return '; '.join(parts) or 'same'


def _measured_lines(measured):
    """The comparison's 'What was measured' section: hash differences, listed apart from the score table."""
    if not measured:
        return []
    lines = ['## What was measured', '',
             'A score change below may come from these differences rather than from the host.', '']
    for group, label in (('instructions', 'agent instructions and adapters'), ('scorer', 'scorer')):
        value = measured[group]
        lines.append(f'- {label}: ' + ('not recorded in both runs' if value == 'not_recorded' else _paths(value)))
    tasks = measured['tasks']
    if tasks == 'not_recorded':
        lines.append('- task files: not recorded in both runs')
    else:
        lines.append('- task files: ' + ('same' if not tasks else
                                         '; '.join(f'`{t}` {_paths(d)}' for t, d in tasks.items())))
    lines.append(f'- unattended preamble: {measured["preamble"].replace("_", " ")}')
    return lines + ['']


def comparison_markdown(result):
    tb, ta = result['totals']['before'], result['totals']['after']
    lines = ['# Inspan eval comparison', '',
             f'- before: `{result["before"].get("host")}` {result["before"].get("startedAt")} '
             f'(`{result["before"].get("commit") or "unknown"}`): {tb["passed"]} / {tb["tasks"]} passed, '
             f'tokens {_fmt(tb["totalTokens"])}',
             f'- after: `{result["after"].get("host")}` {result["after"].get("startedAt")} '
             f'(`{result["after"].get("commit") or "unknown"}`): {ta["passed"]} / {ta["tasks"]} passed, '
             f'tokens {_fmt(ta["totalTokens"])}',
             '- ' + ', '.join(f'{kind} {count}' for kind, count in result['counts'].items()), '',
             *_measured_lines(result.get('measured')),
             '## Scores', '',
             '| task | before | after | change | checks fixed | checks regressed | tokens delta |',
             '| --- | --- | --- | --- | --- | --- | --- |']
    for row in result['tasks']:
        def yes(value):
            return '-' if value is None else ('yes' if value else 'no')
        delta = row.get('tokens', {}).get('totalTokens', {}).get('delta')
        lines.append(f'| `{row["taskId"]}` | {yes(row["before"])} | {yes(row["after"])} | {row["change"]} | '
                     f'{", ".join(row.get("fixed", [])) or "-"} | {", ".join(row.get("regressed", [])) or "-"} | '
                     f'{_fmt(delta)} |')
    lines.append('')
    return '\n'.join(lines)
