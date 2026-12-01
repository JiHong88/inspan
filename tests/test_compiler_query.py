"""Additional tests for read-only query and preflight compilation."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
from inspan.core.query import ModelQuery, NotFoundError
from inspan.core.proposal_compiler import compile_proposal, CompileError, json_patch, digest
from project_support import MINIMAL_PROPOSALS, minimal_project

EXAMPLE=MINIMAL_PROPOSALS/'case-hold.proposal.json'


def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))


def ready():
    data=read(EXAMPLE)
    data['status']='ready'
    data['questions']=[]
    for op in data['operations']:op.pop('blockedBy',None)
    return data


class CompilerTests(unittest.TestCase):
    def setUp(self): self.project=minimal_project(self)

    def test_blocked_proposal_must_not_compile(self):
        with self.assertRaisesRegex(CompileError,'blocking questions'):
            compile_proposal(read(EXAMPLE),self.project)

    def test_compile_does_not_mutate_project(self):
        paths=sorted(self.project.rglob('*.json'))
        before={str(p):p.read_bytes() for p in paths}
        cs,meta=compile_proposal(ready(),self.project,now=datetime(2026,10,20,tzinfo=timezone.utc))
        self.assertEqual(before,{str(p):p.read_bytes() for p in paths})
        self.assertEqual(len(cs['operations']),3)
        self.assertEqual(cs['status'],'awaiting_approval')
        self.assertEqual(cs['approval']['status'],'pending')
        self.assertEqual(cs['validation']['status'],'unverified')
        self.assertIn('n_dom_002',{x['targetId'] for x in cs['operations']})
        self.assertIn('n_ux_005',{i['nodeId'] for i in cs['impacts']})
        self.assertEqual(meta['safety'].split(':')[0],'UNAPPLIED')

    def test_repeated_compile_is_stable_except_timestamp(self):
        a,_=compile_proposal(ready(),self.project,now=datetime(2026,10,20,tzinfo=timezone.utc))
        b,_=compile_proposal(ready(),self.project,now=datetime(2026,10,20,tzinfo=timezone.utc))
        self.assertEqual(a,b)

    def test_temp_ids_resolve_to_created_node(self):
        cs,meta=compile_proposal(ready(),self.project)
        newnode=next(op for op in cs['operations'] if op['action']=='create' and op['entity']=='node')
        link=next(op for op in cs['operations'] if op['action']=='create' and op['entity']=='edge')
        self.assertEqual(link['data']['from'],newnode['targetId'])
        self.assertEqual(newnode['data']['key'],'PRD-004')
        self.assertEqual(newnode['data']['lifecycle'],'draft')
        self.assertEqual(link['data']['status'],'suggested')
        self.assertEqual(meta['temporaryIds']['tmp:notify_requirement'],newnode['targetId'])

    def test_before_hash_matches_original(self):
        cs,_=compile_proposal(ready(),self.project)
        update=next(op for op in cs['operations'] if op['action']=='update')
        self.assertEqual(update['beforeHash'],digest(read(self.project/'model/nodes/n_dom_002.json')))

    def test_stale_revision_rejected(self):
        p=ready()
        p['operations'][0]['expectedRevision']=1
        with self.assertRaisesRegex(CompileError,'[Rr]evision'):
            compile_proposal(p,self.project)

    def test_bad_patch_rejected(self):
        p=ready()
        p['operations'][0]['changes']=[{'op':'replace','path':'/content/absent','value':8}]
        with self.assertRaisesRegex(CompileError,'missing key'):
            compile_proposal(p,self.project)

    def test_invalid_typed_content_rejected(self):
        p=ready()
        p['operations'][0]['changes']=[{'op':'remove','path':'/content/states/1'}]
        with self.assertRaises(CompileError):
            compile_proposal(p,self.project)

    def test_new_confirmed_cycle_rejected(self):
        p=ready()
        p['operations']=[{'opId':'op_create_cycle','action':'link_nodes',
                          'reason':'cycle','basis':'user_explicit',
                          'from':'n_dom_002','to':'n_prd_003','type':'depends_on'}]
        with self.assertRaisesRegex(CompileError,'cycle'):
            compile_proposal(p,self.project)

    def test_edge_removal_marks_source_as_impact(self):
        p=ready()
        p['operations']=[{'opId':'op_remove_dep','action':'unlink_nodes',
                          'reason':'new product policy','basis':'user_explicit',
                          'edgeId':'e_001','expectedRevision':1}]
        cs,_=compile_proposal(p,self.project)
        self.assertIn('n_prd_003',{i['nodeId'] for i in cs['impacts']})
        self.assertEqual(cs['operations'][0]['entity'],'edge')
        self.assertEqual(cs['operations'][0]['action'],'delete')

    def test_link_existing_source_marks_impact(self):
        p=ready()
        p['operations']=[{'opId':'op_new_dep','action':'link_nodes',
                          'reason':'more design constraints','basis':'user_explicit',
                          'from':'n_arc_008','to':'n_ux_005','type':'constrained_by'}]
        cs,_=compile_proposal(p,self.project)
        self.assertIn('n_arc_008',{i['nodeId'] for i in cs['impacts']})

    def test_duplicate_existing_link_rejected(self):
        p=ready()
        p['operations']=[{'opId':'op_dup','action':'link_nodes',
                          'reason':'duplicate','basis':'user_explicit',
                          'from':'n_prd_003','to':'n_dom_002','type':'depends_on'}]
        with self.assertRaisesRegex(CompileError,'duplicate|redundant'):
            compile_proposal(p,self.project)

    def test_different_new_node_order_and_edge_temp_resolution(self):
        p=ready()
        p['operations']=list(reversed(p['operations']))
        cs,_=compile_proposal(p,self.project)
        self.assertEqual([x['action'] for x in cs['operations']],['create','update','create'])

    def test_patches_support_pointer_escaping(self):
        val={'content':{'a/b':{'~x':[1,2]}}}
        patched=json_patch(val,[{'op':'add','path':'/content/a~1b/~0x/-','value':3}])
        self.assertEqual(patched['content']['a/b']['~x'],[1,2,3])

    def test_patch_rejects_unsafe_or_malformed_pointer(self):
        with self.assertRaises(CompileError):
            json_patch({'content':{}},[{'op':'add','path':'/id','value':'x'}])
        with self.assertRaises(CompileError):
            json_patch({'content':{}},[{'op':'add','path':'/content/a~2b','value':1}])


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.project=minimal_project(self)
        self.q=ModelQuery(self.project)

    def test_get_and_list(self):
        n=self.q.get_node('n_dom_002')
        self.assertEqual(n['layer'],'L1')
        self.assertEqual([x['id'] for x in self.q.list_nodes(layer='L1')],['n_dom_002'])

    def test_search_and_missing_id(self):
        self.assertIn('n_dom_002',[n['id'] for n in self.q.search_nodes('사건 상태')])
        with self.assertRaises(KeyError):self.q.get_node('n_missing')
        # The dedicated subclass lets the GUI tell a missing ID from any other KeyError.
        for lookup,missing in ((self.q.get_node,'n_missing'),(self.q.get_view,'v_missing'),
                               (self.q.get_artifact,'a_missing'),(self.q.get_trash,'t_missing')):
            with self.assertRaises(NotFoundError) as caught:lookup(missing)
            self.assertEqual(str(caught.exception).split()[-1],missing)

    def test_edge_direction(self):
        incoming=self.q.get_edges('n_dom_002','incoming')
        self.assertEqual({e['id'] for e in incoming},{'e_001','e_002','e_003'})
        self.assertEqual(self.q.get_edges('n_dom_002','outgoing'),[])

    def test_impact_watchpaths_and_transitivity(self):
        impacts=self.q.impact('n_dom_002',['/content/states/1'])
        self.assertEqual({i['nodeId'] for i in impacts},
                         {'n_prd_003','n_ux_005','n_arc_008','n_feat_012'})
        self.assertEqual(self.q.impact('n_dom_002',['/title']),[])

    def test_context_budget_and_transparency(self):
        d=self.q.context('n_dom_002',1,max_chars=3000)
        self.assertEqual(d['root'],'n_dom_002')
        self.assertLessEqual(len(json.dumps(d,ensure_ascii=False)),3000)
        small=self.q.context('n_dom_002',1,max_chars=1150)
        self.assertGreater(len(small['omittedContentIds']),0)
        self.assertLessEqual(len(json.dumps(small,ensure_ascii=False)),1150)
        with self.assertRaises(ValueError):self.q.context('n_dom_002',1,max_chars=50)

    def test_query_does_not_write_files(self):
        old={str(p):p.read_bytes() for p in self.project.rglob('*.json')}
        self.q.context('n_dom_002')
        self.q.search_nodes('사건')
        self.q.impact('n_dom_002')
        self.assertEqual(old,{str(p):p.read_bytes() for p in self.project.rglob('*.json')})


if __name__=='__main__':unittest.main()
