"""AI decision mode (config approval.decider ai): who decides, and the feed that tells the person what the AI decided.

A person turns the mode on (`inspan config ai-decides on`, an update_config change approved at their terminal);
Core then lets an AI, under an `ai:<name>` actor (ACTOR), decide what the approval policy otherwise leaves to a person:
a decidable approval (approval.ai_decision), a deferred change review, an open conflict or ledger question settled in a
Proposal (`aiDecisions`), a strict-layer impact judgement, the acknowledgement of a file a commit made outside the
session changed or whose design changed under unchanged bytes (an observation's `designChange.aiDecision`). An AI-decided approval of a ChangeSet
that writes `content.x-notInCode` entries (the design holds without a name the code dropped: core/not_in_code) names
them (`designKept`: key, term, why). Every such decision is a stored record with its reason and evidence, and
`decision_feed` lists them all; the feed is derived from those records and stores nothing of its own.

`effective_decider` is the one reader of the setting: `ai` only while config.json says so and its bytes equal its
journal head, so a hand edit of config.json never turns the mode on. Turning it off restores the person's decisions;
what the AI decided stays in the feed.

A person acknowledges the feed up to a decision (`record_ack`, `decision-acks/<dack_id>.json`, append-only, outside the
snapshot every requestHash covers): that only shortens the open-items `decisions` category. Under the AI decider only an
acknowledgement typed at a terminal is taken. The feed is ordered by when Core committed or recorded each decision.
"""
from copy import deepcopy
from datetime import datetime
import re
import uuid

from .apply_engine import ApplyError, timestamp
from .model_store import (atomic_write, decode_json, encode_json, project_access, read_snapshot, safe_path, time_order,
                          transaction_index)
from .resources import SCHEMA_VERSION, bundled_validator, schema_messages
from .validate_proposal import is_placeholder

ACTOR = re.compile(r'^ai:[A-Za-z0-9._-]{1,64}(?![\s\S])')
DECIDERS = ('person', 'ai')
ACK_FOLDER = 'decision-acks'
ACK_VIA = ('interactive_tty', 'non_interactive')
KINDS = ('approval', 'conflict', 'question', 'ledger', 'change_review', 'impact_review', 'observation', 'registration',
         'erasure', 'audit')
HUMAN_ONLY = ('important_change', 'config_change', 'repair', 'erasure', 'restructuring_proposal',
              'skeleton_change', 'audit', 'decisions_ack', 'owner_human_release', 'ledger_excluded', 'last_verifies')
REASON_CHARS = 1000
EVIDENCE_MOST = 20
# Placeholders of the override commands (filled by the person).
WHY = '<why>'
ROLLBACK_OUT = '<rollback.prepared.json>'


def human_only_refusal(what, detail):
    return ApplyError('AI_NOT_DECIDABLE', f'{what} stays the person\'s under every decider: {detail}')


def is_actor(name):
    """Whether `name` is an AI actor name (`ai:<name>`)."""
    return isinstance(name, str) and bool(ACTOR.match(name))


def configured_decider(config):
    """approval.decider as config.json holds it (`person` when absent)."""
    approval = (config or {}).get('approval') or {}
    return 'ai' if approval.get('decider') == 'ai' else 'person'


def effective_decider(root, snapshot=None):
    """`ai` when config approval.decider is ai and config.json equals its last journaled write (model_repair state
    `journaled`: a change Core applied set it); `person` otherwise, a hand-edited or unrecorded config.json included.
    Caller holds the gate on `root` (read or write)."""
    from .model_repair import CONFIG_PATH, journal_writes, journaled_file  # late: model_repair reads validate
    snapshot = snapshot if snapshot is not None else read_snapshot(root)
    raw = snapshot.get(CONFIG_PATH)
    try:
        config = decode_json(raw)
    except (TypeError, ValueError):
        return 'person'
    if configured_decider(config) != 'ai':
        return 'person'
    writes, _ = journal_writes(transaction_index(root, write=False))
    # No journaled write (init's config.json, one written by hand) or bytes that differ from it: the person decides.
    return 'ai' if journaled_file(raw, writes.get(CONFIG_PATH)) else 'person'


def project_decider(project):
    """effective_decider under the read gate."""
    with project_access(project, mode='read') as root:
        return effective_decider(root)


