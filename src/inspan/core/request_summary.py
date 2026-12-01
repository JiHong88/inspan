"""What a person approves, in plain words: the summary `inspan approve` and `inspan apply --approve` show first.

Read-only. The prepared request says what changes; the model as it is now gives the key and title of a Node
an operation names (and the before value of an edited title or summary). A Node the request creates is named
by its proposed key and title. A model that cannot be read leaves IDs in place of names: the summary never
stops an approval. Model text (titles, reasons) is never translated, and characters a terminal would act on
(controls, bidirectional marks) are shown as spaces. The language comes from the environment
(`summary_language`); every language has the same keys, which a test compares.

`operation_counts` is also what the GUI's pending-approval list counts (gui.pending): the page has words
for every kind. The GUI's review panel of one request (gui.approve) shows the same lines (`plain_summary` with
`Names.of`, the cached snapshot).
"""
import os
from pathlib import Path

LANGUAGES = ('en', 'ko')
LANGUAGE_VARIABLES = ('INSPAN_LANG', 'LC_ALL', 'LC_MESSAGES', 'LANG')  # the first one set decides
SHOWN_OPERATIONS = 30  # operation lines the summary prints; the rest is one "and N more" line
SHOWN_REASONS = 8  # approval reasons printed
VALUE_CHARS = 60  # a title, a summary value or a name is cut to this many characters
REASON_CHARS = 300  # the Proposal's summary (the ChangeSet trigger reason)
BOOKKEEPING = frozenset({'trash.create', 'trash.delete'})  # the trash entry a Node delete or restore moves: not shown
# The order operation kinds are counted in; any other kind follows by name.
KIND_ORDER = ('node.create', 'node.update', 'node.transition', 'node.delete', 'node.restore', 'node.erased',
              'node.repair', 'edge.create', 'edge.confirm', 'edge.reject', 'edge.update', 'edge.delete', 'edge.repair',
              'view.create', 'view.update', 'view.delete', 'artifact.create', 'artifact.update', 'artifact.delete',
              'config.update')

