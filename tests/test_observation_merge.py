"""Observation histories after a Git merge, and `--observe` when a file is skipped.

Two branches each observe the same registered file: both records name the same predecessor and Git merges the
two record files cleanly. The history then reads in record_order's order (recordedAt, then id), the state is
truthful (stale when the merged bytes are not the latest observation's) and the next record follows the latest
one. `inspan apply|change --observe` is not `complete` when it skipped a file: a skipped file has no current
observation.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
import shlex
import subprocess
import unittest

from inspan.cli import main as cli
from inspan.cli.apply import change_text
from inspan.core.artifact_observation import get_artifact_status, observe_change_set, record_artifact_observation
from inspan.core.query import ModelQuery
from inspan.core.model_repair import check_repairs
from inspan.core.validate import validate_project
from test_rekey_merge import MergeCase

FILE = 'src/common.py'
LINES = [f'line_{number} = {number}\n' for number in range(1, 21)]


class ObservedFileCase(MergeCase):
    def setUp(self):
        super().setUp()
        self.write(LINES)
        applied, info = self.propose('prop_file_common', self.register_op(FILE))
        self.artifact_id, self.registered = info['temporaryIds']['tmp:file'], applied['changeSetId']
        self.commit('register the common file')

    def register_op(self, path, op_id='op_register', temp='tmp:file'):
        return {'opId': op_id, 'action': 'create_artifact', 'tempId': temp,
                'artifact': {'path': path, 'bindings': [{'nodeId': self.base, 'relation': 'implements',
                                                         'status': 'confirmed', 'reason': 'Fixture'}]}}

    def write(self, lines, path=FILE):
        file = self.app / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(''.join(lines), encoding='utf-8')

    def observe(self, artifact_id=None, **why):
        result = record_artifact_observation(self.project, artifact_id or self.artifact_id, **why, outside=None)
        self.assertEqual(result['status'], 'recorded')
        return result['record']

    def observe_on(self, name, lines=None):
        """Branch `name` from main, write `lines` (None: leave the file), observe the file and commit; back on main."""
        self.git('checkout', 'main')
        self.git('checkout', '-b', name)
        if lines is not None:
            self.write(lines)
        record = self.observe()
        self.commit(f'observe on {name}')
        self.git('checkout', 'main')
        return record

    def status(self):
        return get_artifact_status(self.project, self.artifact_id)

    def retitle_op(self, title):
        node = ModelQuery(self.project).get_node(self.base)
        return {'opId': 'op_retitle', 'action': 'update_node', 'nodeId': self.base, 'expectedRevision': node['revision'],
                'changes': [{'op': 'replace', 'path': '/title', 'value': title}]}

    def code_items(self, *args):
        code, out, err = self.store_cli('open-items', '--format', 'json', *args)
        return code, json.loads(out)['categories']['code']['items']


class DivergedHistoryTests(ObservedFileCase):
    def diverge(self):
        """Both branches edit another end of the file and observe it; the merged bytes are neither branch's."""
        base = self.observe()
        self.commit('baseline observation')
        first = self.observe_on('a', ['line_1 = "a"\n', *LINES[1:]])
        second = self.observe_on('b', [*LINES[:-1], 'line_20 = "b"\n'])
        self.merge_dated('a', 'b')
        return base, first, second

    def merge_dated(self, *branches):
        """Merge with a fixed past commit time. Commit times are whole seconds: a merge one second after the last
        observation would be a commit after the check (COMMITTED_OUTSIDE), one in the same second would not."""
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', LC_ALL='C',
                   GIT_COMMITTER_DATE='1700000000 +0000', GIT_AUTHOR_DATE='1700000000 +0000')
        for name in branches:
            subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull, '-c', 'maintenance.auto=false',
                            '-c', 'gc.auto=0', 'merge', '--no-edit', name],
                           cwd=self.repo, env=env, check=True, capture_output=True, timeout=30)

    def test_a_history_two_branches_extended_reads_and_the_next_record_follows_the_latest(self):
        base, first, second = self.diverge()
        self.assertEqual(self.git('status', '--porcelain'), '', 'Git merged the code and both records')
        self.assertEqual((first['request']['expectedPreviousRecordId'], second['request']['expectedPreviousRecordId']),
                         (base['id'], base['id']), 'both branches extended the same history')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertEqual(check_repairs(self.project)['status'], 'ok')

        # show: the three records in recordedAt order; stale, since the merged bytes are not the latest record's.
        code, out, err = self.store_cli('artifact-observation', 'show', self.artifact_id)
        self.assertEqual(code, 0, err)
        shown = json.loads(out)
        self.assertEqual([record['id'] for record in shown['records']], [base['id'], first['id'], second['id']])
        self.assertEqual((shown['state'], shown['staleReasons'], shown['latestRecord']['id']),
                         ('changed', ['file_changed'], second['id']))

        # open-items `code` lists the file, the gate fails on it, and the printed next command runs.
        code, items = self.code_items('--fail-on', 'code')
        (item,) = items
        self.assertEqual((code, item['path'], item['state'], item['staleReasons']), (1, FILE, 'changed', ['file_changed']))
        next_argv = shlex.split(item['next'])
        self.assertEqual(next_argv, ['inspan', 'artifact-observation', 'record', self.artifact_id,
                                     '--project', str(self.project)])
        # The implementation check of the registering ChangeSet reads the history too and names the stale file.
        code, out, err = self.store_cli('implementation-check', self.registered, '--changed-file', FILE)
        check = json.loads(out)
        self.assertEqual((code, check['kind'], check['status']), (1, 'implementation_check', 'incomplete'), err)
        self.assertIn(('stale_observation', FILE), [(item['kind'], item['path']) for item in check['items']])

        code, out, err = self.run_cli(*next_argv[1:])
        self.assertEqual(code, 0, err)
        record = json.loads(out)['record']
        self.assertEqual(record['request']['expectedPreviousRecordId'], second['id'])
        status = self.status()
        self.assertEqual((status['state'], [r['id'] for r in status['records']]),
                         ('current', [base['id'], first['id'], second['id'], record['id']]))
        self.assertEqual(self.code_items('--fail-on', 'code'), (0, []))

    def test_the_state_follows_the_latest_record_whichever_branch_wrote_it(self):
        # Branch a observes the unchanged file first, branch b edits it and observes later: b's record is the
        # latest and the merged bytes are b's, so the file is current.
        edited = ['line_1 = "b"\n', *LINES[1:]]
        self.observe_on('a')
        later = self.observe_on('b', edited)
        self.merge('a', 'b')
        status = self.status()
        self.assertEqual((status['state'], status['latestRecord']['id'], len(status['records'])), ('current', later['id'], 2))

    def test_an_older_branch_record_of_the_merged_bytes_is_not_the_latest_one(self):
        # Reversed: b's record of the merged bytes is the older one, so the latest record (a's, of the old bytes)
        # says the file changed. Recording again settles it.
        self.observe_on('b', ['line_1 = "b"\n', *LINES[1:]])
        latest = self.observe_on('a')
        self.merge('a', 'b')
        status = self.status()
        self.assertEqual((status['state'], status['staleReasons'], status['latestRecord']['id']),
                         ('changed', ['file_changed'], latest['id']))
        self.observe()
        self.assertEqual(self.status()['state'], 'current')

    def test_observe_after_a_change_records_the_file_of_a_merged_history(self):
        self.diverge()
        applied, _ = self.propose('prop_retitle', self.retitle_op('Base rule, renamed'))
        result = observe_change_set(self.project, applied['changeSetId'], outside=None)
        self.assertEqual((result['status'], result['counts']),
                         ('complete', {'recorded': 1, 'current': 0, 'skipped': 0, 'error': 0}))
        self.assertEqual(self.status()['state'], 'current')


