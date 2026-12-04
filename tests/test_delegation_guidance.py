"""Delegating code to sub-agents: the rules every delivery path states, and the facts those rules rest on.

The rules are prompt text (agents/, adapters/, docs/): Core cannot enforce who links a file. The first class pins
them where a host AI and its sub-agents read them. The second runs the real CLI on a new managed application and
checks what the rules claim: a sub-agent's implementation check is not the gate, and prompt, agent-definition and
eval files are not code until an asset extension is registered. The third merges two branches that registered one
shared file: the check, the gate and `inspan change` fail, reads still work.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from pathlib import Path
import shlex
import unittest

from test_artifact_path_merge import ERROR, PathMergeCase, binding
from test_init_preset import PresetJourney
from inspan.ai.agent_adapter import instruction_sections
from inspan.core.model_store import project_lock
from inspan.core.project import MANAGED_GATE

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / 'agents'


def flat(text):
    return ' '.join(text.split())


def section(role, section_id):
    [found] = [s for s in instruction_sections(role) if s['id'] == section_id]
    return flat(found['content'])


def paragraph(path, start):
    """The paragraph (to the next blank line) of one file that starts with `start`, whitespace folded."""
    [found] = [p for p in path.read_text(encoding='utf-8').split('\n\n') if flat(p).startswith(start)]
    return flat(found)


class DelegationRuleTests(unittest.TestCase):
    """Each path a host AI or a sub-agent loads says who writes and who links."""

    def test_the_delegation_section_states_every_rule(self):
        text = section('implementation', 'delegation')
        for rule in (
                # 1. the target is handed out; the sub-agent writes code and reports
                'Give each sub-agent the Node key(s) and the ChangeSet ID its files are for',
                'It reports back every path it wrote or changed',
                'runs no Core write command: no `--suggest-out` draft, no `inspan change`',
                'only when the orchestrator explicitly assigns it the link step, and then its own files alone: '
                '`--file` for each and a draft name of its own',
                # the edit hook's note to a sub-agent has no such exception: the task that assigns the step says so
                "Claude Code's edit hook tells a sub-agent (a hook input with `agent_id`) to run no inspan command "
                'for the file and to report it',
                "Say in that task that the assignment replaces the hook's note",
                # 2. the orchestrator links; a sub-agent's check is not the gate
                '`inspan implementation-check <chg> --suggest-out <draft> --file <path>` with one `--file` per '
                'reported path',
                '`inspan change <draft> --observe --wait 30`',
                'is only listed by the draft (`candidates`): bind it with `update_artifact` (`basis: authored`, '
                '`forChangeSet`)',
                'Under `implementation.findings: warn` (lite) the check is `complete` with nothing linked',
                "a sub-agent cannot reach `complete` while a sibling's files are unregistered",
                # 3. worktrees
                'Run the link loop there only when the design ChangeSet is in that copy (`inspan log` lists it)',
                'If the design change is not in this checkout, write code only and link it after the merge, in the '
                'main checkout',
                'Register and observe a shared file (`conftest.py`, a helper) in one place only',
                'the check, the gate and `inspan change` fail on the merged model with `duplicate artifact path` '
                '(reads such as `inspan get` still work) until the Artifacts are merged (`inspan repair --check` '
                'prints how)',
                # 4. authored
                'Claim it for a file a sub-agent reported writing or changing for that Node, once you have read the file',
                'A file nobody reported is not `authored`',
                # 5. parallel sessions
                'Name your own draft, never delete or submit a draft you did not write, submit with `--wait 30`, '
                'and on `STORE_BUSY` run the command again (exit 75: nothing was applied',
                # 6. the gate
                'in the main checkout, after every delegated agent has finished and its work is merged',
                # 7. files that are not code
                'are not code for `coverage`, and `--file` refuses them',
                'register and bind it by hand: `create_artifact`, `basis: authored`, `forChangeSet`',
                'is registered and bound by naming it with a relation in `finish`: '
                '`--bind locales/en.json=implements:KEY` (or `follows:KEY`); without the relation it is refused',
                'Registering one `.yaml` or `.jsonl` makes every file of that extension under `managed.roots` '
                'count as code (a `.md` never counts)'):
            with self.subTest(rule=rule):
                self.assertIn(rule, text)

    def test_the_brief_the_common_rules_and_the_adapter_block_carry_the_rule(self):
        brief = flat((AGENTS / 'implementation.brief.md').read_text(encoding='utf-8'))
        for said in (# The every-turn load points at the section; the section holds the rule (below).
                     "Sub-agents' code, `.md` and hidden-folder files: section `delegation`",
                     # Asset files (locale dictionaries, .yaml/.jsonl data) are named in finish with a relation.
                     'an asset such as `locales/en.json` needs one written',
                     "run it in the main checkout after every delegated agent has finished and its work is merged; "
                     "a sub-agent's passing check is not it",
                     '`delegation` (sub-agents, worktrees, parallel sessions)'):
            with self.subTest(brief=said):
                self.assertIn(said, brief)
        delegation = section('implementation', 'delegation')
        for said in ('Give each sub-agent the Node key(s) and the ChangeSet ID its files are for',
                     'It reports back every path it wrote or changed',
                     'runs no Core write command: no `--suggest-out` draft, no `inspan change`',
                     'If the design change is not in this checkout, write code only and link it after the merge',
                     'A `.md` (doc) or hidden-folder file a Node specifies: register and bind it by hand'):
            with self.subTest(section=said):
                self.assertIn(said, delegation)
        block = flat((ROOT / 'adapters' / 'common.md').read_text(encoding='utf-8'))
        for said in ('the sub-agent writes code only: it runs no Core write command (no draft, no `inspan change`) '
                     'and reports the paths it wrote or changed with the Node key or ChangeSet they are for',
                     'The delegating agent links those files and runs the gate in the main checkout after every '
                     'sub-agent has finished and its work is merged',
                     'if the design change is not in this checkout (`inspan log`), write code only and link it after '
                     'the merge (`inspan agent show implementation --section delegation`)',
                     'not commands that launch agents or permission to delegate work (code the host does delegate: '
                     'the end of this block)'):
            with self.subTest(block=said):
                self.assertIn(said, block)
        basis = section('common', 'evidence-basis')
        self.assertIn('A file a sub-agent wrote counts as yours when it reported writing or changing that file for '
                      'that Node and you have read the file', basis)
        self.assertIn('Code the user wrote, a file nobody reported, and code you only read without such a report '
                      'stays `inferred`', basis)
        conflicts = section('common', 'conflicts')
        self.assertIn('never delete, replace or submit a file another session wrote, pass `--wait 30` to a command '
                      'that writes the store, and on `STORE_BUSY` run it again', conflicts)
        self.assertIn('or one a sub-agent reported writing for that Node and you have read, is `basis: authored`',
                      section('common', 'artifact-bindings'))
        self.assertIn('or that a sub-agent reported writing for that Node and you have read',
                      section('implementation', 'code-changes'))
        self.assertIn("a sub-agent's `complete` check does not stand in for it",
                      section('implementation', 'implementation-handoff'))

    def test_no_delegation_rule_tells_the_reader_to_commit(self):
        # The owner's rule is "no commit that was not asked for": the texts say what to do while the design change
        # is not in this checkout, never "commit it first".
        texts = {
            'section': section('implementation', 'delegation'),
            'brief': flat((AGENTS / 'implementation.brief.md').read_text(encoding='utf-8')).split(
                "Sub-agents' code", 1)[1].split(' 5. Then run real tests', 1)[0],
            'block': paragraph(ROOT / 'adapters' / 'common.md', 'When code is delegated to a sub-agent'),
        }
        for name, text in texts.items():
            with self.subTest(text=name):
                self.assertNotRegex(text, r'(?i)\bcommit')
        parallel = paragraph(AGENTS / 'common.md', 'When several sessions or sub-agents work')
        self.assertNotRegex(parallel, r'(?i)\bcommit')
        self.assertIn('a change applied in one checkout reaches another only through a Git merge', parallel)

    def test_the_documents_point_at_the_same_rules(self):
        linking = (ROOT / 'docs' / 'code-linking.md').read_text(encoding='utf-8')
        self.assertIn('\n#### 서브에이전트에 위임할 때\n', linking)
        self.assertIn('`inspan agent show implementation --section delegation`', linking)
        anchor = 'code-linking.md#서브에이전트에-위임할-때'
        for name in ('proposal-compiler.md', 'open-items.md', 'ai-adapters.md'):
            with self.subTest(doc=name):
                self.assertIn(anchor, (ROOT / 'docs' / name).read_text(encoding='utf-8'))
        # An installed block of a build without the rule is not replaced by `adapter upgrade` (its body differs).
        adapters = flat((ROOT / 'docs' / 'ai-adapters.md').read_text(encoding='utf-8'))
        self.assertIn('`adapter status`가 `conflict`다', adapters)
        self.assertIn('`inspan adapter install <이름>`을 다시 실행한다', adapters)
        self.assertIn('`@AGENTS.md`만 둔 Claude 블록은 `installed`로 남고, `AGENTS.md`의 블록을 다시 설치하면 새 규칙을 읽는다',
                      adapters)
        # The edit hook gives a sub-agent no exception: the document says how an assigned link step is told.
        self.assertIn('편집 hook 메모는 서브에이전트에게 늘 "명령을 실행하지 말라"고 하므로, 맡길 때 과제에 이 지시가 그 메모를 대신한다고 '
                      '적는다', flat(linking))


class DelegationFactTests(PresetJourney):
    """What the rules claim of Core, on a new managed application through the CLI."""

    def setUp(self):
        super().setUp()
        self.source.unlink()  # a new application: no code yet

    def feature(self, name):
        """One applied ChangeSet that creates an L6 Node: (ChangeSet ID, Node ID)."""
        path, request, ids = self.prepare(self.node(name, 'L6', 'feature_specification', f'Feature {name}'))
        self.assertFalse(request['approvalRequirement']['required'])
        return self.apply(path)['changeSetId'], ids['tmp:' + name]

    def write(self, **files):
        for path, data in files.items():
            target = self.directory / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

    def code(self, name):
        self.write(**{f'src/{name}.py': f'def {name}():\n    return 1\n'.encode(),
                      f'tests/test_{name}.py': f'def test_{name}():\n    assert True\n'.encode()})

    def check(self, change_set_id, code):
        report = json.loads(self.execute('implementation-check', change_set_id, code=code).stdout)
        errors = sorted((item['kind'], item.get('path') or item.get('key')) for item in report['items']
                        if item.get('ruleSeverity', item['severity']) == 'error')
        return report['status'], errors

    def link(self, change_set_id, name):
        """The orchestrator's step for the files one sub-agent reported: its own draft, `--file` per path, submit."""
        draft = f'design/bind-{name}-orchestrator.proposal.json'
        drafted = json.loads(self.execute('implementation-check', change_set_id, '--suggest-out', draft, '--file',
                                          f'src/{name}.py', '--file', f'tests/test_{name}.py', code=1).stdout)
        view = drafted['suggestedProposal']
        self.assertEqual((view['createArtifact'], view['bindings'], view['candidates'], 'warning' in view),
                         (2, 2, [], False))
        self.assertEqual(view['next'][0], shlex.join(['inspan', 'change', str(Path(draft)), '--observe', '--wait', '30']))
        self.execute('change', draft, '--observe', '--wait', '30')

    def gate(self, code):
        report = json.loads(self.execute('open-items', '--format', 'json', '--fail-on', MANAGED_GATE, code=code).stdout)
        return report['gate']['status'], report['categories']['coverage']['items']

    def test_a_sub_agent_cannot_reach_complete_while_a_sibling_owes_links_and_the_gate_passes_after_both(self):
        self.execute('init', '--preset', 'greenfield')
        (alpha, alpha_node), (beta, beta_node) = self.feature('alpha'), self.feature('beta')
        self.code('alpha')
        self.code('beta')  # two sub-agents wrote their files; nothing is linked yet
        sibling = [('unregistered_change', 'src/beta.py'), ('unregistered_change', 'tests/test_beta.py')]
        self.link(alpha, 'alpha')
        # alpha's own files are linked and observed, and its check still fails on the sibling's files.
        self.assertEqual(self.check(alpha, 1), ('incomplete', sibling))
        self.assertEqual(self.gate(1)[0], 'failed')
        self.link(beta, 'beta')
        self.assertEqual((self.check(alpha, 0), self.check(beta, 0)), (('complete', []), ('complete', [])))
        self.assertEqual(self.gate(0), ('passed', []))
        bound = {a['path']: [(b['nodeId'], b['relation'], b['status']) for b in a['bindings']]
                 for a in json.loads(self.execute('artifacts', '--details').stdout)}
        self.assertEqual(bound, {'src/alpha.py': [(alpha_node, 'implements', 'confirmed')],
                                 'tests/test_alpha.py': [(alpha_node, 'verifies', 'confirmed')],
                                 'src/beta.py': [(beta_node, 'implements', 'confirmed')],
                                 'tests/test_beta.py': [(beta_node, 'verifies', 'confirmed')]})

    def test_a_busy_store_applies_nothing_and_the_same_submit_command_runs_again(self):
        self.execute('init', '--preset', 'greenfield')
        alpha, _ = self.feature('alpha')
        self.code('alpha')
        draft = 'design/bind-alpha-orchestrator.proposal.json'
        self.execute('implementation-check', alpha, '--suggest-out', draft, '--file', 'src/alpha.py', '--file',
                     'tests/test_alpha.py', code=1)
        with project_lock(self.store):  # another session holds the store
            busy = self.execute('change', draft, '--observe', code=75)
        self.assertEqual(json.loads(busy.stderr)['error']['code'], 'STORE_BUSY')
        self.assertEqual(json.loads(self.execute('artifacts', '--details').stdout), [], 'nothing was applied')
        self.execute('change', draft, '--observe', '--wait', '30')
        self.assertEqual(self.gate(0), ('passed', []))

    def test_a_lite_check_is_complete_with_nothing_linked_and_the_gate_still_fails(self):
        self.execute('init', '--preset', 'lite')
        alpha, _ = self.feature('alpha')
        self.code('alpha')
        status, errors = self.check(alpha, 0)
        self.assertEqual((status, {kind for kind, _ in errors}),
                         ('complete', {'unregistered_change', 'node_without_code', 'spec_without_test_code'}),
                         'findings: warn reports every finding and still ends complete')
        status, items = self.gate(1)
        self.assertEqual((status, sorted({item['kind'] for item in items})),
                         ('failed', ['node_without_code', 'spec_without_test_code', 'unmanaged_file']))

    def test_prompt_and_eval_files_are_not_code_until_an_asset_of_their_extension_is_registered(self):
        self.execute('init', '--preset', 'greenfield')
        alpha, node = self.feature('alpha')
        self.code('alpha')
        self.write(**{'prompts/system.md': b'# system prompt\n', 'prompts/agent.yaml': b'name: reviewer\n',
                      'prompts/other.yaml': b'name: other\n', 'evals/cases.jsonl': b'{"case": 1}\n',
                      '.claude/agents/reviewer.md': b'# reviewer\n'})

        def files():
            return sorted(item['path'] for item in self.gate(1)[1] if item['kind'] == 'unmanaged_file')

        self.assertEqual(files(), ['src/alpha.py', 'tests/test_alpha.py'], 'docs, assets and hidden files are not code')
        for path, why in (('prompts/system.md', 'not a code file (role doc)'),
                          ('prompts/agent.yaml', 'not a code file (role asset)'),
                          ('.claude/agents/reviewer.md', 'the check leaves this file out')):
            with self.subTest(file=path):
                refused = self.execute('implementation-check', alpha, '--suggest-out', 'design/prompt.proposal.json',
                                       '--file', path, code=2)
                error = json.loads(refused.stderr)['error']
                self.assertEqual(error['code'], 'INVALID_INPUT')
                self.assertIn(f'--file {path}: {why}', error['message'])
        self.assertFalse((self.directory / 'design' / 'prompt.proposal.json').exists())
        # By hand: the same authored operation a draft writes, for the file the Node specifies.
        path, request, _ = self.prepare({
            'opId': 'op_prompt', 'action': 'create_artifact', 'tempId': 'tmp:prompt', 'basis': 'authored',
            'forChangeSet': alpha, 'reason': 'The agent definition written for the feature',
            'artifact': {'path': 'prompts/agent.yaml', 'bindings': [
                {'nodeId': node, 'relation': 'implements', 'status': 'confirmed',
                 'reason': 'The agent definition the Node specifies'}]}})
        self.assertFalse(request['approvalRequirement']['required'])
        self.apply(path)
        status, items = self.gate(1)
        self.assertNotIn((node, 'node_without_code'), {(item.get('nodeId'), item['kind']) for item in items},
                         'the bound prompt file is the code of its Node')
        # One registered .yaml: every .yaml asset under managed.roots now counts; .md and .jsonl still do not.
        self.assertEqual(files(), ['prompts/other.yaml', 'src/alpha.py', 'tests/test_alpha.py'])

    def test_a_block_without_the_rule_is_a_conflict_that_only_a_new_install_replaces(self):
        self.execute('init', '--preset', 'greenfield')
        agents, mine = self.directory / 'AGENTS.md', '# Team rules\nkeep\n\n'
        agents.write_text(mine, encoding='utf-8')
        self.execute('adapter', 'install', 'codex')
        self.execute('adapter', 'install', 'claude')  # `@AGENTS.md` alone: the rules are read from AGENTS.md
        installed = agents.read_text(encoding='utf-8')
        rule = '\n\nWhen code is delegated to a sub-agent' + installed.split(
            '\n\nWhen code is delegated to a sub-agent', 1)[1].split('\n<!-- inspan:codex:end -->', 1)[0]
        earlier = installed.replace(rule, '')  # the block of a build that did not state the rule
        agents.write_text(earlier, encoding='utf-8')

        def status(adapter, code):
            return json.loads(self.execute('adapter', 'status', adapter, code=code).stdout)['status']

        self.assertEqual((status('codex', 2), status('claude', 0)), ('conflict', 'installed'))
        refused = self.execute('adapter', 'upgrade', 'codex', code=2)
        self.assertEqual(json.loads(refused.stderr)['error']['code'], 'ADAPTER_BLOCK_MODIFIED')
        self.execute('adapter', 'install', 'codex', code=2)
        self.assertEqual(agents.read_text(encoding='utf-8'), earlier, 'neither command wrote the file')
        # What docs/ai-adapters.md says to do: delete the block with its marker lines, then install again.
        start = earlier.index('<!-- inspan:codex:start')
        agents.write_text(earlier[:start], encoding='utf-8')
        self.execute('adapter', 'install', 'codex')
        self.assertEqual((status('codex', 0), status('claude', 0)), ('installed', 'installed'))
        again = agents.read_text(encoding='utf-8')
        self.assertTrue(again.startswith(mine))
        self.assertEqual(again.count('When code is delegated to a sub-agent'), 1)


