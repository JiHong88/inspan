import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import sys
from pathlib import Path
import unittest
BASE=Path(__file__).resolve().parents[1]
from inspan.core.validate import validate_project
from inspan.core.impact import impact
from inspan.core.model_store import project_lock
from project_support import MINIMAL, minimal_project
EXAMPLE_LOCK_PRESENT_AT_IMPORT=(MINIMAL.parent/'.inspan.lock').exists()

class ContractTests(unittest.TestCase):
    def setUp(self): self.project=minimal_project(self)
    def test_minimal_sample_is_valid(self):
        errors,_=validate_project(self.project,quiet=True)
        self.assertEqual(errors,[])
    def test_reverse_dependency_reachability(self):
        result=impact(self.project,'n_dom_002',['/content/states/2'])
        self.assertEqual({x['nodeId'] for x in result}, {'n_prd_003','n_ux_005','n_arc_008','n_feat_012'})
    def test_unrelated_title_change_is_filtered(self):
        result=impact(self.project,'n_dom_002',['/title'])
        self.assertEqual(result,[])
    def test_dangling_edge_rejected(self):
        p=self.project/'model'/'edges'/'e_001.json'
        doc=json.loads(p.read_text());doc['to']='n_missing_123';p.write_text(json.dumps(doc))
        errors,_=validate_project(self.project,quiet=True)
        self.assertTrue(any('dangling edge' in x for x in errors))
    def test_example_is_copied_per_test_and_never_shares_a_store_lock(self):
        # Another test (or process) holding a different copy's lock must not break this one.
        self.assertFalse(self.project.is_relative_to(MINIMAL.parent))
        with project_lock(minimal_project(self)):
            errors,_=validate_project(self.project,quiet=True)
        self.assertEqual(errors,[])
        # A lock file left by an earlier CLI run is never deleted by design; the suite must not add one.
        self.assertEqual((MINIMAL.parent/'.inspan.lock').exists(),EXAMPLE_LOCK_PRESENT_AT_IMPORT)

if __name__=='__main__':unittest.main()
