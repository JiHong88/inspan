import _paths  # noqa: F401  (puts src/ first on sys.path)
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
from inspan.core.validate_proposal import check_proposal, validate_proposal
from inspan.core.apply_engine import prepare_apply
from inspan.core.query import ModelQuery
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.rollback import prepare_rollback
from project_support import MINIMAL, MINIMAL_PROPOSALS, minimal_project
from test_artifact_model import ArtifactCase, binding, create_op

PROJECT=MINIMAL
EXAMPLE=MINIMAL_PROPOSALS/'case-hold.proposal.json'
RESOLVED=MINIMAL_PROPOSALS/'case-hold-resolved.proposal.json'

def sample(): return json.loads(EXAMPLE.read_text(encoding='utf8'))

class ProposalTests(unittest.TestCase):
    def setUp(self): self.project=minimal_project(self)
    def test_example_valid(self):
        self.assertEqual(validate_proposal(sample(),self.project),[])
    def test_invalid_revision(self):
        obj=sample();obj['operations'][0]['expectedRevision']=999
        self.assertTrue(any('expectedRevision mismatch' in e for e in validate_proposal(obj,self.project)))
    def test_stale_revision_has_its_own_code(self):
        obj=sample();obj['operations'][0]['expectedRevision']=999
        op=obj['operations'][0]
        report=check_proposal(obj,self.project)
        self.assertEqual(report['staleRevisions'],[{'opId':op['opId'],'targetId':op['nodeId']}])
        with self.assertRaises(CompileError) as caught: compile_proposal(obj,self.project)
        self.assertEqual(caught.exception.code,'STALE_REVISION')
        self.assertEqual(caught.exception.as_dict()['staleRevisions'],report['staleRevisions'])
        obj['operations'][0]['changes'][0]['path']='/revision'
        with self.assertRaises(CompileError) as caught: compile_proposal(obj,self.project)
        self.assertEqual(caught.exception.code,'COMPILE_ERROR')  # more than a rebase is needed
    def test_immutable_patch_blocked(self):
        obj=sample();obj['operations'][0]['changes'][0]['path']='/revision'
        self.assertTrue(validate_proposal(obj,self.project))
    def test_unknown_node_detected(self):
        obj=sample();obj['operations'][0]['nodeId']='n_nonexistent'
        self.assertTrue(any('nonexistent node' in e for e in validate_proposal(obj,self.project)))
    def test_duplicate_relation_detected(self):
        obj=sample();obj['operations'][2]['from']='n_prd_003'
        self.assertTrue(any('duplicate link' in e for e in validate_proposal(obj,self.project)))
    def test_ready_cannot_have_blocking_question(self):
        obj=sample();obj['status']='ready'
        self.assertTrue(any('blocking questions' in e for e in validate_proposal(obj,self.project)))
    def test_blocked_by_unknown_question(self):
        obj=sample();obj['operations'][0]['blockedBy']=['q_madeup']
        self.assertTrue(any('blockedBy must reference' in e for e in validate_proposal(obj,self.project)))


def resolved(): return json.loads(RESOLVED.read_text(encoding='utf8'))


class ExternalRefsTests(unittest.TestCase):
    """externalRefs: tickets or links outside Inspan, copied onto the ChangeSet (inspan log --ref filters by them)."""
    def setUp(self): self.project=minimal_project(self)

    def test_external_refs_are_copied_to_the_changeset(self):
        obj=resolved(); obj['proposalId']='prop_JIRA-123-1'; obj['externalRefs']=['JIRA-123','gh:org/repo#12']
        changeset=compile_proposal(obj,self.project)[0]
        self.assertEqual(changeset['externalRefs'],['JIRA-123','gh:org/repo#12'])
        # prop_<ticket>-<n>: the ChangeSet ID is computable from the ticket and the attempt number
        self.assertEqual(changeset['id'],compile_proposal(copy.deepcopy(obj),self.project)[0]['id'])
        self.assertNotIn('externalRefs',compile_proposal(resolved(),self.project)[0])

    def test_invalid_or_too_many_refs_are_rejected(self):
        for label,refs in (('whitespace',['JIRA 123']),('empty string',['']),('empty list',[]),
                           ('too long',['x'*201]),('duplicate',['JIRA-1','JIRA-1']),
                           ('more than 20',[f'JIRA-{n}' for n in range(21)]),('not a string',[123])):
            with self.subTest(label):
                obj=resolved(); obj['externalRefs']=refs
                errors=validate_proposal(obj)
                self.assertTrue(any("['externalRefs'" in e for e in errors),errors)
                with self.assertRaises(CompileError): compile_proposal(obj,self.project)
        obj=resolved(); obj['externalRefs']=[f'JIRA-{n}' for n in range(20)]
        self.assertEqual(validate_proposal(obj),[])


