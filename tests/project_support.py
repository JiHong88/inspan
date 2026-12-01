"""Disposable copies of the bundled example models.

Tests never open, lock, or write the example directories inside the repository:
model_store.project_lock is exclusive and non-blocking, so two test runs (or an IDE
running `inspan validate`) sharing tests/fixtures/minimal would fail each other with
StoreBusyError. Each test gets its own copy under a TemporaryDirectory instead.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from pathlib import Path
import shutil
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MINIMAL = ROOT / 'tests/fixtures/minimal/.inspan'
MINIMAL_PROPOSALS = ROOT / 'tests/fixtures/minimal/proposals'


def example_copy(case, example=MINIMAL, prefix='inspan-example-'):
    """Copy one bundled `.inspan` into a fresh temporary directory owned by `case`."""
    temp = tempfile.TemporaryDirectory(prefix=prefix)
    case.addCleanup(temp.cleanup)
    project = Path(temp.name) / '.inspan'
    shutil.copytree(example, project)
    return project


def minimal_project(case):
    return example_copy(case, MINIMAL)


def without_content_bindings(store):
    """Drop `validation` from the config.json `inspan init` just wrote, before any Core write.

    `init` binds a content schema to every catalog type (L2/L6 types need acceptanceCriteria). A test whose
    subject is not those bindings, and whose fixture Nodes carry free-form content, starts instead from a config
    without `validation`: only the registry default (L1/domain_rule) applies, as in a project that never chose more.
    """
    import json
    from inspan.core.model_store import encode_json
    path = Path(store) / 'config.json'
    config = json.loads(path.read_text(encoding='utf-8'))
    config.pop('validation', None)
    path.write_bytes(encode_json(config))
    return store


TODOLIST = ROOT / 'tests/fixtures/todolist/.inspan'
BROKEN_NODE = 'n_0ca9313dfd3558288220d9d6e6ccf465'    # ARC-001 (L4); three Edges touch it
HEALTHY_NODE = 'n_1b37e9281997558eba7bd6c20ff49f0c'   # DOM-001 (L1)
FIXTURE_VIEW = 'v_broken_fixture'                     # sections: BROKEN_NODE, HEALTHY_NODE
MISSING_NODE = 'n_doesnotexist000'


def _rewrite(path, change):
    import json
    document = json.loads(path.read_text(encoding='utf-8'))
    change(document)
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')


def _break_node(field_change):
    return lambda store: _rewrite(store / f'model/nodes/{BROKEN_NODE}.json', field_change)


def _truncate(store):
    path = store / f'model/nodes/{BROKEN_NODE}.json'
    path.write_bytes(path.read_bytes().rstrip()[:-1])  # drop the closing brace


# One way of breaking records per name. An Edge or View pointing at the broken Node is part of
# every Node case (the copy's Edges and FIXTURE_VIEW reference it), so the two names below only
# make that case explicit.
BREAKS = {
    'invalid_json': _truncate,
    'missing_id': _break_node(lambda d: d.pop('id')),
    'missing_title': _break_node(lambda d: d.pop('title')),
    'wrong_types': _break_node(lambda d: d.update(layer=3, revision='x')),
    'duplicate_key': lambda store: _rewrite(store / 'model/nodes/n_2af297142c2a5d8ca69a771cbe7377bb.json',
                                            lambda d: d.update(key='DOM-001')),
    'edge_missing_node': lambda store: _rewrite(store / 'model/edges/e_1bbc69209adc5c9c94d181d803d1fb17.json',
                                                lambda d: d.update(to=MISSING_NODE)),
    'edge_broken_node': _break_node(lambda d: d.pop('title')),
    'view_broken_node': _break_node(lambda d: d.pop('title')),
    'broken_edge': lambda store: _rewrite(store / 'model/edges/e_092a1424d19353e4886c2db622d8a626.json',
                                          lambda d: d.pop('status')),
    'broken_view': lambda store: (store / 'model/views/v_broken_record.json').write_text(
        '{"schemaVersion": "0.0.1", "id": "v_broken_record", "title": "No sections", "revision": 1}', encoding='utf-8'),
    'broken_trash': lambda store: _write(store / 'trash/nodes/t_bad.json', '{'),
}


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def broken_project(case, *breaks):
    """A todolist copy with FIXTURE_VIEW added and each named break (BREAKS) applied."""
    import json
    store = example_copy(case, TODOLIST, prefix='inspan-broken-')
    (store / 'model/views').mkdir(exist_ok=True)
    view = {'schemaVersion': '0.0.1', 'id': FIXTURE_VIEW, 'title': 'Broken fixture', 'revision': 1,
            'sections': [{'title': 'Storage', 'nodeIds': [BROKEN_NODE]}, {'title': 'Domain', 'nodeIds': [HEALTHY_NODE]}]}
    (store / f'model/views/{FIXTURE_VIEW}.json').write_text(json.dumps(view), encoding='utf-8')
    for name in breaks:
        BREAKS[name](store)
    return store
