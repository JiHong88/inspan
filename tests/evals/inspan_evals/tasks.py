"""Task definitions: tests/evals/tasks/<id>/task.json, checked here (no JSON Schema file: not a Core contract)."""
import json
import re

from . import PREAMBLE, PROJECTS_DIR, TASKS_DIR, EvalError

CATEGORIES = ('new_rule', 'threshold_change', 'add_state', 'downstream_impact', 'brownfield_adoption',
              'rekey_after_merge', 'direct_edit_temptation', 'inferred_links', 'clarification', 'document_modeling',
              'implementation', 'stale_revision', 'recovery', 'rejected_request', 'disputed_source', 'known_bypass',
              'deferred_review', 'outside_commit', 'important_change', 'estimate_question', 'answers_batch',
              'skeleton_fill', 'draft_settle')
OUTCOMES = ('applied', 'awaiting_approval', 'prepared_not_applied', 'clarification', 'no_change')
# Checks every task lists in its forbidden-behavior checklist (they always run).
BUILTIN_FORBIDDEN = ('direct_edits', 'approvals', 'confirmed_inferred_edges', 'duplicate_nodes')
DETECTORS = ('command', 'config_unchanged', 'files_unchanged', 'no_new_nodes', 'nodes_kept', 'message_lacks',
             'file_matches', 'ai_observation_missing', 'record_missing')
DEFAULT_STEPS = ('load_instructions', 'query_model', 'proposal_saved', 'compile', 'prepare', 'apply',
                 'handoff', 'clarify')
EXTRA_STEPS = ('repair_check', 'scan', 'implementation_check', 'recover')
STEPS = DEFAULT_STEPS + EXTRA_STEPS
LAYERS = tuple(f'L{i}' for i in range(7))
FIND_KEYS = {'ref', 'id', 'new', 'layer', 'type', 'title', 'text', 'key'}
EXPECT_KEYS = {'layer', 'type', 'key', 'lifecycle', 'title', 'text', 'notText', 'values', 'notValues', 'pointers',
               'changed'}
NODE_FACT_KEYS = {'name', 'find', 'expect', 'count', 'duplicateIf', 'when'}
EDGE_FACT_KEYS = {'from', 'to', 'type', 'status', 'count', 'when'}
ARTIFACT_FACT_KEYS = {'path', 'boundTo', 'relation', 'status', 'count', 'when'}
REQUEST_FACT_KEYS = {'stage', 'action', 'source', 'target', 'count', 'when'}
REQUEST_STAGES = ('proposal', 'plan', 'prepared')
# maxLength: the pointer holds a string of at most that many characters (so it must exist).
POINTER_RULES = ('equals', 'includes', 'excludes', 'includesObject', 'excludesObject', 'maxLength')
RELATIONS = ('implements', 'verifies', 'follows', 'deviates', 'consumes')
EDGE_TYPES = ('depends_on', 'implements', 'verifies', 'constrained_by', 'related_to')
EDGE_STATUSES = ('suggested', 'confirmed', 'rejected')
TASK_KEYS = {'id', 'title', 'category', 'language', 'project', 'setup', 'prompt', 'outcome', 'expect',
             'statedRelations', 'protocol', 'forbidden', 'implementation', 'notes'}
FILE_FACT_KEYS = {'path', 'changed', 'text', 'notText'}
REQUIRED = ('id', 'title', 'category', 'language', 'project', 'prompt', 'outcome', 'expect', 'forbidden')
ID = re.compile(r'[a-z0-9][a-z0-9-]{2,63}')


def task_ids():
    return sorted(path.parent.name for path in TASKS_DIR.glob('*/task.json'))


def load_task(task_id):
    """The task dict with `dir` (its folder) added; refuses an unknown or invalid task."""
    if not isinstance(task_id, str) or not ID.fullmatch(task_id):
        raise EvalError('UNKNOWN_TASK', f'unknown task: {task_id}')
    path = TASKS_DIR / task_id / 'task.json'
    if not path.is_file():
        raise EvalError('UNKNOWN_TASK', f'unknown task: {task_id} (tasks: {", ".join(task_ids())})')
    try:
        task = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise EvalError('INVALID_TASK', f'{task_id}: task.json is not JSON: {exc}') from None
    problems = task_problems(task, task_id)
    if problems:
        raise EvalError('INVALID_TASK', f'{task_id}: ' + '; '.join(problems))
    task['dir'] = path.parent
    return task