def effective_ai_scope(root, snapshot=None):
    """The delegated scope of the current journaled config; untrusted or inactive settings never grant all."""
    snapshot = snapshot if snapshot is not None else read_snapshot(root)
    if effective_decider(root, snapshot) != 'ai':
        return 'standard'
    config = decode_json(snapshot['config.json'])
    return 'all' if config['approval'].get('aiScope', 'standard') == 'all' else 'standard'


def project_ai_scope(project):
    """Read the effective delegated scope while holding the project read gate."""
    with project_access(project, mode='read') as root:
        return effective_ai_scope(root)


def evidence_items(pairs):
    """[{reference, description}] of CLI pairs (or of such entries), checked: 1..20 non-blank entries."""
    pairs = [(pair['reference'], pair['description']) if isinstance(pair, dict) else pair for pair in pairs or ()]
    items = [{'reference': str(reference).strip(), 'description': str(description).strip()}
             for reference, description in pairs]
    if not 1 <= len(items) <= EVIDENCE_MOST or any(not item['reference'] or not item['description'] for item in items):
        raise ValueError(f'an AI decision needs 1..{EVIDENCE_MOST} --evidence REFERENCE DESCRIPTION pairs')
    for item in items:
        for value in item.values():
            refuse_placeholder(value, '--evidence')
    return items


def refuse_placeholder(value, what):
    """ValueError when `value` is a printed placeholder left unfilled: the decision would record the placeholder as
    what the AI checked."""
    if is_placeholder(value):
        raise ValueError(f'{what} is the printed placeholder {value.strip()!r}: write what you checked and what it '
                         'showed in its place')


def decision_text(value, what, most=REASON_CHARS):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'an AI decision needs {what}')
    value = value.strip()
    refuse_placeholder(value, what)
    if len(value) > most:
        raise ValueError(f'{what} is at most {most} characters')
    return value


BARE_NAME = re.compile(r'^[A-Za-z0-9._-]{1,64}(?![\s\S])')


def normalize_actor(name, flag='--ai'):
    """The `ai:<name>` actor of an AI flag: `name` itself when it is one (ACTOR), `ai:` + `name` for a bare name
    (letters, digits, . _ -; at most 64), else ValueError naming the form. A person's flag (`--by`, `decisions ack
    --by`) never goes through it: there an ai: name stays refused."""
    if is_actor(name):
        return name
    if isinstance(name, str) and BARE_NAME.match(name):
        return 'ai:' + name
    raise ValueError(f'{flag} takes an AI name: ai:<name> or a bare <name> (letters, digits, . _ -; at most 64), '
                     f'e.g. {flag} ai:claude; not {name!r}')


def check_actor(name, flag='--ai'):
    """normalize_actor (the CLI's AI flags: approve --ai, change --ai-decide, change-review accept --ai)."""
    return normalize_actor(name, flag)


def review_actor(kind, name, decider):
    """(kind, name) of an impact review's actor. Under the AI decider (`decider` ai) an agent's name, or any name
    beginning with ai:, is normalized to `ai:<name>` (normalize_actor; ValueError naming `--actor ai:<name>`), so the
    decision feed lists the review; an ai: name without a kind is an agent's. Under the person decider only the
    missing kind of an ai: name is filled."""
    ai_name = isinstance(name, str) and name.strip().lower().startswith('ai:')
    if kind is None and ai_name:
        kind = 'agent'
    if decider == 'ai' and (kind == 'agent' or ai_name):
        name = normalize_actor(name.strip() if isinstance(name, str) else name, '--actor')
    return kind, name


# --- the feed ---------------------------------------------------------------------------------------------------

def rollback_argv(change_id):
    """The person's override of an applied change: its rollback, with placeholders for the reason and the file."""
    return ['inspan', 'rollback', change_id, '--reason', WHY, '--out', ROLLBACK_OUT]


def _review_argv(change_id, node_id):
    return ['inspan', 'impact-review', 'record', '--change-set', change_id, '--node', node_id,
            '--disposition', '<disposition>', '--reason', WHY, '--actor', '<your name>', '--actor-kind', 'human',
            '--evidence', '<what you checked>', '<what it showed>']