class SchemaErrorDetailTests(unittest.TestCase):
    """A failing operation names its field; the oneOf summary is kept only when no action selects a branch."""
    def only_error(self, change):
        obj=resolved(); change(obj)
        errors=validate_proposal(obj)
        self.assertEqual(len(errors),1,errors)
        return errors[0]

    def test_field_errors_are_reported_against_the_operation_branch(self):
        cases=(
            ('opId too short', lambda o: o['operations'][1].__setitem__('opId','op_'),
             "['operations', 1, 'opId']: 'op_' does not match"),
            ('tempId too short', lambda o: o['operations'][1].__setitem__('tempId','tmp:a'),
             "['operations', 1, 'tempId']: 'tmp:a' does not match"),
            ('missing basis', lambda o: o['operations'][1].pop('basis'),
             "['operations', 1]: 'basis' is a required property"),
            ('unknown field', lambda o: o['operations'][1].__setitem__('notes','x'),
             "['operations', 1]: Additional properties are not allowed ('notes' was unexpected)"),
            ('basis typo', lambda o: o['operations'][1].__setitem__('basis','explicit'),
             "['operations', 1, 'basis']: 'explicit' is not one of"),
            ('layer out of range', lambda o: o['operations'][1]['node'].__setitem__('layer','L7'),
             "['operations', 1, 'node', 'layer']: 'L7' is not one of"),
            ('wrong patch field', lambda o: o['operations'][0]['changes'][0].pop('path'),
             "['operations', 0, 'changes', 0]: 'path' is a required property"),
        )
        for label, change, expected in cases:
            with self.subTest(label):
                error=self.only_error(change)
                self.assertIn(expected,error)
                self.assertNotIn('is not valid under any of the given schemas',error)

    def test_unknown_or_missing_action_lists_the_allowed_actions(self):
        error=self.only_error(lambda o: o['operations'][1].__setitem__('action','make_node'))
        self.assertIn("['operations', 1, 'action']: 'make_node' is not one of ['create_artifact', 'create_node'",error)
        error=self.only_error(lambda o: o['operations'][1].pop('action'))
        self.assertEqual(error,"schema ['operations', 1]: 'action' is a required property")

    def test_non_object_operation_keeps_the_generic_summary(self):
        error=self.only_error(lambda o: o['operations'].__setitem__(1,'op_notify'))
        self.assertEqual(error,"schema ['operations', 1]: 'op_notify' is not valid under any of the given schemas")

    def test_top_level_identifier_errors_stay_precise(self):
        error=self.only_error(lambda o: o.__setitem__('proposalId','prop_x1'))
        self.assertIn("schema ['proposalId']: 'prop_x1' does not match '^prop_[A-Za-z0-9_-]{3,64}",error)