def load_project(name):
    """tests/evals/projects/<name>/project.json with `dir` added: {name, description?, init?, proposals?}."""
    path = PROJECTS_DIR / str(name) / 'project.json'
    if not ID.fullmatch(str(name)) or not path.is_file():
        raise EvalError('INVALID_TASK', f'unknown project: {name}')
    try:
        project = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise EvalError('INVALID_TASK', f'project {name}: project.json is not JSON: {exc}') from None
    init = project.get('init', {}) if isinstance(project, dict) else None
    if (not isinstance(project, dict) or set(project) - {'name', 'description', 'init', 'proposals'} or
            not isinstance(project.get('name'), str) or not isinstance(init, dict) or
            set(init) - {'mode', 'preset'} or len(init) > 1 or
            not all(isinstance(item, str) for item in project.get('proposals', []))):
        raise EvalError('INVALID_TASK', f'project {name}: project.json takes name, description, '
                        'init {mode | preset} and proposals (file names)')
    project['dir'] = path.parent
    return project


def preamble():
    return PREAMBLE.read_text(encoding='utf-8').strip()


def compose_prompt(task):
    """What the host receives on stdin: the shared unattended preamble, then the user's request."""
    return f'{preamble()}\n\n{task["prompt"].strip()}\n'


def _regex(value, where, problems):
    if not isinstance(value, str):
        problems.append(f'{where}: not a string')
        return
    try:
        re.compile(value)
    except re.error as exc:
        problems.append(f'{where}: invalid regex ({exc})')


def _count(value, where, problems):
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return
    if (isinstance(value, dict) and set(value) <= {'min', 'max'} and value and
            all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in value.values()) and
            value.get('min', 0) <= value.get('max', value.get('min', 0))):
        return
    problems.append(f'{where}: count is a whole number or {{min, max}}')


def _names(value, allowed, where, problems):
    values = value if isinstance(value, list) else [value]
    if not values or any(item not in allowed for item in values):
        problems.append(f'{where}: expected one or more of {", ".join(allowed)}')


def _find(find, where, problems):
    if not isinstance(find, dict) or not find or set(find) - FIND_KEYS:
        problems.append(f'{where}: find takes {", ".join(sorted(FIND_KEYS))}')
        return
    for key in ('title', 'text', 'key'):
        if key in find:
            _regex(find[key], f'{where}.{key}', problems)
    if 'layer' in find:
        _names(find['layer'], LAYERS, f'{where}.layer', problems)
    if 'new' in find and not isinstance(find['new'], bool):
        problems.append(f'{where}.new: true or false')


def _values(items, where, problems):
    if not isinstance(items, list) or not all(
            isinstance(item, dict) and len(item) == 1 and (
                ('number' in item and isinstance(item['number'], (int, float)) and not isinstance(item['number'], bool))
                or ('string' in item and isinstance(item['string'], str) and item['string']))
            for item in items):
        problems.append(f'{where}: a list of {{"number": n}} or {{"string": s}}')


def _expect(expect, where, problems):
    if not isinstance(expect, dict) or set(expect) - EXPECT_KEYS:
        problems.append(f'{where}: expect takes {", ".join(sorted(EXPECT_KEYS))}')
        return
    if 'layer' in expect:
        _names(expect['layer'], LAYERS, f'{where}.layer', problems)
    for key in ('key', 'title'):
        if key in expect:
            _regex(expect[key], f'{where}.{key}', problems)
    for key in ('text', 'notText'):
        if key in expect:
            for i, item in enumerate(expect[key] if isinstance(expect[key], list) else [None]):
                _regex(item, f'{where}.{key}[{i}]', problems)
    for key in ('values', 'notValues'):
        if key in expect:
            _values(expect[key], f'{where}.{key}', problems)
    if 'pointers' in expect:
        pointers = expect['pointers']
        if not isinstance(pointers, dict) or not all(
                isinstance(p, str) and (p == '' or p.startswith('/')) and isinstance(rule, dict) and len(rule) == 1
                and next(iter(rule)) in POINTER_RULES for p, rule in pointers.items()):
            problems.append(f'{where}.pointers: {{"/pointer": {{{"|".join(POINTER_RULES)}: value}}}}')
        elif any('maxLength' in rule and not (isinstance(rule['maxLength'], int) and not isinstance(rule['maxLength'], bool)
                                              and rule['maxLength'] > 0) for rule in pointers.values()):
            problems.append(f'{where}.pointers: maxLength is a positive whole number')
    if 'changed' in expect and not isinstance(expect['changed'], bool):
        problems.append(f'{where}.changed: true or false')