def _entry(decision_id, kind, decided_by, decided_at, decision, reason, evidence, subject, state, override):
    return {'decisionId': decision_id, 'kind': kind, 'decidedBy': decided_by, 'decidedAt': decided_at,
            'decision': decision, 'reason': reason, 'evidence': deepcopy(evidence or []),
            'subject': {key: value for key, value in subject.items() if value is not None},
            'state': state, 'overrideArgv': override}


def _conflict_state(query, item):
    """standing while the conflict entry still carries this decision, else superseded (reopened, changed or gone)."""
    node = query.nodes.get(item.get('nodeId'))
    content = (node or {}).get('content') or {}
    entries = content.get('x-conflicts') if isinstance(content.get('x-conflicts'), list) else []
    found = next((entry for entry in entries if isinstance(entry, dict) and entry.get('id') == item.get('conflictId')),
                 None)
    resolution = (found or {}).get('resolution') or {}
    return 'standing' if (found or {}).get('status') == 'resolved' and resolution.get('decidedBy') == item['decidedBy'] \
        else 'superseded'


def _inferred_state(query, item):
    from .inferred_record import read_inferred
    return 'standing' if any(row['state'] == 'resolved' and row.get('id') == item.get('questionId')
                            and row['resolution'].get('decidedBy') == item['decidedBy']
                            for row in read_inferred(query.nodes.get(item.get('nodeId')))) else 'superseded'


def _committed_requirement(history, change_id):
    """The approvalRequirement of a ChangeSet's committed request ({} when its journal cannot be read)."""
    from .history import HistoryError  # late: history imports apply_engine like this module
    try:
        request = history.committed_request(change_id) or {}
    except (HistoryError, ApplyError, ValueError):
        return {}  # an unreadable journal is reported by history and recovery, not here
    return request.get('approvalRequirement') or {}


def _unattended_under_ai(requirement, approval):
    """Whether a ChangeSet was approved without a terminal (approvedVia non_interactive) while Core counted the AI
    decider: its committed request carries approvalRequirement.aiDecision. An AI can run such an approval under a
    person's name, so the feed lists it too."""
    return approval.get('approvedVia') == 'non_interactive' and (
        requirement.get('aiDecision') is not None or requirement.get('decider') == 'ai')


def kept_entries(record, sides=None):
    """[(Node ID, term, why, now)] of the content.x-notInCode entries a ChangeSet adds; now is an optional
    replacement identifier. With `sides` ({Node ID: (before,
    after)} of the Nodes its committed journal wrote, history.node_sides): the entries each Node has after it and did
    not have before, however the patch wrote them. Without: a created Node's, and the values its update patches set at
    /content/x-notInCode or below it."""
    from .not_in_code import FIELD
    found = []
    if sides is not None:
        def entries(node):
            value = ((node or {}).get('content') or {}).get(FIELD)
            return [(e['term'], e['why'], e.get('now')) for e in value if isinstance(e, dict) and isinstance(e.get('term'), str)
                    and isinstance(e.get('why'), str)] if isinstance(value, list) else []
        for node_id in sorted(sides):
            before, after = sides[node_id]
            held = set(entries(before))
            found += [(node_id, term, why, now) for term, why, now in entries(after) if (term, why, now) not in held]
        return found

    def take(node_id, value):
        for entry in value if isinstance(value, list) else [value]:
            if isinstance(entry, dict) and isinstance(entry.get('term'), str) and isinstance(entry.get('why'), str):
                found.append((node_id, entry['term'], entry['why'], entry.get('now')))
    for operation in record.get('operations') or ():
        if operation.get('entity') != 'node':
            continue
        content = (operation.get('data') or {}).get('content')
        if operation.get('action') == 'create' and isinstance(content, dict) and FIELD in content:
            take(operation['targetId'], content[FIELD])
        for patch in operation.get('patch') or ():
            path = patch.get('path') or ''
            if patch.get('op') in ('add', 'replace') and (path == f'/content/{FIELD}'
                                                          or path.startswith(f'/content/{FIELD}/')):
                take(operation['targetId'], patch.get('value'))
    return found


def _node_sides(history, change_id, record):
    """{Node ID: (before, after)} of the Nodes a committed ChangeSet wrote (history.node_sides), or None when its
    journal cannot be read."""
    from .history import HistoryError  # late: history imports apply_engine like this module
    node_ids = {op.get('targetId') for op in record.get('operations') or () if op.get('entity') == 'node'}
    try:
        return history.node_sides(change_id, node_ids) if node_ids else {}
    except (HistoryError, ApplyError, ValueError):
        return None


