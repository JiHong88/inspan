#!/usr/bin/env python3
"""Run the complete unittest suite in independent, module-preserving processes."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
import unittest
import uuid


ROOT = Path(__file__).resolve().parents[1]
STATUSES = ('pass', 'skip', 'expected_failure', 'unexpected_success', 'fail', 'error')
BAD = {'unexpected_success', 'fail', 'error'}


@contextmanager
def test_directory(directory):
    previous, old_path = Path.cwd(), sys.path[:]
    try:
        os.chdir(directory)
        sys.path.insert(0, str(directory))
        yield
    finally:
        os.chdir(previous)
        sys.path[:] = old_path


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def discover(directory):
    loader = unittest.TestLoader()
    with test_directory(directory):
        tests = list(flatten(loader.discover(str(directory))))
    if loader.errors:
        raise ValueError('test discovery failed:\n' + '\n'.join(loader.errors))
    if not tests:
        raise ValueError('test discovery found no tests')
    counts = Counter(test.id() for test in tests)
    duplicates = [name for name, count in counts.items() if count != 1]
    if duplicates:
        raise ValueError('duplicate discovered test IDs: ' + ', '.join(duplicates))
    modules = defaultdict(list)
    for test in tests:
        # unittest creates a synthetic test for SkipTest raised while importing a module.
        module = test._testMethodName if type(test).__name__ == 'ModuleSkipped' else type(test).__module__
        modules[module].append(test)
    return dict(modules)


def read_timings(path):
    if path is None:
        return {}
    values = json.loads(Path(path).read_text(encoding='utf-8'))
    if not valid_timings(values):
        raise ValueError('timings must map module names to finite, nonnegative seconds')
    return values


def valid_timings(values):
    return isinstance(values, dict) and all(isinstance(name, str) and not isinstance(value, bool)
            and isinstance(value, (int, float)) and math.isfinite(value) and value >= 0
            for name, value in values.items())


def split_modules(modules, workers, timings):
    batches = [[] for _ in range(min(workers, len(modules)))]
    totals = [0.0] * len(batches)
    for name in sorted(modules, key=lambda name: (-timings.get(name, len(modules[name])), name)):
        index = min(range(len(batches)), key=lambda index: (totals[index], index))
        batches[index].append(name)
        totals[index] += timings.get(name, len(modules[name]))
    # Keep the normal module order inside each worker, including module/class fixtures.
    return [sorted(batch) for batch in batches]


class TimedResult(unittest.TextTestResult):
    def __init__(self, stream, descriptions, verbosity, expected):
        super().__init__(stream, descriptions, verbosity)
        self.expected = expected
        self.rows = []
        self.fixtures = []
        self.active = None

    def startTest(self, test):
        super().startTest(test)
        self.active = {'id': test.id(), 'status': 'pass', 'durationSeconds': 0.0, 'details': []}
        self.rows.append(self.active)
        self.started = time.perf_counter()

    def stopTest(self, test):
        self.active['durationSeconds'] = round(time.perf_counter() - self.started, 6)
        self.active = None
        super().stopTest(test)

    def outcome(self, test, status, detail):
        if self.active is not None:
            if STATUSES.index(status) > STATUSES.index(self.active['status']):
                self.active['status'] = status
            self.active['details'].append(detail)
            return
        name = test.id()
        self.fixtures.append({'id': name, 'status': status, 'details': [detail]})
        # These SkipTest outcomes bypass startTest. Count each affected test as skipped,
        # preserving the reason instead of treating an unexecuted class/module as a pass.
        if status == 'skip' and name.startswith(('setUpClass (', 'setUpModule (')) and name.endswith(')'):
            prefix = name.split('(', 1)[1][:-1] + '.'
            for test_id in self.expected:
                if test_id.startswith(prefix):
                    self.rows.append({'id': test_id, 'status': 'skip', 'durationSeconds': 0.0, 'details': [detail]})

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.outcome(test, 'fail', self._exc_info_to_string(err, test))

    def addError(self, test, err):
        super().addError(test, err)
        self.outcome(test, 'error', self._exc_info_to_string(err, test))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.outcome(test, 'skip', reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.outcome(test, 'expected_failure', self._exc_info_to_string(err, test))

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.outcome(test, 'unexpected_success', 'expected failure unexpectedly passed')

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self.outcome(test, 'fail' if issubclass(err[0], test.failureException) else 'error',
                         subtest.id() + '\n' + self._exc_info_to_string(err, subtest))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def worker(plan_path, result_path):
    plan = json.loads(Path(plan_path).read_text(encoding='utf-8'))
    report = {'version': 1, 'runId': plan['runId'], 'worker': plan['worker'], 'expectedIds': plan['expectedIds'],
              'tests': [], 'fixtures': [], 'runnerErrors': [], 'moduleSeconds': {}}
    started = time.perf_counter()
    try:
        directory = Path(plan['testsDir'])
        modules = discover(directory)
        selected = [test for name in plan['modules'] for test in modules[name]]
        if sorted(test.id() for test in selected) != sorted(plan['expectedIds']):
            raise ValueError('worker discovery differs from the assigned test IDs')
        with test_directory(directory):
            report['testsRun'] = 0
            for name in plan['modules']:
                expected = [test.id() for test in modules[name]]
                runner = unittest.TextTestRunner(verbosity=2, resultclass=lambda *args: TimedResult(*args, expected))
                module_started = time.perf_counter()
                result = runner.run(unittest.TestSuite(modules[name]))
                report['moduleSeconds'][name] = round(time.perf_counter() - module_started, 6)
                report['tests'].extend(result.rows)
                report['fixtures'].extend(result.fixtures)
                report['testsRun'] += result.testsRun
    except BaseException:
        report['runnerErrors'].append(traceback.format_exc())
    report['durationSeconds'] = round(time.perf_counter() - started, 6)
    errors = validate_report(report, plan)
    report['validationErrors'] = errors
    write_json(result_path, report)
    return int(bool(errors))


def validate_report(report, plan):
    errors = []
    if not isinstance(report, dict):
        return ['worker report is not an object']
    for field, value in (('version', 1), ('runId', plan['runId']), ('worker', plan['worker']),
                         ('expectedIds', plan['expectedIds'])):
        if report.get(field) != value:
            errors.append(f'worker report {field} does not match the current assignment')
    rows = report.get('tests')
    if not isinstance(rows, list):
        return errors + ['worker tests are not a list']
    ids = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('id'), str) or row.get('status') not in STATUSES:
            errors.append('invalid test result row')
            continue
        seconds = row.get('durationSeconds')
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds < 0:
            errors.append(f'invalid duration: {row["id"]}')
        ids.append(row['id'])
        if row['status'] in BAD:
            errors.append(f'{row["status"]}: {row["id"]}')
    counts = Counter(ids)
    for name, count in counts.items():
        if count != 1:
            errors.append(f'duplicate result: {name}')
    missing, extra = set(plan['expectedIds']) - set(ids), set(ids) - set(plan['expectedIds'])
    if missing:
        errors.append('missing test results: ' + ', '.join(sorted(missing)))
    if extra:
        errors.append('unassigned test results: ' + ', '.join(sorted(extra)))
    fixtures = report.get('fixtures')
    if not isinstance(fixtures, list) or any(not isinstance(row, dict) or row.get('status') != 'skip' for row in fixtures):
        errors.append('test fixture error or malformed fixture results')
    if report.get('runnerErrors') != []:
        errors.append('worker runner errors or missing runner status')
    if not valid_timings(report.get('moduleSeconds')):
        errors.append('malformed module timings')
    return errors


def accounted_report(report, plan):
    """Preserve genuine failed outcomes in totals, but never trust another run's report."""
    if not isinstance(report, dict) or any(report.get(field) != plan[field] for field in ('runId', 'worker', 'expectedIds')):
        return {'tests': [], 'fixtures': []}
    rows = report.get('tests')
    if not isinstance(rows, list) or any(not isinstance(row, dict) or not isinstance(row.get('id'), str)
                                       or row.get('status') not in STATUSES for row in rows):
        return {'tests': [], 'fixtures': []}
    fixtures = report.get('fixtures')
    timings = report.get('moduleSeconds')
    return {**report, 'fixtures': fixtures if isinstance(fixtures, list) else [],
            'moduleSeconds': timings if valid_timings(timings) else {}}


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def run(directory, output, workers, timings):
    started = time.perf_counter()
    modules = discover(directory)
    batches = split_modules(modules, workers, timings)
    # A new directory prevents stale reports from a previous attempt proving this run.
    output.mkdir(parents=True, exist_ok=False)
    run_id = uuid.uuid4().hex
    processes, streams, plans = [], [], []
    errors, reports = [], []
    try:
        for index, names in enumerate(batches):
            plan = {'runId': run_id, 'worker': index + 1, 'testsDir': str(directory), 'modules': names,
                    'expectedIds': [test.id() for name in names for test in modules[name]]}
            plans.append(plan)
            stem = output / f'worker-{index + 1}'
            write_json(stem.with_suffix('.plan.json'), plan)
            stream = stem.with_suffix('.log').open('w', encoding='utf-8')
            streams.append(stream)
            command = [sys.executable, str(Path(__file__).resolve()), '--worker-plan', str(stem.with_suffix('.plan.json')),
                       '--worker-result', str(stem.with_suffix('.json'))]
            processes.append(subprocess.Popen(command, cwd=directory, stdout=stream, stderr=subprocess.STDOUT))
            print(f'Worker {index + 1}: {len(names)} modules, {len(plan["expectedIds"])} tests', flush=True)
        for index, process in enumerate(processes):
            code = process.wait()
            if code:
                errors.append(f'worker {index + 1} exited with status {code}')
            try:
                report = json.loads((output / f'worker-{index + 1}.json').read_text(encoding='utf-8'))
                report_errors = validate_report(report, plans[index])
                errors.extend(f'worker {index + 1}: {error}' for error in report_errors)
                reports.append(accounted_report(report, plans[index]))
            except (OSError, ValueError, TypeError) as exc:
                errors.append(f'worker {index + 1}: missing or invalid report: {exc}')
    except BaseException:
        errors.append(traceback.format_exc())
    finally:
        for process in processes:
            try:
                stop_process(process)
            except (OSError, subprocess.TimeoutExpired) as exc:
                errors.append(f'could not stop worker: {exc}')
        for stream in streams:
            stream.close()
    rows = [row for report in reports for row in report['tests']]
    counts = {status: sum(row['status'] == status for row in rows) for status in STATUSES}
    expected_ids = [test.id() for tests in modules.values() for test in tests]
    actual_ids = [row['id'] for row in rows]
    if Counter(actual_ids) != Counter(expected_ids):
        errors.append('combined results do not cover every discovered test exactly once')
    module_seconds = {name: seconds for report in reports for name, seconds in report.get('moduleSeconds', {}).items()}
    summary = {'version': 1, 'runId': run_id, 'status': 'fail' if errors else 'pass', 'workers': len(batches),
               'expectedIds': expected_ids, 'tests': rows, 'counts': counts, 'errors': errors,
               'fixtures': [row for report in reports for row in report.get('fixtures', [])],
               'moduleSeconds': module_seconds, 'durationSeconds': round(time.perf_counter() - started, 6)}
    write_json(output / 'summary.json', summary)
    write_json(output / 'timings.json', module_seconds)
    print(f'{summary["status"]}: {len(rows)}/{len(expected_ids)} accounted tests; {counts}', flush=True)
    for error in errors:
        print(error, file=sys.stderr)
    print(f'Results: {output / "summary.json"}', flush=True)
    return int(bool(errors))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--tests-dir', type=Path, default=ROOT / 'tests')
    parser.add_argument('--output', type=Path, default=ROOT / 'runs' / 'ci-tests')
    parser.add_argument('--timings', type=Path, help='JSON mapping module names to measured or estimated seconds')
    parser.add_argument('--list', action='store_true', help='discover and show assignments without running tests')
    parser.add_argument('--worker-plan', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--worker-result', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker_plan is not None:
        if args.worker_result is None:
            parser.error('--worker-result is required for a worker')
        return worker(args.worker_plan.resolve(), args.worker_result.resolve())
    if args.workers < 1:
        parser.error('--workers must be at least one')
    try:
        directory, output = args.tests_dir.resolve(), args.output.resolve()
        timings = read_timings(args.timings)
        if args.list:
            modules = discover(directory)
            print(json.dumps({'modules': {name: [test.id() for test in tests] for name, tests in modules.items()},
                              'batches': split_modules(modules, args.workers, timings)}, indent=2))
            return 0
        return run(directory, output, args.workers, timings)
    except (OSError, ValueError) as exc:
        print(f'CI test runner: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