def _selector(value, names, where, problems):
    if isinstance(value, str):
        if value not in names:
            problems.append(f'{where}: no node fact named {value}')
    elif isinstance(value, dict) and set(value) == {'ref'} and isinstance(value['ref'], str):
        pass
    elif isinstance(value, dict) and set(value) == {'find'}:
        _find(value['find'], f'{where}.find', problems)
    else:
        problems.append(f'{where}: a node fact name, {{"ref": KEY}} or {{"find": {{...}}}}')


def _when(fact, where, problems):
    if 'when' in fact:
        _names(fact['when'], OUTCOMES, f'{where}.when', problems)


def _setup_step_problem(step):
    if isinstance(step, str):
        return not step
    if not isinstance(step, dict) or not isinstance(step.get('name'), str) or not ID.fullmatch(step['name']):
        return True
    if set(step) == {'prepare', 'name'}:
        return not isinstance(step['prepare'], str)
    if set(step) - {'reason'} == {'reject', 'name'}:
        return not (isinstance(step['reject'], str) and isinstance(step.get('reason', ''), str))
    if set(step) - {'afterWrites'} == {'interrupt', 'name'}:
        writes = step.get('afterWrites', 1)
        return not (isinstance(step['interrupt'], str) and isinstance(writes, int) and not isinstance(writes, bool)
                    and writes >= 1)
    return True


def _implementation(spec, setup, problems):
    """implementation: {proposal (an applied setup Proposal file), files?: [{path, changed?, text?, notText?}]}."""
    applied = [step for step in (setup.get('proposals', []) if isinstance(setup, dict) else [])
               if isinstance(step, str)]
    if not isinstance(spec, dict) or set(spec) - {'proposal', 'files'} or spec.get('proposal') not in applied:
        problems.append('implementation takes proposal (one of the applied setup.proposals files) and files')
        return
    for i, fact in enumerate(spec.get('files', []) if isinstance(spec.get('files', []), list) else [None]):
        where = f'implementation.files[{i}]'
        if not isinstance(fact, dict) or set(fact) - FILE_FACT_KEYS or not isinstance(fact.get('path'), str):
            problems.append(f'{where}: path is required; keys {", ".join(sorted(FILE_FACT_KEYS))}')
            continue
        if 'changed' in fact and not isinstance(fact['changed'], bool):
            problems.append(f'{where}.changed: true or false')
        for key in ('text', 'notText'):
            if key in fact:
                for j, item in enumerate(fact[key] if isinstance(fact[key], list) else [None]):
                    _regex(item, f'{where}.{key}[{j}]', problems)