TEXT = {
    'en': {
        'heading': 'What you approve',
        'reason': 'Why (Proposal): {text}',
        'counts': '{n} changes: {parts}',
        'rollback': 'Undoes the changes of {id}',
        'more': '... and {n} more',
        'kinds': {
            'node.create': 'add Node', 'node.update': 'edit Node', 'node.transition': 'move Node to another stage',
            'node.delete': 'delete Node (to the trash)', 'node.restore': 'restore Node from the trash',
            'node.erased': 'erase Node', 'node.repair': 'repair Node file',
            'edge.create': 'add relation', 'edge.confirm': 'confirm relation', 'edge.reject': 'reject relation',
            'edge.update': 'edit relation', 'edge.delete': 'delete relation', 'edge.repair': 'repair relation file',
            'view.create': 'add View', 'view.update': 'edit View', 'view.delete': 'delete View',
            'artifact.create': 'link code file', 'artifact.update': 'edit code file link',
            'artifact.delete': 'unlink code file', 'config.update': 'change project settings',
        },
        'relations': {'depends_on': 'depends on', 'implements': 'implements', 'verifies': 'verifies',
                      'constrained_by': 'is constrained by', 'related_to': 'is related to'},
        'title': 'title', 'summary': 'summary', 'content': 'content', 'fields': 'fields', 'removed': '(removed)',
        'erase': 'Erase Node {name} for good (cannot be undone); files: {n}',
        'required': 'Approval is needed because:',
        'notRequired': 'The approval rules do not require approval for this request.',
        'impacts': 'Nodes to check after this change (impact candidates): {n}',
        'rules': {
            'strict_mode': 'layer {layers} is in strict mode: a person approves every change there',
            'explicit_risk': 'the request is marked risky: {risks}',
            'operation_review': 'project settings ask a person to approve: {types}',
            'always_explicit': 'a repair is always approved by a person at a terminal',
            'human_terminal': 'a change only a person approves at a terminal',
            'important_change': 'it changes a value marked important: {important}',
            'owner_human': 'it answers a question marked owner: human; the person decides it',
            'last_verifies': 'it drops the last proof that a Node is tested; a person approves it',
            'skeleton_change': 'it changes the design skeleton; a person approves it at a terminal',
        },
        'reasons': {
            'incomplete_context': 'the request lacks context Core needs', 'risky_change': 'a risky change',
            'non_draft_node': 'it changes a Node that is past draft', 'impact_review': 'other Nodes need a review',
            'confirmed_relationship': 'it adds or changes a confirmed relation',
            'unclassified_operation': 'an operation Core does not classify',
            'lifecycle_transition': 'a Node moves to another stage', 'relationship_update': 'a relation is edited',
            'view_change': 'a View changes', 'config_change': 'project settings change', 'rollback': 'a rollback',
            'artifact_change': 'a code file link changes', 'node_restore': 'a Node comes back from the trash',
            'repair': 'a broken file is repaired',
            'draft_hold': 'a draft hold is added, changed or removed',
        },
    },
    'ko': {
        'heading': '무엇을 승인하나요',
        'reason': '이유(Proposal): {text}',
        'counts': '변경 {n}건: {parts}',
        'rollback': '{id}의 변경을 되돌립니다',
        'more': '… 외 {n}개',
        'kinds': {
            'node.create': 'Node 추가', 'node.update': 'Node 수정', 'node.transition': 'Node 단계 이동',
            'node.delete': 'Node 삭제(휴지통으로)', 'node.restore': 'Node 복원(휴지통에서)',
            'node.erased': 'Node 영구 삭제', 'node.repair': 'Node 파일 수리',
            'edge.create': '관계 추가', 'edge.confirm': '관계 확정', 'edge.reject': '관계 거절',
            'edge.update': '관계 수정', 'edge.delete': '관계 삭제', 'edge.repair': '관계 파일 수리',
            'view.create': 'View 추가', 'view.update': 'View 수정', 'view.delete': 'View 삭제',
            'artifact.create': '코드 파일 연결', 'artifact.update': '코드 파일 연결 수정',
            'artifact.delete': '코드 파일 연결 해제', 'config.update': '프로젝트 설정 변경',
        },
        'relations': {'depends_on': '기댐', 'implements': '구현함', 'verifies': '검증함',
                      'constrained_by': '제약받음', 'related_to': '관련됨'},
        'title': '제목', 'summary': '요약', 'content': '내용', 'fields': '항목', 'removed': '(지움)',
        'erase': 'Node {name}를 영구히 지웁니다(되돌릴 수 없음). 파일 {n}개',
        'required': '승인이 필요한 이유:',
        'notRequired': '승인 규칙상 이 요청은 승인이 필요 없습니다.',
        'impacts': '이 변경 뒤 살펴볼 Node(영향 후보): {n}개',
        'rules': {
            'strict_mode': '{layers} 층은 엄격(strict) 모드라 모든 변경을 사람이 승인합니다',
            'explicit_risk': '위험 표시가 있습니다: {risks}',
            'operation_review': '프로젝트 설정이 사람 승인을 요구하는 작업입니다: {types}',
            'always_explicit': '수리는 언제나 사람이 터미널에서 승인합니다',
            'human_terminal': '사람이 터미널에서만 승인하는 변경입니다',
            'important_change': '중요로 표시된 값을 바꿉니다: {important}',
            'owner_human': '사람 소유로 표시된 질문에 답하므로 사람이 결정합니다',
            'last_verifies': 'Node의 마지막 테스트 근거를 없애므로 사람이 승인합니다',
            'skeleton_change': '설계 골격을 바꾸므로 사람이 터미널에서 승인합니다',
        },
        'reasons': {
            'incomplete_context': 'Core가 판단할 맥락이 모자랍니다', 'risky_change': '위험한 변경입니다',
            'non_draft_node': 'draft를 지난 Node를 바꿉니다', 'impact_review': '다른 Node의 검토가 필요합니다',
            'confirmed_relationship': '확정된 관계를 추가하거나 바꿉니다',
            'unclassified_operation': 'Core가 분류하지 못한 작업이 있습니다',
            'lifecycle_transition': 'Node의 단계가 바뀝니다', 'relationship_update': '관계를 수정합니다',
            'view_change': 'View가 바뀝니다', 'config_change': '프로젝트 설정이 바뀝니다', 'rollback': '되돌리기입니다',
            'artifact_change': '코드 파일 연결이 바뀝니다', 'node_restore': '휴지통의 Node를 되살립니다',
            'repair': '깨진 파일을 수리합니다',
            'draft_hold': 'draft 보류를 추가·변경·해제합니다',
        },
    },
}