def registration_counts(record):
    counts = {}
    for op in record.get('operations') or ():
        if op.get('entity') == 'trash':
            continue
        basis = op.get('basis')
        if basis is None and op.get('entity') == 'edge' and op.get('action') == 'create':
            basis = {'ai': 'inferred', 'human': 'user_explicit', 'import': 'source_explicit'}.get(
                (op.get('data') or {}).get('origin'))
        row = counts.setdefault(op['entity'] + '.' + op['action'], {})
        basis = basis or 'unstated'
        row[basis] = row.get(basis, 0) + 1
    return {key: dict(sorted(row.items())) for key, row in sorted(counts.items())}


def registration_line(counts):
    return '; '.join(f'{kind} {sum(row.values())} (' + ', '.join(f'{basis} {n}' for basis, n in row.items()) + ')'
                     for kind, row in counts.items())


def _change_entries(root, history, query, committed, reverted):
    from .change_review import is_deferred, review_records
    items = []
    for entry in committed:
        change_id, record = entry['changeSetId'], entry['record']
        state = 'reverted' if change_id in reverted else 'standing'
        # Placed where Core committed it (the journal's microsecond createdAt), never by a time a client stamped.
        committed_at = entry.get('committedAt') or record.get('appliedAt')
        approval = record.get('approval') or {}
        via = approval.get('approvedVia')
        if approval.get('status') in ('not_required', 'deferred') and approval.get('decider') == 'ai':
            item = _entry(f'{change_id}#registration', 'registration', None, committed_at, 'applied',
                          record['trigger'].get('reason'), [], {'changeSetId': change_id}, state,
                          rollback_argv(change_id))
            item['counts'] = registration_counts(record)
            item['line'] = registration_line(item['counts'])
            items.append(item)
        requirement = _committed_requirement(history, change_id) if via in ('ai_decision', 'non_interactive') else {}
        if via == 'ai_decision' or _unattended_under_ai(requirement, approval):
            item = _entry(f'{change_id}#approval', 'approval', approval.get('approvedBy'), committed_at, 'approved',
                          approval.get('reason'), approval.get('evidence'), {'changeSetId': change_id}, state,
                          rollback_argv(change_id))
            item.update(approvedVia=approval['approvedVia'], approvedAt=approval.get('approvedAt'))
            if approval.get('scope') == 'all':
                item['scope'] = 'all'
            kept = kept_entries(record, _node_sides(history, change_id, record))
            if kept:  # the design holds without names the code dropped: what the AI approved, term by term
                item['designKept'] = [{'nodeId': node_id, 'key': (query.nodes.get(node_id) or {}).get('key'),
                                       'term': term, 'why': why, **({'now': now} if now else {})}
                                      for node_id, term, why, now in kept]
            if requirement.get('importantChanges'):
                # An approval of a change of a value marked important: flagged for the person, with each value
                # before and after and the words it was marked with.
                item.update(important=True, importantChanges=deepcopy(requirement['importantChanges']))
            items.append(item)
        for index, item in enumerate(record.get('aiDecisions') or ()):
            subject = {'changeSetId': change_id, 'nodeId': item.get('nodeId'), 'conflictId': item.get('conflictId'),
                       'questionId': item.get('questionId'), 'batchId': item.get('batchId'),
                       'interviewId': item.get('interviewId'), 'ledgerRevision': item.get('ledgerRevision')}
            found = state
            if found == 'standing' and item['kind'] == 'conflict':
                found = _conflict_state(query, item)
            elif found == 'standing' and item['kind'] == 'question' and item.get('nodeId'):
                found = _inferred_state(query, item)
            items.append(_entry(f'{change_id}#d{index}', item['kind'], item['decidedBy'], committed_at,
                                item['decision'], item['reason'], item['evidence'], subject, found,
                                rollback_argv(change_id)))
        if is_deferred(record):
            for review in review_records(root, change_id):
                if review.get('reviewedVia') != 'ai_decision':
                    continue
                items.append(_entry(review['id'], 'change_review', review['reviewedBy'], review['reviewedAt'],
                                    'accepted', review.get('reason'), review.get('evidence'),
                                    {'changeSetId': change_id}, state, rollback_argv(change_id)))
    return items