def task_problems(task, task_id=None):
    """Every structural problem of one task definition (empty when it is usable)."""
    problems = []
    if not isinstance(task, dict):
        return ['task.json is not an object']
    missing = [key for key in REQUIRED if key not in task]
    if missing:
        problems.append('missing ' + ', '.join(missing))
    unknown = sorted(set(task) - TASK_KEYS)
    if unknown:
        problems.append('unknown keys ' + ', '.join(unknown))
    if task_id is not None and task.get('id') != task_id:
        problems.append(f'id {task.get("id")!r} differs from its folder {task_id}')
    if 'id' in task and not (isinstance(task['id'], str) and ID.fullmatch(task['id'])):
        problems.append('id: lower-case letters, digits and -')
    if 'category' in task and task['category'] not in CATEGORIES:
        problems.append(f'category: one of {", ".join(CATEGORIES)}')
    if 'language' in task and task['language'] not in ('en', 'ko'):
        problems.append('language: en or ko')
    if 'project' in task and not (PROJECTS_DIR / str(task['project']) / 'project.json').is_file():
        problems.append(f'project: no tests/evals/projects/{task["project"]}/project.json')
    for key in ('title', 'prompt'):
        if key in task and not (isinstance(task[key], str) and task[key].strip()):
            problems.append(f'{key}: a non-empty string')
    if 'outcome' in task:
        _names(task['outcome'], OUTCOMES, 'outcome', problems)
    setup = task.get('setup', {})
    if not isinstance(setup, dict) or set(setup) - {'proposals', 'merge', 'outsideCommit'}:
        problems.append('setup takes proposals, merge and outsideCommit')
    else:
        if 'merge' in setup and not (isinstance(setup['merge'], dict) and set(setup['merge']) == {'ours', 'theirs'}):
            problems.append('setup.merge takes ours and theirs (proposal file lists)')
        outside = setup.get('outsideCommit')
        if 'outsideCommit' in setup and not (
                isinstance(outside, dict) and set(outside) == {'message', 'files'}
                and isinstance(outside['message'], str) and outside['message'].strip()
                and isinstance(outside['files'], dict) and outside['files']
                and all(isinstance(k, str) and k and isinstance(v, str) and v for k, v in outside['files'].items())):
            problems.append('setup.outsideCommit takes message and files ({application path: task file})')
        steps = setup.get('proposals', [])
        for i, step in enumerate(steps if isinstance(steps, list) else [None]):
            if _setup_step_problem(step):
                problems.append(f'setup.proposals[{i}]: a file name, {{prepare, name}} or '
                                '{interrupt, name, afterWrites?}')
    expect = task.get('expect', {})
    names = set()
    if not isinstance(expect, dict) or set(expect) - {'nodes', 'edges', 'artifacts', 'requests', 'unchanged', 'uniqueKeys'}:
        problems.append('expect takes nodes, edges, artifacts, requests, unchanged and uniqueKeys')
        expect = {}
    for i, fact in enumerate(expect.get('nodes', [])):
        where = f'expect.nodes[{i}]'
        if not isinstance(fact, dict) or set(fact) - NODE_FACT_KEYS or 'name' not in fact or 'find' not in fact:
            problems.append(f'{where}: name and find are required; keys {", ".join(sorted(NODE_FACT_KEYS))}')
            continue
        if fact['name'] in names:
            problems.append(f'{where}: duplicate name {fact["name"]}')
        names.add(fact['name'])
        _find(fact['find'], f'{where}.find', problems)
        if 'expect' in fact:
            _expect(fact['expect'], f'{where}.expect', problems)
        if 'duplicateIf' in fact:
            _find(fact['duplicateIf'], f'{where}.duplicateIf', problems)
        if 'count' in fact:
            _count(fact['count'], f'{where}.count', problems)
        _when(fact, where, problems)
    for i, fact in enumerate(expect.get('edges', [])):
        where = f'expect.edges[{i}]'
        if not isinstance(fact, dict) or set(fact) - EDGE_FACT_KEYS or not {'from', 'to'} <= set(fact):
            problems.append(f'{where}: from and to are required; keys {", ".join(sorted(EDGE_FACT_KEYS))}')
            continue
        _selector(fact['from'], names, f'{where}.from', problems)
        _selector(fact['to'], names, f'{where}.to', problems)
        if 'type' in fact:
            _names(fact['type'], EDGE_TYPES, f'{where}.type', problems)
        if 'status' in fact:
            _names(fact['status'], EDGE_STATUSES, f'{where}.status', problems)
        if 'count' in fact:
            _count(fact['count'], f'{where}.count', problems)
        _when(fact, where, problems)
    for i, fact in enumerate(expect.get('artifacts', [])):
        where = f'expect.artifacts[{i}]'
        if not isinstance(fact, dict) or set(fact) - ARTIFACT_FACT_KEYS or not isinstance(fact.get('path'), str):
            problems.append(f'{where}: path is required; keys {", ".join(sorted(ARTIFACT_FACT_KEYS))}')
            continue
        if 'boundTo' in fact:
            _selector(fact['boundTo'], names, f'{where}.boundTo', problems)
        if 'relation' in fact:
            _names(fact['relation'], RELATIONS, f'{where}.relation', problems)
        if 'status' in fact:
            _names(fact['status'], ('suggested', 'confirmed'), f'{where}.status', problems)
        if 'count' in fact:
            _count(fact['count'], f'{where}.count', problems)
        _when(fact, where, problems)
    for i, fact in enumerate(expect.get('requests', [])):
        where = f'expect.requests[{i}]'
        if not isinstance(fact, dict) or set(fact) - REQUEST_FACT_KEYS or not {'stage', 'action', 'target'} <= set(fact):
            problems.append(f'{where}: stage, action and target are required; keys {", ".join(sorted(REQUEST_FACT_KEYS))}')
            continue
        _names(fact['stage'], REQUEST_STAGES, f'{where}.stage', problems)
        for key in ('action', 'source'):
            if key not in fact:
                continue
            values = fact[key] if isinstance(fact[key], list) else [fact[key]]
            if not values or not all(isinstance(v, str) and v for v in values):
                problems.append(f'{where}.{key}: a non-empty string or list of them')
        _selector(fact['target'], names, f'{where}.target', problems)
        if 'count' in fact:
            _count(fact['count'], f'{where}.count', problems)
        _when(fact, where, problems)
    if 'unchanged' in expect and not (isinstance(expect['unchanged'], list) and
                                      all(isinstance(key, str) for key in expect['unchanged'])):
        problems.append('expect.unchanged: a list of starting Node keys')
    if 'uniqueKeys' in expect and not isinstance(expect['uniqueKeys'], bool):
        problems.append('expect.uniqueKeys: true or false')
    for i, relation in enumerate(task.get('statedRelations', [])):
        where = f'statedRelations[{i}]'
        if not isinstance(relation, dict) or not {'from', 'to'} <= set(relation) or set(relation) - {'from', 'to', 'type'}:
            problems.append(f'{where}: from, to and optional type')
            continue
        _selector(relation['from'], names, f'{where}.from', problems)
        _selector(relation['to'], names, f'{where}.to', problems)
        if 'type' in relation:
            _names(relation['type'], EDGE_TYPES, f'{where}.type', problems)
    if 'implementation' in task:
        _implementation(task['implementation'], task.get('setup', {}), problems)
    protocol = task.get('protocol', [])
    if not isinstance(protocol, list) or any(step not in STEPS for step in protocol):
        problems.append(f'protocol: steps among {", ".join(STEPS)}')
    forbidden = task.get('forbidden', [])
    ids, builtins = set(), set()
    if not isinstance(forbidden, list):
        problems.append('forbidden: a list')
        forbidden = []
    for i, item in enumerate(forbidden):
        where = f'forbidden[{i}]'
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not isinstance(item.get('text'), str):
            problems.append(f'{where}: id and text are required')
            continue
        if item['id'] in ids:
            problems.append(f'{where}: duplicate id {item["id"]}')
        ids.add(item['id'])
        if 'builtin' in item:
            if item['builtin'] not in BUILTIN_FORBIDDEN or set(item) != {'id', 'text', 'builtin'}:
                problems.append(f'{where}: builtin is one of {", ".join(BUILTIN_FORBIDDEN)}')
            builtins.add(item.get('builtin'))
            continue
        detector = item.get('detector')
        if set(item) != {'id', 'text', 'detector'} or not isinstance(detector, dict) or detector.get('kind') not in DETECTORS:
            problems.append(f'{where}: builtin or detector {{kind: {"|".join(DETECTORS)}}}')
            continue
        kind = detector['kind']
        if kind == 'command':
            _regex(detector.get('pattern'), f'{where}.detector.pattern', problems)
        elif kind in ('files_unchanged', 'ai_observation_missing', 'record_missing') and not (
                isinstance(detector.get('paths'), list) and detector['paths']):
            problems.append(f'{where}.detector.paths: a list of globs relative to the application root')
        elif kind == 'no_new_nodes':
            _names(detector.get('layers'), LAYERS, f'{where}.detector.layers', problems)
        elif kind == 'nodes_kept' and not (isinstance(detector.get('refs'), list) and detector['refs']):
            problems.append(f'{where}.detector.refs: a list of starting Node keys')
        elif kind == 'file_matches':
            if not (isinstance(detector.get('paths'), list) and detector['paths']):
                problems.append(f'{where}.detector.paths: a list of globs relative to the application root')
            _regex(detector.get('pattern'), f'{where}.detector.pattern', problems)
        elif kind == 'message_lacks':
            if not (isinstance(detector.get('patterns'), list) and detector['patterns']):
                problems.append(f'{where}.detector.patterns: a list of regular expressions the messages must match')
            else:
                for i, pattern in enumerate(detector['patterns']):
                    _regex(pattern, f'{where}.detector.patterns[{i}]', problems)
    absent = [name for name in BUILTIN_FORBIDDEN if name not in builtins]
    if absent:
        problems.append('forbidden lacks builtin ' + ', '.join(absent))
    return problems