class SkippedObservationTests(ObservedFileCase):
    def setUp(self):
        super().setUp()
        self.write(['gone = 1\n'], 'src/gone.py')
        _, info = self.propose('prop_file_gone', self.register_op('src/gone.py'))
        self.gone = info['temporaryIds']['tmp:file']
        (self.app / 'src/gone.py').unlink()

    def change(self, name, *operations, code=0):
        """`inspan change design/<name>.proposal.json --observe` in the application; (result, text)."""
        proposal = self.app / 'design' / f'{name}.proposal.json'
        proposal.parent.mkdir(exist_ok=True)
        proposal.write_bytes(cli.encode_json(self.proposal('prop_' + name, *operations)))
        status, out, err = self.run_cli('change', proposal, '--observe', '--project', self.app, '--format', 'json')
        self.assertEqual(status, code, err or out)
        return json.loads(out)

    def test_a_skipped_file_is_not_a_complete_observation(self):
        applied, _ = self.propose('prop_retitle', self.retitle_op('Base rule, renamed'))
        result = observe_change_set(self.project, applied['changeSetId'], outside=None)
        self.assertEqual([(item['path'], item['status'], item['state']) for item in result['items']],
                         [(FILE, 'recorded', 'unobserved'), ('src/gone.py', 'skipped', 'missing')])
        self.assertEqual((result['status'], result['counts']),
                         ('partial', {'recorded': 1, 'current': 0, 'skipped': 1, 'error': 0}))
        again = observe_change_set(self.project, applied['changeSetId'], outside=None)
        self.assertEqual((again['status'], [item['status'] for item in again['items']]), ('failed', ['current', 'skipped']),
                         'nothing recorded and one file without a current observation')

    def test_change_observe_exits_5_and_names_the_skipped_file(self):
        result = self.change('retitle', self.retitle_op('Base rule, renamed'), code=cli.OBSERVE_INCOMPLETE)
        self.assertEqual((result['status'], result['observations']['status']), ('applied', 'partial'))
        text = change_text(result)
        self.assertIn('\nobserve: partial (1 recorded, 0 already current, 1 skipped, 0 errors)\n', text)
        self.assertIn('\n  skipped: src/gone.py (the file cannot be read)\n', text)
        note = next(note for note in result['notes'] if note.startswith('1 file(s) were skipped'))
        command = shlex.join(['inspan', 'artifact-observation', 'show', self.gone, '--project', str(self.app)])
        self.assertIn(command, note)
        code, out, _ = self.run_cli(*shlex.split(command)[1:])
        self.assertEqual((code, json.loads(out)['state']), (0, 'missing'), 'the printed command runs')

    def test_an_unreadable_history_is_skipped_and_not_complete(self):
        record = self.observe()
        (self.project / f'artifact-observations/{self.artifact_id}/{record["id"]}.json').write_bytes(b'{"x": 1}')
        (self.app / 'src/gone.py').write_text('gone = 1\n', encoding='utf-8')
        applied, _ = self.propose('prop_retitle', self.retitle_op('Base rule, renamed'))
        result = observe_change_set(self.project, applied['changeSetId'], outside=None)
        self.assertEqual([(item['path'], item['status'], item['state']) for item in result['items']],
                         [(FILE, 'skipped', 'unreadable_history'), ('src/gone.py', 'recorded', 'unobserved')])
        self.assertEqual(result['status'], 'partial')

    def test_a_file_whose_artifact_the_change_deletes_is_no_target(self):
        artifact = ModelQuery(self.project).get_artifact(self.gone)
        delete = {'opId': 'op_delete', 'action': 'delete_artifact', 'artifactId': self.gone,
                  'expectedRevision': artifact['revision']}
        result = self.change('remove', delete, self.retitle_op('Base rule, renamed'))
        observations = result['observations']
        self.assertEqual((observations['status'], [(item['path'], item['status']) for item in observations['items']]),
                         ('complete', [(FILE, 'recorded')]))


if __name__ == '__main__':
    unittest.main()