class ContentPrecheckTests(unittest.TestCase):
    """With a project, the precheck runs the Compiler's content rules: a pass never fails compile on content."""
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project=Path(self.temp.name)/'.inspan'
        shutil.copytree(PROJECT,self.project)
        self.before={p.relative_to(self.project): p.read_bytes() for p in self.project.rglob('*') if p.is_file()}

    def tearDown(self):
        self.assertEqual({p.relative_to(self.project): p.read_bytes() for p in self.project.rglob('*') if p.is_file()},self.before)

    def compile_error(self, obj):
        with self.assertRaises(CompileError) as caught:
            compile_proposal(obj,self.project)
        return str(caught.exception)

    def test_passed_report_compiles_and_carries_the_same_unverified_warnings(self):
        report=check_proposal(resolved(),self.project)
        self.assertEqual(report['status'],'passed')
        self.assertEqual(report['scope'],'proposal')
        self.assertEqual(report['errors'],[])
        self.assertTrue(any(w.startswith('op_notify: tmp:notify_requirement: content schema unavailable') for w in report['warnings']))
        self.assertEqual(validate_proposal(resolved(),self.project),[])
        _,metadata=compile_proposal(resolved(),self.project)
        self.assertEqual(len(metadata['warnings']),len(report['warnings']))
        self.assertEqual(check_proposal(resolved())['warnings'],[])  # no project: no content policy

    def test_created_node_missing_a_required_content_field_fails_before_compile(self):
        obj=resolved()
        obj['operations'][1]['node']={'layer':'L1','type':'domain_rule','title':'Notification rule','content':{
            'description':'Notify the assignee','states':['open'],'transitions':[]}}
        report=check_proposal(obj,self.project)
        self.assertEqual(report['status'],'failed')
        self.assertEqual(report['errors'],["op_notify: tmp:notify_requirement:content:/content (core.state-machine@0.0.1, required): 'rules' is a required property"])
        self.assertEqual(self.compile_error(obj),'invalid proposal: '+report['errors'][0])

    def test_patched_node_is_checked_after_the_patch_with_the_state_reference_rule(self):
        obj=resolved()
        obj['operations'][0]['changes']=[{'op':'add','path':'/content/transitions/-','value':{'from':'in_progress','to':'on_hold','condition':'x'}}]
        errors=validate_proposal(obj,self.project)
        self.assertEqual(errors,['op_hold_state: n_dom_002:content:/content/transitions/2/to (core.state-machine@0.0.1): transition references undefined state'])
        self.assertIn(errors[0],self.compile_error(obj))
        obj['operations'][0]['changes']=[{'op':'remove','path':'/content/rules'}]
        errors=validate_proposal(obj,self.project)
        self.assertEqual(errors,["op_hold_state: n_dom_002:content:/content (core.state-machine@0.0.1, required): 'rules' is a required property"])
        self.assertIn(errors[0],self.compile_error(obj))

    def test_config_change_reports_untouched_nodes_against_the_final_policy(self):
        obj=resolved()
        obj['operations']=[{'opId':'op_policy','action':'update_config','basis':'user_explicit','reason':'Stricter L1 rule',
            'expectedRevision':1,'changes':[{'op':'add','path':'/validation','value':{'contentSchemas':[
                {'layer':'L1','type':'domain_rule','schemaId':'core.acceptance-criteria','version':'0.0.1'}]}}]}]
        errors=validate_proposal(obj,self.project)
        self.assertEqual(errors,["n_dom_002:content:/content (core.acceptance-criteria@0.0.1, required): 'acceptanceCriteria' is a required property"])
        self.assertIn(errors[0],self.compile_error(obj))
        obj['operations'][0]['changes'][0]['value']['contentSchemas'][0]['version']='9.9.9'
        self.assertEqual(len(validate_proposal(obj,self.project)),1)
        self.assertIn('9.9.9',validate_proposal(obj,self.project)[0])

    def test_corrupted_stored_node_is_reported_as_an_error_not_a_key_error(self):
        path=self.project/'model/nodes/n_dom_002.json'
        original=path.read_bytes()
        try:
            broken=json.loads(original.decode('utf8')); del broken['layer']
            path.write_text(json.dumps(broken,ensure_ascii=False),encoding='utf8')
            report=check_proposal(resolved(),self.project)
            self.assertEqual(report['status'],'failed')
            # The broken record itself, then each operation that names it.
            self.assertEqual(report['errors'],[
                "n_dom_002: Node document is invalid: 'layer' is a required property (model/nodes/n_dom_002.json);"
                " run inspan repair --check",
                'op_hold_state: node n_dom_002 is broken; run inspan repair --check',
                'op_dep: node n_dom_002 is broken; run inspan repair --check'])
            self.assertEqual(validate_proposal(resolved(),self.project),report['errors'])
            # Compile refuses the current model first, as every write does.
            message=self.compile_error(resolved())
            self.assertTrue(message.startswith('project model is invalid: 1 broken model record(s): model/nodes/n_dom_002.json'),message)
            self.assertIn('inspan validate',message)
        finally:
            path.write_bytes(original)
        # An untouched Node without content is reported the same way.
        other=self.project/'model/nodes/n_prd_003.json'
        original=other.read_bytes()
        try:
            broken=json.loads(original.decode('utf8')); del broken['content']
            other.write_text(json.dumps(broken,ensure_ascii=False),encoding='utf8')
            self.assertEqual(validate_proposal(resolved(),self.project),
                             ["n_prd_003: Node document is invalid: 'content' is a required property"
                              " (model/nodes/n_prd_003.json); run inspan repair --check"])
        finally:
            other.write_bytes(original)

    def test_unreadable_stored_records_are_reported_not_crashed_on(self):
        # A file that is not JSON, a Node without id and one without title: before, these raised
        # a bare decoder error, an internal KeyError, or passed while compile refused the model.
        cases=(('not JSON','model/nodes/n_prd_003.json',lambda raw: raw[:len(raw)//2],
                'n_prd_003: Node document is invalid: invalid JSON:'),
               ('no id','model/nodes/n_prd_003.json',lambda raw: self.without(raw,'id'),
                "n_prd_003: Node document is invalid: 'id' is a required property (model/nodes/n_prd_003.json)"),
               ('no title','model/nodes/n_prd_003.json',lambda raw: self.without(raw,'title'),
                "n_prd_003: Node document is invalid: 'title' is a required property (model/nodes/n_prd_003.json)"))
        for name,rel,breaker,head in cases:
            with self.subTest(name):
                path=self.project/rel
                original=path.read_bytes()
                try:
                    path.write_bytes(breaker(original))
                    report=check_proposal(resolved(),self.project)
                    self.assertEqual(report['status'],'failed')
                    self.assertTrue(report['errors'][0].startswith(head),report['errors'])
                    self.assertTrue(report['errors'][0].endswith('; run inspan repair --check'),report['errors'])
                    message=self.compile_error(resolved())
                    self.assertTrue(message.startswith(f'project model is invalid: 1 broken model record(s): {rel}'),message)
                finally:
                    path.write_bytes(original)

    @staticmethod
    def without(raw, field):
        data=json.loads(raw.decode('utf8')); del data[field]
        return json.dumps(data,ensure_ascii=False).encode('utf8')

    def test_legacy_script_entry_prints_plain_text_from_the_same_report(self):
        broken=resolved(); broken['operations'][1]['node'].update(layer='L1',type='domain_rule',content={'description':'Notify'})
        for name,obj,code,head in (('ok.json',resolved(),0,'PASS'),('broken.json',broken,1,'FAIL')):
            path=Path(self.temp.name)/name
            path.write_text(json.dumps(obj,ensure_ascii=False),encoding='utf8')
            result=subprocess.run([sys.executable,str(ROOT/'tests'/'run_module.py'),'inspan.core.validate_proposal',str(path),'--project',str(self.project)],
                                  capture_output=True,text=True,encoding='utf-8',timeout=60)
            with self.subTest(name):
                self.assertEqual(result.returncode,code,result.stdout+result.stderr)
                self.assertTrue(result.stdout.startswith(head),result.stdout)
        self.assertIn('unchanged Nodes have no content schema',result.stdout)  # untouched Nodes collapse into one line
        self.assertIn(' ! warning:',result.stdout)


class AuthoredBasisTests(ArtifactCase):
    """basis authored: the host AI wrote the file for a Node of this work. Compile checks the file and the scope of
    every confirmed binding, keeps each status as written and records `authoredFor` on the ChangeSet operation."""

    def setUp(self):
        super().setUp()
        self.edit, self.create, self.link = (copy.deepcopy(op) for op in self.proposal['operations'])
        self.app_file()

    def authored(self, *bindings, path='src/app.py', name='file', **fields):
        return {**create_op(path, list(bindings), name), 'basis': 'authored', **fields}

    def refused(self, operations, suffix='refused'):
        with self.assertRaises(CompileError) as caught:
            compile_proposal(self.plan(operations, suffix), self.project)
        return caught.exception.code, str(caught.exception)

    def artifact_op(self, operations, suffix='authored'):
        change, meta = compile_proposal(self.plan(operations, suffix), self.project)
        return next(op for op in change['operations'] if op['entity'] == 'artifact'), meta

    def committed(self):
        """The fixture Proposal applied: it edits n_dom_002, creates one Node and links that Node to n_dom_002."""
        change, meta = compile_proposal(self.proposal, self.project)
        self.apply(prepare_apply(self.project, change))
        return change['id'], meta['temporaryIds'][self.create['tempId']]

    def test_a_node_the_same_proposal_creates_or_changes_is_in_scope(self):
        temp = self.create['tempId']
        op, meta = self.artifact_op([self.authored(binding(temp), binding('n_dom_002', 'follows'),
                                                   binding('n_feat_012', status='suggested')), self.create, self.edit])
        self.assertEqual(op['authoredFor'], {'changeSetId': None})
        # Every status stays as written; a suggested binding needs no scope, as for any basis.
        self.assertEqual(op['data']['bindings'], [binding(meta['temporaryIds'][temp]), binding('n_dom_002', 'follows'),
                                                  binding('n_feat_012', status='suggested')])
        # Both ends of an Edge the Proposal creates are Nodes it changes, as `apply --observe` reads a ChangeSet.
        op, _ = self.artifact_op([self.authored(binding('n_dom_002')), self.create, self.link], 'edge_end')
        self.assertEqual(op['authoredFor'], {'changeSetId': None})
        self.assertEqual(self.refused([self.authored(binding('n_dom_002')), self.create])[0],
                         'AUTHORED_BINDING_OUT_OF_SCOPE')
        # Another basis records nothing and is not checked.
        op, _ = self.artifact_op([create_op(bindings=[binding('n_feat_012')])], 'explicit')
        self.assertNotIn('authoredFor', op)

    def test_for_change_set_brings_the_nodes_a_committed_change_set_changed(self):
        change_id, created = self.committed()
        op, _ = self.artifact_op([self.authored(binding('n_dom_002'), binding(created, 'verifies'),
                                                forChangeSet=change_id)])
        self.assertEqual(op['authoredFor'], {'changeSetId': change_id})
        self.assertEqual([item['status'] for item in op['data']['bindings']], ['confirmed', 'confirmed'])
        # Confirming a suggested binding of a registered file is the same check on an update_artifact.
        aid, _, _ = self.register([binding('n_dom_002', status='suggested'), binding('n_feat_012')], 'src/old.py')
        self.app_file('src/old.py')
        promote = {**self.update_op(aid, [{'op': 'replace', 'path': '/bindings/0/status', 'value': 'confirmed'}]),
                   'basis': 'authored', 'forChangeSet': change_id}
        op, _ = self.artifact_op([promote], 'promote')
        self.assertEqual(op['authoredFor'], {'changeSetId': change_id})
        # The confirmed binding the update leaves as it was is not this operation's: n_feat_012 needs no scope.
        outside = {**promote, 'changes': [{'op': 'add', 'path': '/bindings/-', 'value': binding('n_prd_003')}]}
        self.assertEqual(self.refused([outside])[0], 'AUTHORED_BINDING_OUT_OF_SCOPE')

    def test_a_confirmed_binding_outside_the_scope_does_not_compile(self):
        change_id, _ = self.committed()
        for fields, said in (({}, 'this Proposal creates or changes'), ({'forChangeSet': change_id}, change_id)):
            with self.subTest(fields=fields):
                code, message = self.refused([self.authored(binding('n_dom_002', 'follows', 'suggested'),
                                                            binding('n_feat_012'), **fields)])
                self.assertEqual(code, 'AUTHORED_BINDING_OUT_OF_SCOPE')
                self.assertIn('op_file: an authored confirmed binding names n_feat_012', message)
                self.assertIn(said, message)
        # The same binding as a suggestion compiles.
        op, _ = self.artifact_op([self.authored(binding('n_feat_012', status='suggested'))], 'suggested')
        self.assertEqual(op['data']['bindings'][0]['status'], 'suggested')

    def test_an_authored_registration_that_binds_nothing_compiles_with_a_warning(self):
        """A create_artifact with basis authored says the host wrote the file for a Node. With no binding it links
        the file to none (a binding draft submitted unreviewed): it compiles, with the compile warning
        `authored_without_binding`. A binding, or any other basis, has no such warning."""
        unbound = lambda meta: [line for line in meta['warnings'] if 'authored_without_binding' in line]
        op, meta = self.artifact_op([self.authored()], 'unbound')
        self.assertEqual((op['data']['bindings'], op['authoredFor']), ([], {'changeSetId': None}), 'not an error')
        self.assertEqual(unbound(meta), [
            'op_file: authored_without_binding: src/app.py is registered as a file written for a Node (basis authored) '
            'but binds none; no binding draft binds a registered file, so add the binding to the Node it was written '
            'for before submitting, or bind it later with an update_artifact Proposal'])
        _, meta = self.artifact_op([self.authored(binding(self.create['tempId'])), self.create], 'bound')
        self.assertEqual(unbound(meta), [])
        _, meta = self.artifact_op([self.authored(binding('n_feat_012', status='suggested'))], 'suggested')
        self.assertEqual(unbound(meta), [], 'a suggested binding is a binding')
        _, meta = self.artifact_op([create_op(bindings=[])], 'explicit')
        self.assertEqual(unbound(meta), [], 'another basis claims nothing about a Node')

    def test_the_authored_file_must_exist(self):
        code, message = self.refused([self.authored(binding(self.create['tempId']), path='src/missing.py'), self.create])
        self.assertEqual(code, 'AUTHORED_FILE_MISSING')
        self.assertIn('op_file', message)
        self.assertIn('src/missing.py', message)
        # A file-less registration stays possible with every other basis.
        compile_proposal(self.plan([create_op('src/missing.py', [binding(self.create['tempId'])]), self.create], 'plain'),
                         self.project)

    def test_a_reverted_or_unknown_change_set_gives_no_scope(self):
        change_id, _ = self.committed()
        self.apply(prepare_rollback(self.project, change_id, 'Undo the design change'))
        code, message = self.refused([self.authored(binding('n_dom_002'), forChangeSet=change_id)])
        self.assertEqual(code, 'AUTHORED_BINDING_OUT_OF_SCOPE')
        self.assertIn(f'{change_id} is reverted', message)
        code, message = self.refused([self.authored(binding('n_dom_002'), forChangeSet='chg_never_recorded')])
        self.assertEqual(code, 'UNKNOWN_CHANGESET')
        self.assertIn('forChangeSet names no recorded ChangeSet: chg_never_recorded (a design change applied in another '
                      'checkout or Git worktree is in this one only once it is committed there and merged here; `inspan '
                      'log` lists the ChangeSets of this one)', message)
        # A plan that was compiled but never applied is not recorded either.
        planned, _ = compile_proposal(self.plan([self.create], 'planned'), self.project)
        self.assertEqual(self.refused([self.authored(binding('n_dom_002'), forChangeSet=planned['id'])])[0],
                         'UNKNOWN_CHANGESET')

    def test_authored_is_a_basis_of_artifact_registration_only(self):
        self.assertEqual(validate_proposal(self.plan([self.authored(binding(self.create['tempId'])), self.create]),
                                           self.project), [])
        aid, _, _ = self.register()
        remove = {**self.delete_op(aid), 'basis': 'authored'}
        for label, op in (('create_node', {**self.create, 'basis': 'authored'}),
                          ('link_nodes', {**self.link, 'basis': 'authored'}),
                          ('update_node', {**self.edit, 'basis': 'authored'}), ('delete_artifact', remove)):
            with self.subTest(action=label):
                errors = validate_proposal(self.plan([op, self.create] if label == 'link_nodes' else [op]), self.project)
                self.assertTrue(any("'basis']: 'authored' is not one of" in error for error in errors), errors)
        # forChangeSet belongs to basis authored.
        errors = validate_proposal(self.plan([{**create_op(), 'forChangeSet': 'chg_any_change'}]), self.project)
        self.assertTrue(any("'basis']: 'authored' was expected" in error for error in errors), errors)

    def test_an_inferred_update_confirms_no_binding_and_says_so(self):
        aid, _, _ = self.register([binding('n_prd_003'), binding('n_feat_012', status='suggested')])
        changes = [{'op': 'add', 'path': '/bindings/-', 'value': binding('n_dom_002')},
                   {'op': 'replace', 'path': '/bindings/1/status', 'value': 'confirmed'},
                   {'op': 'replace', 'path': '/bindings/0/reason', 'value': 'Reworded'}]
        change, meta = compile_proposal(self.plan([{**self.update_op(aid, changes), 'basis': 'inferred'}], 'inferred'),
                                        self.project)
        [warning] = [line for line in meta['warnings'] if 'inferred_binding_downgraded' in line]
        self.assertTrue(warning.startswith('op_edit_artifact: inferred_binding_downgraded: 2 binding(s)'), warning)
        self.assertNotIn('authoredFor', change['operations'][0])
        self.apply(prepare_apply(self.project, change))
        # The binding that was already confirmed keeps its status; the two this update would confirm stay suggested.
        self.assertEqual([(item['nodeId'], item['status'], item['reason'])
                          for item in ModelQuery(self.project).get_artifact(aid)['bindings']],
                         [('n_prd_003', 'confirmed', 'Reworded'),
                          ('n_feat_012', 'suggested', 'Registered design responsibility'),
                          ('n_dom_002', 'suggested', 'Registered design responsibility')])
        # A basis that grounds the confirmation keeps it, without the warning.
        again = [{'op': 'replace', 'path': '/bindings/1/status', 'value': 'confirmed'}]
        change, meta = compile_proposal(self.plan([self.update_op(aid, again)], 'explicit'), self.project)
        self.assertFalse([line for line in meta['warnings'] if 'inferred_binding_downgraded' in line])
        self.assertEqual(change['operations'][0]['patch'], again)

    def test_an_inferred_create_and_an_update_left_with_no_change_say_that_nothing_was_confirmed(self):
        """An inferred create_artifact stores every binding as suggested, and says so as an update does when one was
        written as confirmed (a drift draft a reviewer filled in). An inferred update that only confirms suggested
        bindings changes nothing after the downgrade: it still compiles and applies (the revision moves), and the
        warning says that no binding was confirmed."""
        create = {**create_op('src/app.py', [binding('n_prd_003'), binding('n_feat_012', status='suggested')]),
                  'basis': 'inferred'}
        change, meta = compile_proposal(self.plan([create], 'inferred_create'), self.project)
        self.assertEqual([line for line in meta['warnings'] if 'inferred_binding_downgraded' in line], [
            'op_file: inferred_binding_downgraded: 1 binding(s) this inferred create_artifact would confirm stay '
            'suggested; confirm a binding with the basis that grounds it (user_explicit, source_explicit or authored)'])
        self.assertEqual([item['status'] for item in change['operations'][0]['data']['bindings']], ['suggested'] * 2)
        aid = meta['temporaryIds']['tmp:file']
        quiet = {**create_op('src/other.py', [binding('n_prd_003', status='suggested')], 'other'), 'basis': 'inferred'}
        _, meta = compile_proposal(self.plan([quiet, {**create_op('src/none.py', [], 'none'), 'basis': 'inferred'}],
                                             'inferred_suggested'), self.project)
        self.assertFalse([line for line in meta['warnings'] if 'inferred_binding_downgraded' in line],
                         'nothing was written as confirmed: nothing to say')
        self.apply(prepare_apply(self.project, change))
        promote = [{'op': 'replace', 'path': f'/bindings/{index}/status', 'value': 'confirmed'} for index in (0, 1)]
        change, meta = compile_proposal(self.plan([{**self.update_op(aid, promote), 'basis': 'inferred'}], 'promote'),
                                        self.project)
        self.assertEqual([line for line in meta['warnings'] if 'inferred_binding_downgraded' in line], [
            'op_edit_artifact: inferred_binding_downgraded: 2 binding(s) this inferred update_artifact would confirm '
            'stay suggested; the operation now changes nothing but the Artifact revision: no binding was confirmed; '
            'confirm a binding with the basis that grounds it (user_explicit, source_explicit or authored)'])
        self.apply(prepare_apply(self.project, change))
        artifact = ModelQuery(self.project).get_artifact(aid)
        self.assertEqual(([item['status'] for item in artifact['bindings']], artifact['revision']), (['suggested'] * 2, 2))

    def test_an_inferred_update_narrowing_a_confirmed_binding_keeps_it_confirmed(self):
        aid, _, _ = self.register([binding('n_prd_003'), binding('n_feat_012', 'verifies')])
        unit = {'tempId': 'tmp:export', 'kind': 'symbol', 'name': 'export'}
        # The drift draft's unit declaration, then "narrow a binding with unitId" and with nodePath.
        narrow = [{'op': 'add', 'path': '/units', 'value': [unit]},
                  {'op': 'add', 'path': '/bindings/0/unitId', 'value': 'tmp:export'},
                  {'op': 'add', 'path': '/bindings/1/nodePath', 'value': '/content/description'}]
        change, meta = compile_proposal(self.plan([{**self.update_op(aid, narrow), 'basis': 'inferred'}], 'narrow'),
                                        self.project)
        self.assertFalse([line for line in meta['warnings'] if 'inferred_binding_downgraded' in line])
        self.assertEqual(len(change['operations'][0]['patch']), len(narrow))
        self.apply(prepare_apply(self.project, change))
        artifact = ModelQuery(self.project).get_artifact(aid)
        [declared] = artifact['units']
        self.assertEqual([(item['nodeId'], item['status'], item.get('unitId'), item.get('nodePath'))
                          for item in artifact['bindings']],
                         [('n_prd_003', 'confirmed', declared['id'], None),
                          ('n_feat_012', 'confirmed', None, '/content/description')])
        # Same Node and relation: widening back to the file and a second part stay confirmed. A Node or relation
        # the file had not confirmed does not, and neither does confirming a suggested binding beside them.
        self.commit_ops([self.update_op(aid, [{'op': 'add', 'path': '/bindings/-', 'value':
                                               {**binding('n_prd_003', status='suggested'),
                                                'nodePath': '/content/description'}}])], 'unsure')
        changes = [{'op': 'remove', 'path': '/bindings/1/nodePath'},
                   {'op': 'add', 'path': '/bindings/-', 'value': binding('n_prd_003')},
                   {'op': 'replace', 'path': '/bindings/2/status', 'value': 'confirmed'},
                   {'op': 'add', 'path': '/bindings/-', 'value': binding('n_prd_003', 'verifies')},
                   {'op': 'add', 'path': '/bindings/-', 'value': binding('n_dom_002')}]
        change, meta = compile_proposal(self.plan([{**self.update_op(aid, changes), 'basis': 'inferred'}], 'widen'),
                                        self.project)
        [warning] = [line for line in meta['warnings'] if 'inferred_binding_downgraded' in line]
        self.assertTrue(warning.startswith('op_edit_artifact: inferred_binding_downgraded: 3 binding(s)'), warning)
        self.apply(prepare_apply(self.project, change))
        self.assertEqual([(item['nodeId'], item['relation'], item['status'], item.get('unitId'), item.get('nodePath'))
                          for item in ModelQuery(self.project).get_artifact(aid)['bindings']],
                         [('n_prd_003', 'implements', 'confirmed', declared['id'], None),
                          ('n_feat_012', 'verifies', 'confirmed', None, None),
                          ('n_prd_003', 'implements', 'suggested', None, '/content/description'),
                          ('n_prd_003', 'implements', 'confirmed', None, None),
                          ('n_prd_003', 'verifies', 'suggested', None, None),
                          ('n_dom_002', 'implements', 'suggested', None, None)])


if __name__=='__main__': unittest.main()