def _review_entries(root, query, outside_reviews=None):
    """Impact reviews an AI recorded where a person judges under the person decider: an agent's review of a Node in a
    layer that is strict now, and any review under an ai: name. A review recorded under another name is listed too.
    `outside_reviews` (under the AI decider: the reviews an observation cites to acknowledge a commit made outside the
    session) are listed whatever actor they name, with that observation's `outsideCommits`."""
    from .approval import RANK
    from .impact_review import review_chain
    folder = safe_path(root, 'reviews')
    if not folder.is_dir():
        return []
    policy = query.config['approval']

    def strict(node_id):
        node = query.nodes.get(node_id)
        if node is None:
            return False
        mode = policy.get('layerModes', {}).get(node['layer'], policy['defaultMode'])
        return RANK[mode] == RANK['strict']

    items = []
    for chain in sorted(path for path in folder.glob('chg_*/n_*') if path.is_dir()):
        change_id, node_id = chain.parent.name, chain.name
        records = review_chain(root, change_id, node_id)
        for index, record in enumerate(records):
            assessment = record['request']['assessment']
            actor = assessment['actor']
            outside = (outside_reviews or {}).get(record['id'])
            if not (str(actor.get('name', '')).startswith('ai:') or (actor.get('kind') == 'agent' and strict(node_id))
                    or outside):
                continue
            items.append(_entry(record['id'], 'impact_review', actor.get('name'), record['recordedAt'],
                                assessment['disposition'], assessment.get('reason'), assessment.get('evidence'),
                                {'changeSetId': change_id, 'nodeId': node_id, 'impactReviewId': record['id'],
                                 'outsideCommits': sorted(outside) if outside else None},
                                'standing' if index == len(records) - 1 else 'superseded',
                                _review_argv(change_id, node_id)))
    return items


def _important_node_ids(query, artifact):
    """The IDs of the Nodes the file is bound to that hold an x-important entry (a value marked important), sorted,
    or None."""
    from .artifact_model import referenced_nodes
    from .important import important_entries
    found = sorted(node_id for node_id in referenced_nodes(artifact) if important_entries(query.nodes.get(node_id)))
    return found or None


def _observation_entries(root, query):
    """(entries, outside reviews). Entries: observations an AI acknowledged (designChange.aiDecision), `standing`
    while the record is its file's latest, `superseded` once a newer one exists; one that acknowledged a commit made
    outside the session names the bound Nodes that hold a value marked important (`importantNodeIds`). Outside
    reviews: {impact review ID: outsideCommits} of the observations a review acknowledged an outside commit with. A
    history that cannot be read is left out here: drift and open-items report it (unreadable_history)."""
    from .artifact_observation import ArtifactObservationError, observation_records  # late: it imports this module
    folder = safe_path(root, 'artifact-observations')
    if not folder.is_dir():
        return [], {}
    items, reviews = [], {}
    for history in sorted(path for path in folder.glob('a_*') if path.is_dir()):
        try:
            records = observation_records(root, history.name)
        except (ArtifactObservationError, OSError, ValueError):
            continue
        for index, record in enumerate(records):
            change = record.get('designChange') or {}
            review = (change.get('impactReview') or {}).get('id')
            if review and record.get('outsideCommits'):
                reviews.setdefault(review, set()).update(record['outsideCommits'])
            decided = change.get('aiDecision')
            if decided is None:
                continue
            artifact = query.artifacts.get(history.name) or {}
            outside = list(record['outsideCommits']) if record.get('outsideCommits') else None
            subject = {'artifactId': history.name, 'path': artifact.get('path'), 'outsideCommits': outside,
                       'importantNodeIds': _important_node_ids(query, artifact) if outside and artifact else None}
            items.append(_entry(record['id'], 'observation', decided['decidedBy'], record['recordedAt'], 'acknowledged',
                                decided['reason'], decided['evidence'], subject,
                                'standing' if index == len(records) - 1 else 'superseded',
                                ['inspan', 'artifact-observation', 'show', history.name]))
    return items, reviews


def _order(item):
    return time_order(item['decidedAt'], item['decisionId'])