class SharedFileFactTests(PathMergeCase):
    """One file registered on two branches (two worktrees), then merged."""

    def test_the_check_the_gate_and_a_change_fail_and_reads_still_work(self):
        self.register_on('a', 'prop_file_alpha', [binding(self.base)], '2026-11-02T00:00:00Z')
        self.register_on('b', 'prop_file_beta', [binding(self.other, reason='Other')], '2026-11-03T00:00:00Z')
        self.merge('a', 'b')
        code, out, _ = self.store_cli('log')
        self.assertEqual(code, 0)
        change_set_id = json.loads(out)['items'][0]['changeSetId']
        for args in (('open-items', '--fail-on', MANAGED_GATE), ('implementation-check', change_set_id), ('drift',)):
            with self.subTest(fails=args[0]):
                code, _, err = self.store_cli(*args)
                error = json.loads(err)['error']
                self.assertEqual((code, error['code']), (2, 'INVALID_MODEL'))
                self.assertIn(ERROR, error['message'])
                self.assertIn('inspan repair --check prints the repair', error['message'])
        draft = self.app / 'design' / 'next.proposal.json'
        draft.parent.mkdir(exist_ok=True)
        draft.write_text(json.dumps(self.proposal('prop_rule_gamma', self.create_op('Rule C'))), encoding='utf-8')
        code, _, err = self.store_cli('change', draft)
        error = json.loads(err)['error']
        self.assertEqual((code, error['code']), (2, 'COMPILE_ERROR'))
        self.assertIn(ERROR, error['message'])
        for args in (('get', self.base), ('context', self.base), ('artifacts',), ('log',)):
            with self.subTest(reads=args[0]):
                self.assertEqual(self.store_cli(*args)[0], 0)
        code, out, _ = self.store_cli('repair', '--check')
        (command,) = json.loads(out)['commands']
        self.assertEqual(code, 1)
        self.assertIn('inspan repair --all --discard model/artifacts/', command)


if __name__ == '__main__':
    unittest.main()