def summary_language(environ=None):
    """'ko' when the first of INSPAN_LANG, LC_ALL, LC_MESSAGES, LANG that is set starts with `ko`, else 'en'."""
    environ = os.environ if environ is None else environ
    for name in LANGUAGE_VARIABLES:
        value = (environ.get(name) or '').strip()
        if value:
            return 'ko' if value.lower().startswith('ko') else 'en'
    return 'en'


def shown(value, limit=VALUE_CHARS):
    """Model text on one line: controls and bidirectional marks as spaces, runs of space as one, cut to `limit`."""
    text = ' '.join(''.join(ch if ch.isprintable() else ' ' for ch in str(value)).split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


def operation_kind(op):
    """`entity.action`; an Edge update that only sets its status to confirmed or rejected is edge.confirm or edge.reject."""
    entity, action = op.get('entity'), op.get('action')
    if entity == 'edge' and action == 'update':
        patch = [item for item in op.get('patch') or [] if isinstance(item, dict) and item.get('op') != 'test']
        if patch and all(item.get('path') == '/status' and item.get('op') in ('add', 'replace') for item in patch):
            status = patch[-1].get('value')
            if status in ('confirmed', 'rejected'):
                return 'edge.confirm' if status == 'confirmed' else 'edge.reject'
    return f'{entity}.{action}'


def _order(kind):
    return (KIND_ORDER.index(kind), '') if kind in KIND_ORDER else (len(KIND_ORDER), kind)


def operation_counts(operations):
    """{kind: count} of the operations a person sees (not the trash bookkeeping), in KIND_ORDER."""
    counts = {}
    for op in operations or []:
        if isinstance(op, dict):
            kind = operation_kind(op)
            if kind not in BOOKKEEPING:
                counts[kind] = counts.get(kind, 0) + 1
    return {kind: counts[kind] for kind in sorted(counts, key=_order)}


class Names:
    """Records of the model as it is now and the Nodes a request creates, to name what an operation touches."""

    def __init__(self, nodes=None, edges=None, created=None):
        self.nodes, self.edges, self.created = nodes or {}, edges or {}, created or {}

    @staticmethod
    def _created(prepared):
        operations = [op for op in ((prepared.get('changeSet') or {}).get('operations') or []) if isinstance(op, dict)]
        return {op.get('targetId'): op['data'] for op in operations
                if op.get('entity') == 'node' and op.get('action') in ('create', 'restore') and isinstance(op.get('data'), dict)}

    @classmethod
    def of(cls, prepared, query):
        """From a ModelQuery already read (the GUI's cached snapshot, gui.approve)."""
        return cls(query.nodes, query.edges, cls._created(prepared))

    @classmethod
    def read(cls, prepared, project=None):
        """From the store `project` (else the request's projectRoot); a store that cannot be read gives no records."""
        created = cls._created(prepared)
        store = project if project is not None else prepared.get('projectRoot')
        nodes = edges = None
        if isinstance(store, (str, Path)) and str(store):
            try:
                from .query import ModelQuery  # late: only a summary with a store reads the model
                query = ModelQuery(Path(store))
                nodes, edges = query.nodes, query.edges
            except Exception:  # noqa: BLE001 - a summary is never why an approval fails; IDs stand in for names
                nodes = edges = None
        return cls(nodes, edges, created)

    def node(self, node_id):
        found = self.nodes.get(node_id)
        return found if isinstance(found, dict) else self.created.get(node_id)

    def name(self, node_id):
        """`KEY "title"`, or the ID when the Node is unknown."""
        node = self.node(node_id)
        if not isinstance(node, dict) or not node.get('key'):
            return shown(node_id)
        title = node.get('title')
        return f'{shown(node["key"])} "{shown(title)}"' if title else shown(node['key'])


def _value(value, words):
    if value is None:
        return words['removed']
    return f'"{shown(value)}"' if isinstance(value, str) else shown(value)


def _node_changes(op, before, words):
    """What a Node update changes: title and summary as before -> after, then the content keys and other fields."""
    parts, content, other = [], [], []
    for item in op.get('patch') or []:
        if not isinstance(item, dict) or item.get('op') == 'test':
            continue
        path = str(item.get('path') or '')
        after = item.get('value') if item.get('op') != 'remove' else None
        field = path.split('/')[1] if path.count('/') >= 1 and path != '' else ''
        if path in ('/title', '/summary'):
            old = (before or {}).get(field)
            change = f'{_value(old, words)} → {_value(after, words)}' if old is not None else _value(after, words)
            parts.append(f'{words[field]} {change}')
        elif field == 'content':
            key = path.split('/')[2] if path.count('/') >= 2 else ''
            if key and key not in content:
                content.append(key)
            elif not key and words['content'] not in content:
                content.append(words['content'])
        elif field and field not in other:
            other.append(field)
    if content:
        parts.append(f'{words["content"]}: {", ".join(shown(key, 40) for key in content[:6])}'
                     + (f' (+{len(content) - 6})' if len(content) > 6 else ''))
    if other:
        parts.append(f'{words["fields"]}: {", ".join(shown(key, 40) for key in other[:6])}')
    return '; '.join(parts)


def operation_line(op, names, words):
    kind = operation_kind(op)
    label = words['kinds'].get(kind, f'{op.get("entity")} {op.get("action")}')
    target = op.get('targetId')
    entity = op.get('entity')
    if entity == 'node':
        data = op.get('data') if isinstance(op.get('data'), dict) else {}
        if kind == 'node.create':
            where = ' '.join(shown(data[key], 30) for key in ('layer', 'type') if data.get(key))
            said = f': {words["summary"]} "{shown(data["summary"])}"' if isinstance(data.get('summary'), str) and data['summary'] else ''
            return f'{label} {names.name(target)}' + (f' ({where})' if where else '') + said
        if kind == 'node.update':
            changes = _node_changes(op, names.nodes.get(target), words)
            return f'{label} {names.name(target)}' + (f': {changes}' if changes else '')
        if kind == 'node.transition' and isinstance(op.get('transition'), dict):
            move = op['transition']
            return f'{label} {names.name(target)}: {shown(move.get("from"))} → {shown(move.get("to"))}'
        return f'{label} {names.name(target)}'
    if entity == 'edge':
        edge = op.get('data') if isinstance(op.get('data'), dict) else names.edges.get(target)
        if not isinstance(edge, dict) or not edge.get('from') or not edge.get('to'):
            return f'{label} {shown(target)}'
        relation = edge.get('type')
        said = words['relations'].get(relation)
        line = f'{label}: {names.name(edge["from"])} → {names.name(edge["to"])}'
        line += f' — {said} ({relation})' if said else (f' ({shown(relation)})' if relation else '')
        if kind == 'edge.update':
            fields = sorted({str(item.get('path') or '').split('/')[1] for item in op.get('patch') or []
                             if isinstance(item, dict) and item.get('op') != 'test' and str(item.get('path') or '').count('/')})
            if fields:
                line += f'; {words["fields"]}: {", ".join(shown(field, 40) for field in fields[:6])}'
        return line
    return f'{label} {shown(target)}'


def important_words(requirement):
    """The broken x-important entries of a request (approvalRequirement.importantChanges): `KEY path old -> new
    (changed|removed) "why"` (`nothing` when the path or the Node is gone), '; '-joined."""
    items = [item for item in requirement.get('importantChanges') or () if isinstance(item, dict)]

    def change(item):
        after = shown(item.get('newValue'), 60) if 'newValue' in item else 'nothing'
        return f'{shown(item.get("value"), 60)} -> {after} ({shown(item.get("change"), 20)})'
    return '; '.join(dict.fromkeys(f'{shown(item.get("key"), 40)} {shown(item.get("path"), 80)} {change(item)} '
                                   f'"{shown(item.get("why"), 160)}"' for item in items)) or '-'


def required_lines(requirement, words):
    """The approval rules that hold, in words; a rule or reason without words keeps Core's message."""
    lines = []
    for item in requirement.get('requiredBy') or []:
        if not isinstance(item, dict):
            continue
        rule = item.get('rule')
        if rule == 'balanced_review' and item.get('reason') in words['reasons']:
            line = words['reasons'][item['reason']]
        elif rule in words['rules']:
            line = words['rules'][rule].format(layers=', '.join(map(str, item.get('layers') or [])) or '-',
                                               risks=', '.join(map(str, item.get('risks') or [])) or '-',
                                               types=', '.join(map(str, item.get('operationTypes') or [])) or '-',
                                               important=important_words(requirement))
        else:
            line = shown(item.get('message') or rule or '', 160)
        if line and line not in lines:
            lines.append(line)
    return lines


def plain_summary(prepared, names=None, lang='en'):
    """The lines a person reads before typing `yes <hash8>` (indented below a heading)."""
    words = TEXT[lang if lang in TEXT else 'en']
    names = names if names is not None else Names()
    lines = [f'{words["heading"]}:']
    change_set = prepared.get('changeSet') if isinstance(prepared.get('changeSet'), dict) else {}
    reason = (change_set.get('trigger') or {}).get('reason') if isinstance(change_set.get('trigger'), dict) else None
    if reason:
        lines.append('  ' + words['reason'].format(text=shown(reason, REASON_CHARS)))
    if change_set.get('reverts'):
        lines.append('  ' + words['rollback'].format(id=shown(change_set['reverts'])))
    if prepared.get('kind') == 'prepared_erasure':
        lines.append('  ' + words['erase'].format(name=names.name(prepared.get('nodeId')),
                                                  n=len(prepared.get('files') or [])))
    operations = [op for op in change_set.get('operations') or []
                  if isinstance(op, dict) and operation_kind(op) not in BOOKKEEPING]
    if operations:
        counts = operation_counts(operations)
        parts = ', '.join(f'{words["kinds"].get(kind, kind)} {n}' for kind, n in counts.items())
        lines.append('  ' + words['counts'].format(n=len(operations), parts=parts))
        lines.extend(f'  {at}. {operation_line(op, names, words)}'
                     for at, op in enumerate(operations[:SHOWN_OPERATIONS], 1))
        if len(operations) > SHOWN_OPERATIONS:
            lines.append('  ' + words['more'].format(n=len(operations) - SHOWN_OPERATIONS))
    requirement = prepared.get('approvalRequirement') if isinstance(prepared.get('approvalRequirement'), dict) else {}
    deferral = requirement.get('deferral') if isinstance(requirement.get('deferral'), dict) else {}
    # A deferred request a person approves here (apply --approve, the GUI) is reviewed for the same reasons.
    if requirement.get('required') or deferral.get('status') == 'deferred':
        reasons = required_lines(requirement, words)
        lines.append('  ' + words['required'])
        lines.extend(f'    - {line}' for line in reasons[:SHOWN_REASONS])
        if len(reasons) > SHOWN_REASONS:
            lines.append('    ' + words['more'].format(n=len(reasons) - SHOWN_REASONS))
    else:
        lines.append('  ' + words['notRequired'])
    if 'impacts' in prepared:
        lines.append('  ' + words['impacts'].format(n=len(prepared.get('impacts') or [])))
    return lines