def _erasure_entries(root):
    from .erasure import erasure_events
    result = []
    for event in erasure_events(root):
        approval = event.get('approval') or {}
        if event['status'] != 'committed' or approval.get('approvedVia') != 'ai_decision':
            continue
        item = _entry(f"{event['id']}#approval", 'erasure', approval.get('approvedBy'),
                      event['completedAt'], 'approved', approval.get('reason'), approval.get('evidence'),
                      {'erasureId': event['id'], 'nodeId': event['request']['nodeId']}, 'standing', [])
        item.update(approvedVia='ai_decision', approvedAt=approval.get('approvedAt'), scope='all', irreversible=True)
        result.append(item)
    return result


def _audit_entries(root):
    from .migration_audit import records
    result = []
    for record in records(root):
        start = record['kind'] == 'audit_start'
        prefix = 'started' if start else 'recorded'
        if record.get(prefix + 'Via') != 'ai_decision':
            continue
        item = _entry(record['id'], 'audit', record.get(prefix + 'By'), record[prefix + 'At'],
                      'started' if start else record['verdict'], record.get('reason'), record.get('evidence'),
                      {'auditId': record['id'] if start else record['auditId'], 'nodeId': record.get('nodeId')},
                      'standing', [])
        item.update(scope='all', recordedVia='ai_decision')
        result.append(item)
    return result


def _feed(root, snapshot):
    from .apply_engine import check_documents
    from .change_review import reverted_ids
    from .history import HistoryQuery  # late: history imports apply_engine like this module
    query, _ = check_documents(snapshot)
    history = HistoryQuery(root)
    committed = history.committed_changes()
    reverted = reverted_ids({entry['changeSetId']: entry['record'] for entry in committed})
    observations, outside_reviews = _observation_entries(root, query)
    # Under the AI decider a review that acknowledged an outside commit is listed whatever actor it names: an AI's
    # review under a person's name would otherwise acknowledge one unseen.
    outside_reviews = outside_reviews if effective_decider(root, snapshot) == 'ai' else {}
    items = (_change_entries(root, history, query, committed, reverted)
             + _review_entries(root, query, outside_reviews) + observations + _erasure_entries(root)
             + _audit_entries(root))
    return sorted(items, key=_order)


def _parse_time(value):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (AttributeError, ValueError):
        return None


def _after(items, since):
    """The items after `since`: a decisionId of the feed, or an RFC 3339 time (UNKNOWN_DECISION for anything else)."""
    if since is None:
        return items
    ids = [item['decisionId'] for item in items]
    if since in ids:
        return items[ids.index(since) + 1:]
    when = _parse_time(since) if 'T' in since else None
    if when is None or when.tzinfo is None:
        raise ApplyError('UNKNOWN_DECISION', f'--since takes a decisionId of inspan decisions or an RFC 3339 time with '
                                             f'a zone: {since}')
    return [item for item in items if (_parse_time(item['decidedAt']) or when) > when]


def _acks(root):
    folder = safe_path(root, ACK_FOLDER)
    if not folder.exists():
        return []
    if not folder.is_dir():
        raise ApplyError('INVALID_ACK', f'{ACK_FOLDER} must be a directory')
    found = []
    for path in sorted(folder.glob('*.json')):
        record = decode_json(safe_path(root, path.relative_to(root)).read_bytes())
        _check_ack(record)
        if path.name != record['id'] + '.json':
            raise ApplyError('INVALID_ACK', f'decision acknowledgement does not match its file: {path.name}')
        found.append(record)
    return found


def _check_ack(record):
    messages = schema_messages(bundled_validator('decision-ack.schema.json'), record)
    if messages:
        raise ApplyError('INVALID_ACK', '; '.join(messages))


def latest_ack(acks):
    """The acknowledgement that reaches furthest ((throughAt, through) order), or None."""
    return max(acks, key=lambda ack: time_order(ack['throughAt'], ack['through']), default=None)


def unacknowledged(items, ack):
    """The feed items after the acknowledged position."""
    if ack is None:
        return list(items)
    mark = time_order(ack['throughAt'], ack['through'])
    return [item for item in items if _order(item) > mark]


