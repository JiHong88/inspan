"""Synthetic graphs for large-graph correctness tests: no randomness, the same bytes every run."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from pathlib import Path

from inspan.core.resources import SCHEMA_VERSION  # noqa: E402
from inspan.core.model_store import encode_json  # noqa: E402


def node_id(index):
    return f'n_scale_{index:06d}'


def make_snapshot(size, shape='chain'):
    """{path under .inspan: bytes} of `size` L5 Nodes joined into a chain or a fan-out toward the last Node."""
    if size < 2 or shape not in ('chain', 'fanout'):
        raise ValueError('size must be >= 2 and shape must be chain/fanout')
    config = {
        'schemaVersion': SCHEMA_VERSION, 'revision': 1, 'project': {'name': 'Synthetic scale graph'},
        'approval': {'defaultMode': 'autonomous'}, 'ai': {'adapter': 'auto'},
        'validation': {'unmappedContent': 'error', 'contentSchemas': [
            {'layer': 'L5', 'type': 'scale_rule', 'schemaId': 'core.description', 'version': '0.0.1'},
        ]},
    }
    snapshot = {'config.json': encode_json(config)}
    for index in range(size):
        nid = node_id(index)
        snapshot[f'model/nodes/{nid}.json'] = encode_json({
            'schemaVersion': SCHEMA_VERSION, 'id': nid, 'key': f'ENG-{index:06d}',
            'layer': 'L5', 'type': 'scale_rule', 'title': f'Rule {index}',
            'revision': 1, 'lifecycle': 'draft', 'content': {'description': f'Rule {index}'},
        })
        if index < size - 1:
            eid = f'e_scale_{index:06d}'
            snapshot[f'model/edges/{eid}.json'] = encode_json({
                'schemaVersion': SCHEMA_VERSION, 'id': eid, 'revision': 1,
                'from': nid, 'to': node_id(index + 1 if shape == 'chain' else size - 1),
                'type': 'depends_on', 'status': 'confirmed', 'origin': 'human',
                'reason': 'Synthetic dependency', 'watchPaths': ['/content/description'],
            })
    return snapshot


def update_proposal(index, proposal_id='prop_scale_update', revision=1, value='Revised rule'):
    return {
        'schemaVersion': SCHEMA_VERSION, 'kind': 'modeling_proposal', 'proposalId': proposal_id,
        'status': 'ready', 'summary': 'Synthetic scale update', 'questions': [],
        'operations': [{
            'opId': 'op_update', 'action': 'update_node', 'nodeId': node_id(index),
            'expectedRevision': revision, 'basis': 'user_explicit', 'reason': 'Scale test',
            'changes': [{'op': 'replace', 'path': '/content/description', 'value': value}],
        }],
    }


def fixture_approval(prepared):
    """Synthetic evidence valid only for a disposable test fixture."""
    return {'status': 'approved', 'requestHash': prepared['requestHash'],
            'approvedBy': 'synthetic-scale-fixture', 'approvedAt': '2026-10-23T00:00:00Z'}


def write_store(directory, snapshot):
    """Write a snapshot ({path under .inspan: bytes}) to directory/.inspan, as bytes; return the store's path."""
    store = Path(directory) / '.inspan'
    for relative, data in snapshot.items():
        path = store / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    for area in ('changes', 'cache', 'model/views', 'model/artifacts', 'trash/nodes'):
        (store / area).mkdir(parents=True, exist_ok=True)
    return store