def notification_priority(item):
    """Presentation priority, never approval authority or a claim that a person reviewed the event.

    Ordinary registrations, unchanged impact assessments and observations may be summarized. Unknown kinds and
    explicit decisions remain visible; important or irreversible history remains visible even when superseded.
    """
    if item.get('notificationPriority') in ('attention', 'routine'):
        return item['notificationPriority']
    subject = item.get('subject') or {}
    if item.get('important') or item.get('irreversible') or subject.get('outsideCommits') or subject.get('importantNodeIds'):
        return 'attention'
    kind = item.get('kind')
    if kind == 'registration':
        return ('attention' if any(key.startswith('config.') or key.endswith(('.delete', '.erase'))
                                   for key in item.get('counts', {})) else 'routine')
    if kind == 'observation' or (kind == 'impact_review' and item.get('decision') == 'no_change'):
        return 'routine'
    return 'attention'


def notification_summary(items, status='checked'):
    """Read-only digest of unacknowledged audit records. Counts are unknown when their source was not checked."""
    if status == 'not_checked':
        return {'status': status, 'total': None, 'attention': None, 'routine': None, 'byKind': {}, 'byState': {}}
    kinds, states = {}, {}
    for item in items:
        kind, state = item.get('kind', 'unknown'), item.get('state', 'unknown')
        kinds[kind] = kinds.get(kind, 0) + 1
        states[state] = states.get(state, 0) + 1
    attention = sum(notification_priority(item) == 'attention' for item in items)
    return {'status': status, 'total': len(items), 'attention': attention, 'routine': len(items) - attention,
            'byKind': dict(sorted(kinds.items())), 'byState': dict(sorted(states.items()))}


def report_enabled(config):
    """Config ai.decisionsReport: False only when it is false (an unattended loop whose reports nobody reads). Pass
    the config of `journaled_config`: a hand-edited config.json never turns the report off."""
    return ((config or {}).get('ai') or {}).get('decisionsReport') is not False


def journaled_config(root, snapshot):
    """config.json of `snapshot` when it equals its last journaled write (a change Core applied set it, as
    effective_decider requires), else None: a setting written by hand, with no approval path, is not taken. Caller
    holds the gate on `root`."""
    from .model_repair import CONFIG_PATH, journal_writes, journaled_file  # late: model_repair reads validate
    raw = snapshot.get(CONFIG_PATH)
    try:
        config = decode_json(raw)
    except (TypeError, ValueError):
        return None
    writes, _ = journal_writes(transaction_index(root, write=False))
    return config if journaled_file(raw, writes.get(CONFIG_PATH)) else None


def report_line(left, config=None):
    """The one line a session puts in its report about the AI decisions the person has not acknowledged (`left`,
    oldest first), or None when there are none or config ai.decisionsReport is false (report_enabled): notification
    counts and the full audit trail, distinct from unfinished work. A session copies it as it is."""
    if not left or not report_enabled(config):
        return None
    summary = notification_summary(left)
    return (f"AI activity: {len(left)} unread notifications ({summary['attention']} attention, "
            f"{summary['routine']} routine); audit trail: inspan decisions. A person's read receipt is optional "
            'and does not block work.')


def feed_from(root, snapshot):
    """(items, latest ack, effective decider) on a snapshot the caller read under the gate on `root`."""
    return _feed(root, snapshot), latest_ack(_acks(root)), effective_decider(root, snapshot)


def decision_feed(project, since=None, project_arg=None):
    """`inspan decisions`: every AI decision (kind approval, conflict, question, change_review, impact_review,
    observation), ordered by (decidedAt, decisionId), after `since` when given, and first `importantKept`: the values
    marked important that a session or an AI kept instead of changing them and that wait for the person's decision
    (important_kept.waiting_values; an acknowledgement never shortens it; records that cannot be read: `error`,
    `unresolved` null). Read-only."""
    from .important_kept import CODE as KEPT_CODE, kept_records, waiting_values  # late: it imports the Apply Engine
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        items, ack, decider = feed_from(root, snapshot)
        config = decode_json(snapshot['config.json'])
        reported = journaled_config(root, snapshot)
        scope = effective_ai_scope(root, snapshot)
        try:
            waiting = waiting_values(kept_records(root, snapshot, project_arg=project_arg))
            kept = {'unresolved': sum(len(row['keptIds']) for row in waiting), 'values': waiting}
        except ApplyError as exc:  # a record that cannot be read: the AI decisions are listed still
            if exc.code != KEPT_CODE:
                raise
            kept = {'unresolved': None, 'values': [], 'error': exc.as_dict()}
    shown = _after(items, since)
    left = unacknowledged(items, ack)
    return {'kind': 'decision_feed', 'decider': configured_decider(config), 'effective': decider,
            'scope': config['approval'].get('aiScope', 'standard'), 'effectiveScope': scope,
            'importantKept': kept,
            'since': since, 'count': len(shown), 'items': shown, 'unacknowledged': len(left),
            'notifications': notification_summary(left),
            'reportLine': report_line(left, reported),
            'acknowledged': ({key: ack[key] for key in ('id', 'through', 'throughAt', 'acknowledgedBy', 'acknowledgedAt')}
                             if ack else None)}


def record_ack(project, through, *, by, via):
    """Append a person's acknowledgement of the feed up to `through` (a decisionId). Never an ai: name: an AI does
    not acknowledge its own decisions. While Core counts the AI decider, only one typed at a terminal
    (interactive_tty): an AI's shell could otherwise empty the person's notification under the person's name."""
    if via not in ACK_VIA:
        raise ValueError(f'acknowledgedVia must be one of {", ".join(ACK_VIA)}')
    if not isinstance(by, str) or not by.strip() or len(by.strip()) > 200:
        raise ValueError('--by must name the person (at most 200 characters)')
    by = by.strip()
    if by.lower().startswith('ai:'):
        raise ApplyError('INVALID_ACK', 'an acknowledgement is a person\'s: --by takes their name, never an ai: name')
    with project_access(project) as root:
        snapshot = read_snapshot(root)
        if via != 'interactive_tty' and effective_decider(root, snapshot) == 'ai':
            raise ApplyError('INVALID_ACK', 'under AI decision mode the person acknowledges AI decisions at their own '
                                            'terminal (inspan decisions ack without --non-interactive); nothing was '
                                            'recorded')
        items = _feed(root, snapshot)
        found = next((item for item in items if item['decisionId'] == through), None)
        if found is None:
            raise ApplyError('UNKNOWN_DECISION', f'not a decision of inspan decisions: {through}')
        record = {'schemaVersion': SCHEMA_VERSION, 'id': 'dack_' + uuid.uuid4().hex, 'through': through,
                  'throughAt': found['decidedAt'], 'acknowledgedBy': by, 'acknowledgedAt': timestamp('microseconds'),
                  'acknowledgedVia': via}
        _check_ack(record)
        atomic_write(safe_path(root, f'{ACK_FOLDER}/{record["id"]}.json'), encode_json(record))
        left = unacknowledged(items, latest_ack(_acks(root)))
    return {'kind': 'decision_ack_result', 'status': 'acknowledged', 'record': record, 'unacknowledged': len(left)}


def decider_status(project):
    """`config ai-decides status`: {kind, decider, effective, decidable, notDecidable, unacknowledged}."""
    from .approval import NOT_DECIDABLE
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        items, ack, decider = feed_from(root, snapshot)
        config = decode_json(snapshot['config.json'])
        scope = effective_ai_scope(root, snapshot)
    return {'kind': 'ai_decides', 'decider': configured_decider(config), 'effective': decider,
            'scope': config['approval'].get('aiScope', 'standard'), 'effectiveScope': scope,
            'decidable': list(dict.fromkeys((*DECIDABLE, *(name for name in NOT_DECIDABLE
                                                        if name != 'incomplete_classification')))) if scope == 'all'
                         else list(DECIDABLE),
            'notDecidable': ['incomplete_classification'] if scope == 'all' else list(NOT_DECIDABLE),
            'humanOnly': ['decisions_ack'] if scope == 'all' else list(HUMAN_ONLY),
            'unacknowledged': len(unacknowledged(items, ack))}


# What an AI decides under the ai decider (config ai-decides status `decidable`).
DECIDABLE = ('strict_mode', 'operation_review', 'destructive_change', 'weakens_rule', 'restructuring', 'queue_full',
             'balanced_review', 'deferred_review', 'conflict', 'question', 'impact_review', 'suggested_edge',
             'resolves_question', 'ledger')
