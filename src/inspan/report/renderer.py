"""Read-only design-status report: the state of the design, from one snapshot.

A View document shows design content; this report shows design status. It follows
the View renderer's rules: sources are never changed, nothing is executed or fetched,
every model string is escaped, and the result is a snapshot-time derivation. Both
formats are built from the same section blocks, so sections, order and figures match.

sourceHash is the hash of everything the report shows except its generation time
(snapshotHash, options including the language, and the observation, drift, test-run,
open-item and history figures). The words come from report.text.TEXT (English by default, or Korean).
Unlike a View document, any model change changes it.
"""
from ..core.inferred_record import standing

import html
import json
import re

from . import design_quality
from ..core.query import ModelQuery
from .design_overview import collect, options as report_options
from .design_quality import broad_relations
from .graph_layout import LAYERS, layout
from .tokens import layer_names
from ..core.model_store import document_hash, project_access, read_snapshot
from .open_items import (CATEGORIES as OPEN_CATEGORIES, NOTIFICATION_DETAILS, SUMMARY_ITEMS,
                         activity_projection, attention_notifications, notification_excerpt)
from .text import LANGUAGES, TEXT
from .view_renderer import FORMATS, html_page, markdown_text, plain_text

KINDS = ('design-status',)
DIAGRAMS = ('auto', 'full', 'summary', 'none')
SUMMARY_NODES = 40    # above this, or when a column overflows, `auto` draws the layer summary (a readable full diagram is small)
FILE_ROWS = 50        # file and drift rows listed in the code-links section; the rest are counted
QUIET_STATES = ('current', 'unobserved')  # observation states counted, not listed, in the file table
BOX_W, BOX_H = 132, 46


def _timestamp():
    from ..core.apply_engine import timestamp
    return timestamp()


# Section blocks: ('p', text) ('note', text) ('kv', [(label, cell)]) ('table', headers, rows, numeric_columns)
# ('list', [cell]) ('diagram',) ('anchors', [(node, cell...)]). A cell is text, ('code', text) or ('link', text, nodeId).

def _code(value):
    return ('code', str(value))


def _key_cell(node):
    """The key, then each former key (keyAliases) in parentheses: a reader still finds the Node by its old key."""
    aliases = node.get('keyAliases') or []
    return _code(node['key'] + (f' ({", ".join(aliases)})' if aliases else ''))


def _overview(data, t):
    counts, v = data['counts'], data['validation']
    impl = data['implementation']['coverage']
    return [('kv', [
        (t['project'], data['project']['name']),
        (t['approvalMode'], data['project']['approvalMode']),
        ('snapshotHash', _code(data['snapshotHash'])),
        (t['counts'], f"{counts['nodes']} / {counts['edges']} / {counts['views']} / {counts['artifacts']}"),
        (t['structural'], t['structuralValue'].format(status=v['status'], errors=len(v['errors']),
                                                      warnings=len(v['warnings']))),
        (t['semanticImpl'], t['unverifiedPair']),
        (t['coverage'], t['coverageValue'].format(impl=impl['withImplements'], implTotal=impl['implementationNodes'],
                                                  ver=impl['specsWithVerifies'], verTotal=impl['specNodes'])),
    ])] + ([('list', [t['error'].format(message=e) for e in v['errors']])] if v['errors'] else []) + _broken(data, t)


def _broken(data, t):
    broken = data.get('broken')
    if not broken:
        return []
    first = lambda entry: entry['errors'][0]['message'] if entry['errors'] else '-'  # noqa: E731
    blocks = [('h3', t['brokenHeading']),
              ('table', [t['record'], 'id', t['path'], t['cause'], t['message']],
               [[entry['entity'], _code(entry['id']), _code(entry['path']), _code(entry['cause']), first(entry)]
                for entry in broken['items']], ())]
    if broken['detached']:
        blocks += [('h3', t['detachedHeading']),
                   ('table', ['Edge', 'Node', t['reason']],
                    [[_code(item['id']), ', '.join(item['nodeIds']), _code(item['reason'])] for item in broken['detached']], ())]
    return blocks


def _layer_label(layer, names, t):
    return f'{layer} {names.get(layer, t["other"])}'


def _layers(data, names, t):
    blocks = [('table', [t['layer'], 'Node', 'draft', 'review', 'approved', 'deprecated', t['received'], t['sent']],
               [[_layer_label(l['layer'], names, t), l['count'], *(l['lifecycle'].get(s, 0) for s in
                 ('draft', 'review', 'approved', 'deprecated')), l['incoming'], l['outgoing']]
                for l in data['layers']], range(1, 8))]
    blocks.append(('note', t['layersNote']))
    for layer in data['layers']:
        if not layer['nodes']:
            continue
        blocks.append(('h3', _layer_label(layer['layer'], names, t)))
        blocks.append(('anchors', ['key', 'title', 'type', 'lifecycle', 'revision'],
                       [(n['id'], [_key_cell(n), n['title'], _code(n['type']), n['lifecycle'], n['revision']])
                        for n in layer['nodes']]))
    return blocks


def _relations(data, keys, t):
    r = data['relations']
    rows = [[_code(kind), *(row[s] for s in ('confirmed', 'suggested', 'rejected'))] for kind, row in r['byType'].items()]
    rows.append([t['total'], *(r['totals'][s] for s in ('confirmed', 'suggested', 'rejected'))])
    watch = r['watchPaths']
    blocks = [('table', ['type', 'confirmed', 'suggested', 'rejected'], rows, (1, 2, 3)),
              ('kv', [(t['watchPaths'], f"{watch['withPaths']} / {watch['total']}"),
                      (t['isolated'], len(r['isolated'])), (t['suggestedEdges'], len(r['suggested'])),
                      (t['cycles'], len(data['checks']['cycles']))])]
    blocks.append(('h3', t['isolated']))
    blocks.append(('list', [('link', f"{n['key']} {n['title']}", n['id']) for n in r['isolated']]))
    blocks.append(('h3', t['unconfirmed']))
    blocks.append(('table', ['Edge', 'from', 'to', 'type', 'reason'],
                   [[_code(e['id']), keys.get(e['from'], e['from']), keys.get(e['to'], e['to']), _code(e['type']),
                     e['reason']] for e in r['suggested']], ()))
    if data['checks']['cycles']:
        blocks.append(('h3', t['cyclesHeading']))
        blocks.append(('list', [' → '.join(trail) for trail in data['checks']['cycles']]))
    return blocks


def _impact(data, t):
    i = data['impact']
    blocks = [('table', ['key', 'title', t['layer'], t['candidates'], t['maxDepth']],
               [[('link', n['key'], n['id']), n['title'], n['layer'], n['candidates'], n['maxDepth']]
                for n in i['items']], (3, 4))]
    if i['more']:
        blocks.append(('p', t['moreImpact'].format(n=i['more'])))
    blocks.append(('note', t['impactNote'].format(n=i['withCandidates'], basis=i['basis'])))
    return blocks


def _quality(data, keys, t, query=None):
    q = data['quality']
    if q['status'] == 'not_checked':
        broken = q.get('brokenRecordCount', 0)
        return [('p', t['qualityNotCheckedBroken'].format(n=broken) if broken else t['qualityNotChecked'])]
    counts = data['checks']['qualityFindings']
    blocks = [('kv', [(t['ruleSet'], _code(q['ruleSetVersion'])), ('warning', counts['warning']), ('info', counts['info']),
                      (t['withoutSchema'], data['checks']['nodesWithoutContentSchema'])])]
    order = {'warning': 0, 'info': 1}
    findings = sorted(q['findings'], key=lambda f: (order.get(f['severity'], 2), f['ruleId'], f['targetId']))
    blocks.append(('table', [t['severity'], t['rule'], t['target'], 'Node', t['message']],
                   [[f['severity'], _code(f['ruleId']), _code(f['targetId']),
                     ', '.join(keys.get(n, n) for n in f['nodeIds']), _rule_message(f, t, keys, query)] for f in findings], ()))
    return blocks


def _record_value(record, pointer):
    """The value at a finding's JSON-pointer `path` inside its target record, or None."""
    value = record
    for part in pointer.split('/')[1:]:
        part = part.replace('~1', '/').replace('~0', '~')
        if isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return None
    return value


def _rule_values(finding, keys, query):
    """The values a rule's sentence names, read from the finding's target record (the same records Core
    checked); None when they cannot be read, so the caller keeps Core's message."""
    rule, nodes = finding['ruleId'], finding['nodeIds']
    values = {'n': len(nodes), 'nodes': ', '.join(keys.get(n, n) for n in nodes)}
    if rule in ('edge.reason_blank', 'artifact.broad_file', 'node.suggested_only', 'node.unconnected',
                'node.duplicate_title', 'node.outside_skeleton'):
        return values
    if query is None:
        return None
    entity = {'edge': query.edges, 'artifact': query.artifacts, 'node': query.nodes}.get(finding['entity'], {})
    record = entity.get(finding['targetId'])
    if record is None:
        return None
    if rule == 'node.term_avoided':
        from ..core.skeleton import avoided_terms, read_skeleton
        skeleton = read_skeleton(query.nodes)
        words = avoided_terms(_record_value(record, finding['path']) or '', skeleton) if skeleton else []
        return bool(words) and {**values, 'terms': ', '.join(repr(word) for word, _ in words)}
    if rule in ('skeleton.unfilled', 'skeleton.slot_overfilled'):
        entry = _record_value(record, finding['path'])
        return isinstance(entry, dict) and {**values, 'slot': entry.get('slot'), 'count': len(nodes) - 1}
    if rule == 'edge.watch_path_missing':
        pointer = _record_value(record, finding['path'])
        return pointer is not None and {**values, 'pointer': pointer, 'target': keys.get(record['to'], record['to'])}
    if rule == 'artifact.node_path_missing':
        pointer = _record_value(record, finding['path'])
        return pointer is not None and {**values, 'pointer': pointer}
    if rule == 'artifact.binding_overlap':
        node, = nodes
        scoped = {b['relation'] for b in record['bindings'] if b['nodeId'] == node and ('unitId' in b or 'nodePath' in b)}
        whole = {b['relation'] for b in record['bindings'] if b['nodeId'] == node and 'unitId' not in b and 'nodePath' not in b}
        return {**values, 'relations': ', '.join(sorted(scoped & whole))}
    if rule == 'node.unknown_type':
        return {**values, 'type': record['type'], 'layer': record['layer']}
    if rule == 'node.open_conflict':
        entry = _record_value(record, finding['path'])
        return isinstance(entry, dict) and {**values, 'id': entry.get('id'), 'topic': entry.get('topic'),
                                            'readings': len(entry.get('readings') or ())}
    if rule == 'node.conflict_like_note':
        return {**values, 'key': finding['path'].split('/', 2)[2].replace('~1', '/').replace('~0', '~')}
    if rule == 'node.broad_binding':
        files = {}
        for artifact in query.artifacts.values():
            for b in artifact['bindings']:
                if b['nodeId'] == record['id'] and 'unitId' not in b and 'nodePath' not in b:
                    files.setdefault(b['relation'], set()).add(artifact['id'])
        broad = broad_relations(record, files)
        return bool(broad) and {**values, 'limit': design_quality.BROAD_NODE_FILES, 'relations': ', '.join(f'{relation} {count}' for relation, count in broad)}
    return None


def _rule_message(finding, t, keys=None, query=None):
    """The report language's sentence for a known rule, filled with the values Core's message names. An
    unknown rule, or one whose values cannot be read, keeps Core's (English) message."""
    template = t['ruleMessages'].get(finding['ruleId'])
    values = template and _rule_values(finding, keys or {}, query)
    return template.format(**values) if values else finding['message']


def _capped(rows, t):
    """At most FILE_ROWS rows and, past that, the `n more` sentence as a separate block."""
    more = len(rows) - FILE_ROWS
    return rows[:FILE_ROWS], ([('p', t['moreRows'].format(n=more))] if more > 0 else [])


def _implementation(data, keys, t):
    impl = data['implementation']
    a, cov, obs, units = impl['artifacts'], impl['coverage'], impl['observations'], impl['units']
    unit_check = (t['unitCheckValue'].format(**units) if units['status'] == 'checked'
                  else t['unitCheckNone'].format(reason=units.get('reason', '-')))
    blocks = [('kv', [(t['files'], a['files']), (t['units'], t['unitsValue'].format(units=a['units'], files=a['filesWithUnits'])),
                      (t['implLayers'], ', '.join(impl['layers'])),
                      (t['withImplements'], f"{cov['withImplements']} / {cov['implementationNodes']}"),
                      (t['withVerifies'], f"{cov['specsWithVerifies']} / {cov['specNodes']}"),
                      (t['unitCheck'], unit_check)])]
    blocks.append(('h3', t['byNode']))
    blocks.append(('table', ['key', 'title', t['layer'], 'implements', 'verifies'],
                   [[('link', n['key'], n['id']), n['title'], n['layer'], ', '.join(n['implements']) or '-',
                     ', '.join(n['verifies']) or '-'] for n in impl['nodes']
                    if n['implementationLayer'] or n['implements'] or n['verifies']], ()))
    blocks.append(('h3', t['byFile']))
    counts = ', '.join(f'{k} {v}' for k, v in obs['counts'].items()) or t['none']
    blocks.append(('p', t['observations'].format(counts=counts)))
    quiet = {state: obs['counts'].get(state, 0) for state in QUIET_STATES}
    rows, more = _capped([[_code(f['path']), f['state'], ', '.join(f['staleReasons']) or '-', f['units']]
                          for f in obs['files'] if f['state'] not in QUIET_STATES], t)
    if rows or not any(quiet.values()):
        blocks.append(('table', [t['file'], t['state'], t['reasons'], t['units']], rows, (3,)))
    blocks += more
    if any(quiet.values()):
        blocks.append(('p', t['quietFiles'].format(**quiet)))
    drift = impl['drift']
    blocks.append(('h3', t['drift']))
    if drift['status'] == 'not_checked':
        blocks.append(('p', t['driftNotChecked'].format(reason=drift['reason'])))
    else:
        blocks.append(('p', t['driftSummary'].format(status=drift['status'], git=drift['git']['status'],
                                                     warning=drift['summary']['warning'], info=drift['summary']['info'])))
        if quiet['unobserved']:
            blocks.append(('p', t['driftUnobserved'].format(n=quiet['unobserved'])))
        order = {'warning': 0, 'info': 1}
        listed = sorted((i for i in drift['items'] if i['kind'] != 'unobserved'),
                        key=lambda i: (order.get(i['severity'], 2), i['kind'], i['path']))
        rows, more = _capped([[_code(i['kind']), i['severity'],
                               _code(i['path'] + (f" · {i['unit']['kind']} {i['unit']['name']}" if i.get('unit') else '')),
                               ', '.join(keys.get(n, n) for n in i.get('nodeIds') or []) or '-'] for i in listed], t)
        blocks.append(('table', ['kind', t['severity'], t['path'], 'Node'], rows, ()))
        blocks += more
    blocks.append(('note', t['codeNote']))
    return blocks


def _tests(data, t):
    impl = data['implementation']
    if impl['testRuns'] is None:
        return [('p', t['testsUnreadable'])]
    rows = []
    for n in impl['nodes']:
        if n['layer'] != 'L6':
            continue
        run = n.get('latestTestRun')
        if run is None:
            rows.append([('link', n['key'], n['id']), n['title'], t['noRun'], '-', '-', '-'])
        else:
            rows.append([('link', n['key'], n['id']), n['title'], run['outcome'], run['freshness'],
                         _code(run['finishedAt']), _code(' '.join(run['command']))])
    return [('kv', [(t['records'], impl['testRuns']['records']), (t['basis'], _code(impl['testRuns']['attestation']))]),
            ('table', ['key', 'title', t['outcome'], 'freshness', 'finishedAt', t['command']], rows, ())]


def _recent(data, keys, t):
    recent = data['recentChanges']
    if recent is None:
        return [('p', t['historyUnreadable'])]
    rows = []
    for c in recent['items']:
        trigger = c['trigger']
        target = keys.get(trigger.get('targetId'), trigger.get('targetId') or '-')
        rows.append([_code(c['createdAt']), c['status'], c['executionStatus'], f"{trigger.get('entity', '-')} {target}",
                     trigger.get('reason', ''), c['approvedBy'] or '-', _code(c['changeSetId'])])
    blocks = [('table', ['createdAt', 'status', t['execution'], t['changeTarget'], 'reason', 'approvedBy', 'ChangeSet'],
               rows, ())]
    if recent['total'] > len(recent['items']):
        blocks.append(('p', t['recentMore'].format(total=recent['total'], shown=len(recent['items']))))
    return blocks


def _open_row(name, item, keys, t):
    """One row of the open-items table: [category, ChangeSet, target, state, next command]."""
    label = t['openCategories'][name]
    if name in ('estimates', 'questions') and item.get('kind') == 'inferred_question':
        node = item['nodeId']
        return [label, '-', ('link', keys[node], node) if node in keys else _code(node),
                item.get('question') or item.get('questionId'), _code(item.get('next', ''))]
    if name == 'questions':
        return [label, _code(item.get('proposalId') or '-'), _code(item.get('batchId') or '-'),
                item.get('text', ''), _code(item.get('next', ''))]
    if name == 'drafts':
        node = item['nodeId']
        return [label, '-', ('link', keys[node], node) if node in keys else _code(node),
                f"{item['state']} ({item.get('ageChangeSets', '?')}/{item.get('graceChangeSets', '?')})", _code(item.get('next', ''))]
    if name == 'scan':
        return [label, _code(item.get('proposalId') or '-'), _code(item.get('slotId') or item.get('path') or item.get('batchId') or '-'),
                item['kind'], _code(item.get('next', ''))]
    if name == 'migration':
        return [label, item['kind'], _code(item.get('metric') or item.get('slot') or item.get('slotId') or '-'),
                f"{item['value']}/{item['limit']}" if 'value' in item and 'limit' in item else item.get('nodeId', '-'),
                _code(item.get('next', ''))]
    if name in ('unreviewed', 'stale'):
        node = item['nodeId']
        target = ('link', keys[node], node) if node in keys else _code(node or '-')
        reasons = ', '.join(dict.fromkeys(item.get('staleReasons', []) + item.get('implementationStaleReasons', [])))
        state = item['state'] + (f' ({reasons})' if reasons else '')
        return [label, _code(item['changeSetId']), target, state, _code(item['next'])]
    if name == 'code':
        return [label, '-', _code(item['path']), item['state'], _code(item['next'])]
    if name == 'implementation':
        if 'kind' in item:  # a changed file's own error, one row for every check it fails
            state = item['kind'] + (f" ({item['state']})" if item['state'] else '')
            return [label, '-', _code(item['path']), state, _code(item['next'])]
        kinds = ', '.join(f'{kind} {n}' for kind, n in item['errorKinds'].items())
        return [label, _code(item['changeSetId']), kinds or '-', 'incomplete', _code(item['next'])]
    if name == 'coverage':  # the standing state of a managed project: a file, or a Node and the newest change of it
        if 'path' in item:  # a file: not registered, or registered without a binding
            return [label, '-', _code(item['path']), item['kind'], _code(item['next'])]
        node = item['nodeId']
        state = item['kind'] + (' (suggested only)' if item['suggestedOnly'] else '')
        return [label, _code(item['changeSetId']) if item['changeSetId'] else '-',
                ('link', keys[node], node) if node in keys else _code(node), state, _code(item['next'])]
    if name == 'rules':  # a rule check's hits in one registered file: candidates for review, not verdicts
        lines = ', '.join(str(line) for line in item['lines'][:5]) + (', …' if item['hitCount'] > 5 else '')
        return [label, '-', _code(item['path']), f"{item['key'] or item['nodeId']} {item['checkId']}: L{lines}",
                _code(item['next'])]
    if name == 'conflicts':  # an open conflict record (the person decides), or a malformed one
        node = item['nodeId']
        target = ('link', keys[node], node) if node in keys else _code(node)
        if item['state'] == 'malformed':
            return [label, '-', target, f"malformed ({item['problem']})", _code(item['next'])]
        what = f"{item['conflictId']} {item['topic']}" + (f" ({item['path']})" if item['path'] else '')
        return [label, '-', target, f"open: {what}, {len(item['readings'])} readings", _code(item['next'])]
    if name == 'tests':  # a Node whose latest test run did not pass (a regression when an earlier one passed)
        node = item['nodeId']
        state = item['outcome'] + (' (regression)' if item['regression'] else '')
        return [label, '-', ('link', keys[node], node) if node in keys else _code(node), state, _code(item['next'])]
    if name == 'lag':  # a Node that states identifiers the code had and live code no longer has
        node = item['nodeId']
        terms = ', '.join(sorted(term['term'] for term in item['terms']))
        return [label, '-', ('link', keys[node], node) if node in keys else _code(node), f'not in code: {terms}',
                _code(item['next'])]
    if name == 'docs':  # a generated document that is not its View's rendering (stale, edited by hand, …)
        return [label, '-', _code(item['path']), item['state'], _code(item['next'])]
    if name == 'unguarded':  # an L1 rule Node with no check and no test code
        node = item['nodeId']
        return [label, '-', ('link', keys[node], node) if node in keys else _code(node), item['type'],
                _code(item['next'])]
    if name == 'decisions':  # an AI decision the person has not acknowledged (inspan decisions)
        return [label, _code(item.get('changeSetId') or '-'), _code(item['decisionId']),
                f"{item['kind']} by {item['decidedBy']} ({item['state']})", _code(item['details'])]
    if name == 'pending':  # a prepared request nobody applied (the person approves it, or the AI applies it)
        return [label, _code(item['changeSetId']), _code(item['path']), item['state'], _code(item['next'])]
    if name == 'edits':  # a valid model file edited outside Core (the person repairs it)
        return [label, '-', _code(item['path']), item['state'], _code(item['next'])]
    ends = f"{keys.get(item['from'], item['from'])} → {keys.get(item['to'], item['to'])}"
    return [label, '-', f"{item['edgeId']} {item['type']} {ends}", 'suggested', _code(item['next'])]


def _open_items(data, keys, t):
    """Outstanding work and a separate digest of AI notifications from the same open-items snapshot."""
    found = data['openItems']
    if 'categories' not in found:
        return [('p', t['openNotChecked'].format(reason=found['reason']))]
    counts, categories = found['counts'], found['categories']
    activity, notifications = activity_projection(categories)
    kv = [(t['openCategories'][name], counts[name] if counts[name] is not None
           else t['openCategoryNotChecked'].format(reason=categories[name]['reason']))
          for name in OPEN_CATEGORIES if name != 'decisions' and categories[name]['status'] != 'off']
    blocks = [('kv', [*kv, (t['total'], activity['total'])])]
    implementation = categories['implementation']
    if implementation['status'] == 'checked':
        window, scope = implementation['window'], implementation['scope']
        values = {'checked': window['checked'], 'anchor': window['anchor'],
                  'source': t['openSources'].get(scope['source'], scope['source']), 'files': scope['changedFiles']}
        blocks.append(('p', (t['openWindow'] if window['anchor'] else t['openWindowAll']).format(**values)))
    rows = [_open_row(name, item, keys, t) for name in OPEN_CATEGORIES if name != 'decisions'
            for item in categories[name]['items']]
    more = len(rows) - FILE_ROWS
    blocks.append(('table', [t['openCategory'], 'ChangeSet', t['target'], t['state'], t['openNext']], rows[:FILE_ROWS], ()))
    if more > 0:
        blocks.append(('p', t['openMore'].format(n=more)))
    blocks.append(('p', t['openNote']))
    if notifications['status'] == 'not_checked':
        blocks.append(('p', t['notificationsNotChecked']))
    elif notifications['total']:
        blocks += [('h3', t['notificationsHeading']), ('p', t['notificationsSummary'].format(**notifications))]
        selected = attention_notifications(categories['decisions']['items'])[:SUMMARY_ITEMS]
        for row in selected:
            blocks.append(('p', f"{row['decisionId']} — {row['kind']} ({row['state']})"))
            if row.get('irreversible'):
                blocks.append(('p', t['notificationsIrreversible']))
            changes = row.get('importantChanges') or ()
            for change in changes[:NOTIFICATION_DETAILS]:
                before = json.dumps(change.get('value'), ensure_ascii=False, sort_keys=True)
                after = json.dumps(change.get('newValue'), ensure_ascii=False, sort_keys=True)
                blocks.append(('p', f"{change.get('key') or change.get('nodeId')} {change.get('path')}: "
                               f'{notification_excerpt(before)} → {notification_excerpt(after)}'))
            evidence = row.get('evidence') or ()
            omitted = max(0, len(changes) - NOTIFICATION_DETAILS) + max(0, len(evidence) - NOTIFICATION_DETAILS)
            if omitted:
                blocks.append(('p', t['notificationsDetailsMore'].format(n=omitted)))
            if row.get('reason'):
                blocks.append(('p', notification_excerpt(row['reason'], 400)))
            blocks += [('p', _code(notification_excerpt(item['reference']))) for item in evidence[:NOTIFICATION_DETAILS]]
        blocks.append(('p', t['notificationsMore'].format(n=notifications['total'] - len(selected))))
    return blocks


def _sections(data, names, t, query=None):
    keys = {n['id']: n['key'] for layer in data['layers'] for n in layer['nodes']}
    bodies = [_overview(data, t), [('diagram',)], _layers(data, names, t), _relations(data, keys, t), _impact(data, t),
              _quality(data, keys, t, query), _implementation(data, keys, t), _tests(data, t), _recent(data, keys, t),
              _open_items(data, keys, t), [('p', t['unverified'])]]
    return list(zip(t['sections'], bodies))


def _diagram_mode(requested, data, placed):
    if requested != 'auto':
        return requested
    return 'summary' if data['counts']['nodes'] > SUMMARY_NODES or placed['overflow'] else 'full'


# --- Markdown -------------------------------------------------------------------------------------

def _md_cell(cell):
    if isinstance(cell, tuple):
        if cell[0] == 'anchor':  # the target of the diagram and table links
            return f'<a id="node-{cell[1]}"></a>'
        if cell[0] == 'code':
            # GFM splits table cells on | even inside code spans; \| keeps it in the cell.
            text = ' '.join(cell[1].split()).replace('`', "'").replace('|', '\\|')
            return f'`{text}`' if text else ''
        return f'[{markdown_text(cell[1])}](#node-{cell[2]})'
    return markdown_text(str(cell))


def _md_table(headers, rows, none):
    if not rows:
        return [none, '']
    lines = ['| ' + ' | '.join(markdown_text(h) for h in headers) + ' |', '|' + '|'.join(' --- ' for _ in headers) + '|']
    lines += ['| ' + ' | '.join(_md_cell(c) for c in row) + ' |' for row in rows]
    return lines + ['']


def _mermaid_label(text):
    text = ' '.join(str(text).split())
    for old, new in (('#', '#35;'), ('"', '#quot;'), ('<', '#lt;'), ('>', '#gt;'), ('`', '#96;')):
        text = text.replace(old, new)
    return text


MERMAID_ARROWS = {'depends_on': '-->', 'implements': '==>', 'verifies': '--o', 'constrained_by': '-.->', 'related_to': '---'}


def _mermaid(data, nodes, edges, names, mode, t):
    lines = ['```mermaid', 'graph LR']
    if mode == 'summary':
        for layer in data['layers']:
            lines.append(f'  {layer["layer"]}["{_mermaid_label(_layer_label(layer["layer"], names, t))} ({layer["count"]})"]')
        for flow in data['layerFlows']:
            lines.append(f'  {flow["from"]} -->|{flow["confirmed"]}| {flow["to"]}')
    else:
        for layer in data['layers']:
            if not layer['nodes']:
                continue
            lines.append(f'  subgraph {layer["layer"]}["{_mermaid_label(_layer_label(layer["layer"], names, t))}"]')
            lines += [f'    {n["id"]}["{_mermaid_label(n["key"] + " " + n["title"])}"]' for n in layer['nodes']]
            lines.append('  end')
        for e in edges:
            label = '' if e['status'] == 'confirmed' else f'|{e["status"]}|'
            lines.append(f'  {e["from"]} {MERMAID_ARROWS.get(e["type"], "-->")}{label} {e["to"]}')
    return lines + ['```', '']


def _markdown_document(data, sections, diagram, generated_at, source_hash, t):
    title = t['title'].format(project=data['project']['name'])
    lines = [f'# {markdown_text(title)}', '',
             t['generated'].format(at=f'`{generated_at}`', hash=f'`{data["snapshotHash"]}`'), '',
             f'Source: `{source_hash}`', '', markdown_text(t[_notice(data)]), '']
    for number, (heading, blocks) in enumerate(sections, 1):
        lines += [f'## {number}. {markdown_text(heading)}', '']
        for block in blocks:
            kind = block[0]
            if kind == 'diagram':
                lines += diagram
            elif kind == 'h3':
                lines += [f'### {markdown_text(block[1])}', '']
            elif kind in ('p', 'note'):
                lines += [markdown_text(block[1]) if kind == 'note' else _md_inline(block[1]), '']
            elif kind == 'kv':
                lines += _md_table([t['item'], t['value']], [[label, value] for label, value in block[1]], t['none'])
            elif kind == 'table':
                lines += _md_table(block[1], block[2], t['none'])
            elif kind == 'anchors':
                lines += _md_table(['', *block[1]], [[('anchor', nid), *cells] for nid, cells in block[2]], t['none'])
            elif kind == 'list':
                lines += ([f'- {_md_cell(item)}' for item in block[1]] if block[1] else [t['none']]) + ['']
    return '\n'.join(lines)


def _notice(data):
    return 'noticeFailed' if data['validation']['errors'] else 'notice'


def _md_inline(text):
    """Plain sentences with `code` spans kept as code; spaces around the spans are kept."""
    def prose(part):
        lead, trail = part[:len(part) - len(part.lstrip())], part[len(part.rstrip()):]
        return (' ' if lead else '') + markdown_text(part) + (' ' if trail and part.strip() else '')
    parts = re.split(r'(`[^`]*`)', text)
    return ''.join(p if p.startswith('`') and p.endswith('`') and len(p) > 1 else prose(p) for p in parts)


# --- HTML -----------------------------------------------------------------------------------------

def _html_cell(cell):
    if isinstance(cell, tuple):
        if cell[0] == 'code':
            return f'<code>{html.escape(cell[1])}</code>'
        return f'<a href="#node-{cell[2]}">{html.escape(cell[1])}</a>'
    return html.escape(str(cell))


def _html_table(headers, rows, none, numeric=(), anchors=None):
    if not rows:
        return f'<p>{html.escape(none)}</p>'
    head = ''.join(f'<th{" class=num" if i in numeric else ""}>{html.escape(h)}</th>' for i, h in enumerate(headers))
    body = []
    for index, row in enumerate(rows):
        attr = f' id="node-{anchors[index]}"' if anchors else ''
        cells = ''.join(f'<td{" class=num" if i in numeric else ""}>{_html_cell(c)}</td>' for i, c in enumerate(row))
        body.append(f'<tr{attr}>{cells}</tr>')
    return f'<table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'


def _html_inline(text):
    parts = re.split(r'(`[^`]*`)', text)
    return ''.join(f'<code>{html.escape(p[1:-1])}</code>' if p.startswith('`') and p.endswith('`') and len(p) > 1
                   else html.escape(p) for p in parts)


def _short(text, limit=16):
    text = ' '.join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


LANE, LANE_IN = 8, 12   # orthogonal routing: lanes 8px apart, the first 12px off the box side


def _corner(x1, y1, x2, y2, x3, y3):
    """`L` to a corner and round it (radius 8, less on short legs): the path is right-angled, never a curve."""
    r = min(8, (abs(x2 - x1) + abs(y2 - y1)) / 2, (abs(x3 - x2) + abs(y3 - y2)) / 2)
    def toward(ax, ay, bx, by, d):
        return (ax + (d if bx > ax else -d if bx < ax else 0), ay + (d if by > ay else -d if by < ay else 0))
    sx, sy = toward(x2, y2, x1, y1, r)
    ex, ey = toward(x2, y2, x3, y3, r)
    return f'L{sx:g} {sy:g} Q{x2:g} {y2:g} {ex:g} {ey:g}'


def _elbow(sx, sy, lane_x, ey, ex):
    """Level out of a side, a vertical run at `lane_x`, level into the target side."""
    if abs(ey - sy) < 0.5:
        return f'M{sx:g} {sy:g} H{ex:g}'
    return (f'M{sx:g} {sy:g} ' + _corner(sx, sy, lane_x, sy, lane_x, ey) + ' '
            + _corner(lane_x, sy, lane_x, ey, ex, ey) + f' L{ex:g} {ey:g}')


def _edge_paths(edges, pos):
    """{edgeId: d} with right-angled connectors. An Edge between columns runs level from the facing side of its
    source, down or up in the gap just before its target, then level into the target; an Edge inside one column
    leaves and returns on the right side. Edges sharing a gap get their own lane (8px apart, by target then source
    height) so vertical runs do not stack."""
    groups = {}
    for e in edges:
        a, b = pos[e['from']], pos[e['to']]
        if a['x'] == b['x']:
            key = ('same', a['x'])
        else:
            key = ('in', b['x'], 1 if b['x'] > a['x'] else -1)
        groups.setdefault(key, []).append(e)
    lanes = {}
    for key, items in groups.items():
        items.sort(key=lambda e: (pos[e['to']]['y'], pos[e['from']]['y'], e['id']))
        width = 11 if key[0] == 'in' else 5
        for k, e in enumerate(items):
            lanes[e['id']] = k % width
    paths = {}
    for e in edges:
        a, b = pos[e['from']], pos[e['to']]
        lane = lanes[e['id']]
        if a['x'] == b['x']:
            side = a['x'] + BOX_W / 2
            paths[e['id']] = _elbow(side, a['y'], side + LANE_IN + lane * LANE, b['y'], side)
            continue
        sign = 1 if b['x'] > a['x'] else -1
        sx, ex = a['x'] + sign * BOX_W / 2, b['x'] - sign * BOX_W / 2
        paths[e['id']] = _elbow(sx, a['y'], ex - sign * (LANE_IN + lane * LANE), b['y'], ex)
    return paths


def _svg_frame(width, height, min_x, min_y, body, label, hatch=False):
    return (f'<figure class="dg"><svg role="img" aria-label="{html.escape(label)}" xmlns="http://www.w3.org/2000/svg" '
            f'viewBox="{min_x:g} {min_y:g} {width:g} {height:g}" width="100%" preserveAspectRatio="xMidYMin meet">'
            '<defs>'
            '<marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto-start-reverse">'
            '<path class="mk" d="M0 0L10 5L0 10z"/></marker>'
            '<marker id="ai" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto-start-reverse">'
            '<path class="mk impl" d="M0 0L10 5L0 10z"/></marker>'
            + ('<pattern id="est" width="6" height="6" patternUnits="userSpaceOnUse"><path class="estimate-hatch" d="M0 6L6 0"/></pattern>' if hatch else '')
            + '</defs>' + body + '</svg></figure>')


def _svg_full(nodes, edges, placed, names, t):
    pos = placed['positions']
    xs = [p['x'] for p in pos.values()] or [0]
    ys = [p['y'] for p in pos.values()] or [0]
    min_x, max_x = min(xs) - BOX_W / 2 - 16, max(xs) + BOX_W / 2 + 60
    min_y, max_y = min(ys) - BOX_H / 2 - 44, max(ys) + BOX_H / 2 + 20
    parts = []
    for band in placed['bands']:
        x = band['x'] - BOX_W / 2 - 8
        width = band['width'] + BOX_W + 16
        parts.append(f'<rect class="band" x="{x:g}" y="{min_y + 8:g}" width="{width:g}" height="{max_y - min_y - 16:g}" rx="6"/>'
                     f'<text class="bl" x="{band["x"] + band["width"] / 2:g}" y="{min_y + 26:g}">'
                     f'{html.escape(_layer_label(band["layer"], names, t) if band["layer"] != "other" else t["other"])}</text>')
    drawn = [e for e in sorted(edges, key=lambda e: e['id']) if e['from'] in pos and e['to'] in pos]
    paths = _edge_paths(drawn, pos)
    for e in drawn:
        marker = '' if e['type'] == 'related_to' else f' marker-end="url(#{"ai" if e["type"] == "implements" else "ar"})"'
        parts.append(f'<path class="e {e["type"]} {e["status"]}" d="{paths[e["id"]]}"{marker}>'
                     f'<title>{html.escape(e["type"])} · {html.escape(e["status"])}</title></path>')
    for n in sorted(nodes, key=lambda n: n['id']):
        p = pos[n['id']]
        layer = n['layer'] if n['layer'] in LAYERS else 'other'
        x, y = p['x'] - BOX_W / 2, p['y'] - BOX_H / 2
        estimate_class = ' estimate' if standing(n) == 'estimate' else ''
        parts.append(f'<a href="#node-{n["id"]}" class="n {layer} {n["lifecycle"]}{estimate_class}"><title>{html.escape(n["key"] + " " + n["title"])}</title>'
                     f'<rect x="{x:g}" y="{y:g}" width="{BOX_W}" height="{BOX_H}" rx="6"/>'
                     f'<text class="k" x="{x + 10:g}" y="{y + 18:g}">{html.escape(n["key"])}</text>'
                     f'<text x="{x + 10:g}" y="{y + 35:g}">{html.escape(_short(n["title"]))}</text></a>')
    return _svg_frame(max_x - min_x, max_y - min_y, min_x, min_y, ''.join(parts),
                      t['svgFull'].format(nodes=len(nodes), edges=len(edges)), hatch=any(standing(n) == 'estimate' for n in nodes))


def _levels(spans):
    """Lane per (lo, hi) span: shorter spans nearer the row, a span one lane further out than any it overlaps."""
    placed, out = [], {}
    for index, (lo, hi) in sorted(enumerate(spans), key=lambda item: (item[1][1] - item[1][0], item[1][0])):
        k = 0
        while k < len(placed) and any(lo <= h and l <= hi for l, h in placed[k]):
            k += 1
        if k == len(placed):
            placed.append([])
        placed[k].append((lo, hi))
        out[index] = k
    return out, len(placed)


def _svg_summary(data, names, t):
    """The layers in one row and the confirmed relations between them as right-angled connectors: a layer that rests
    on one to its left above the row, the other way below it. Line width and the label give the relation count."""
    present = [l for l in data['layers'] if l['layer'] in LAYERS or l['count']]
    width, height, gap = 124, 56, 44
    index = {l['layer']: i for i, l in enumerate(present)}
    flows = [f for f in data['layerFlows'] if f['from'] in index and f['to'] in index and f['from'] != f['to']]
    top = max((f['confirmed'] for f in flows), default=1) or 1
    above = [f for f in flows if index[f['from']] > index[f['to']]]
    below = [f for f in flows if index[f['from']] < index[f['to']]]
    x_of = {layer: i * (width + gap) for layer, i in index.items()}
    ends = {}
    for side, group in (('up', above), ('down', below)):
        for f in group:
            for layer, role in ((f['from'], 'out'), (f['to'], 'in')):
                other = f['to'] if role == 'out' else f['from']
                ends.setdefault((layer, side), []).append((index[other] - index[layer], f['from'], f['to'], role))
    attach = {}
    for (layer, side), items in ends.items():  # ends ordered by where the other layer is, so connectors do not cross
        items.sort()
        for k, item in enumerate(items):
            attach[(item[1], item[2], item[3])] = x_of[layer] + width * (k + 1) / (len(items) + 1)
    parts, labels = [], []
    extent = {}
    for side, group in (('up', above), ('down', below)):
        lanes, count = _levels([tuple(sorted((index[f['from']], index[f['to']]))) for f in group])
        extent[side] = count
        for k, f in enumerate(group):
            sign = -1 if side == 'up' else 1
            edge_y = sign * height / 2
            lane_y = edge_y + sign * (24 + lanes[k] * 24)
            sx, ex = attach[(f['from'], f['to'], 'out')], attach[(f['from'], f['to'], 'in')]
            stroke = 1.25 + 2.75 * f['confirmed'] / top
            d = (f'M{sx:g} {edge_y:g} ' + _corner(sx, edge_y, sx, lane_y, ex, lane_y) + ' '
                 + _corner(sx, lane_y, ex, lane_y, ex, edge_y) + f' L{ex:g} {edge_y:g}')
            parts.append(f'<path class="e depends_on confirmed" style="stroke-width:{stroke:.2f}" d="{d}" marker-end="url(#ar)">'
                         f'<title>{f["from"]} → {f["to"]}: confirmed {f["confirmed"]}</title></path>')
            text = str(f['confirmed'])
            mid = (sx + ex) / 2
            labels.append(f'<g class="cnt"><rect x="{mid - 4 - 3.5 * len(text):g}" y="{lane_y - 8:g}" width="{8 + 7 * len(text):g}" '
                          f'height="16" rx="2"/><text x="{mid:g}" y="{lane_y + 4:g}">{text}</text></g>')
    for l in present:
        x = x_of[l['layer']]
        parts.append(f'<g class="n {l["layer"] if l["layer"] in LAYERS else "other"} review"><rect x="{x:g}" y="{-height / 2:g}" '
                     f'width="{width}" height="{height}" rx="6"/>'
                     f'<text class="nm" x="{x + 12:g}" y="{-5:g}">{html.escape(_layer_label(l["layer"], names, t))}</text>'
                     f'<text class="s" x="{x + 12:g}" y="{15:g}">Node {l["count"]}</text></g>')
    up, down = 24 + extent.get('up', 0) * 24 + 8, 24 + extent.get('down', 0) * 24 + 8
    span = (len(present) - 1) * (width + gap) + width
    return _svg_frame(span + 40, height + up + down, -20, -height / 2 - up, ''.join(parts) + ''.join(labels),
                      t['svgSummary'].format(n=len(present)))


REPORT_STYLE = (
    'table{width:100%;border-collapse:collapse;font-size:.9rem;margin:.5rem 0 1rem}'
    'th,td{text-align:left;padding:.35rem .5rem;border-bottom:1px solid var(--line);vertical-align:top}'
    'th{color:var(--fg-2);font-weight:600}td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}'
    'tr:target{background:var(--accent-soft)}.note{font-size:.85rem;color:var(--fg-2)}'
    '.dg{margin:1rem 0;overflow-x:auto}.dg svg{min-width:40rem;font-family:inherit}'
    '.dg .band{fill:var(--surface-2);stroke:var(--line)}.dg .bl{font-size:12px;font-weight:600;fill:var(--fg-2);text-anchor:middle}'
    '.dg .n rect{stroke-width:1}.dg .n text{font-size:11.5px;fill:var(--fg)}.dg .n .k{font-weight:600;font-family:ui-monospace,monospace}'
    '.dg .n .nm{font-size:12.5px;font-weight:600}.dg .n .s{font-family:ui-monospace,monospace;fill:var(--fg-2)}'
    '.dg .n.estimate rect{stroke-dasharray:2 2;fill:url(#est)}.dg .estimate-hatch{stroke:currentColor;stroke-width:1}'
                '.dg .n.draft rect{stroke-dasharray:4 3}.dg .n.approved rect{stroke-width:2.5}'
    '.dg .n.deprecated rect{stroke:var(--fg-3);fill:var(--surface-2)}.dg .n.deprecated{opacity:.55}'
    + ''.join(f'.dg .n.{l} rect{{fill:var(--layer-{l[1]}-soft);stroke:var(--layer-{l[1]})}}' for l in LAYERS) +
    '.dg .n.other rect{fill:var(--surface-2);stroke:var(--fg-3)}'
    '.dg .e{fill:none;stroke:var(--fg-3);stroke-opacity:.55;stroke-width:1;stroke-linejoin:round}'
    '.dg .e.implements{stroke:var(--accent);stroke-opacity:.8}'
    '.dg .e.constrained_by{stroke-dasharray:6 4}.dg .e.suggested{stroke-dasharray:2 3}.dg .e.rejected{opacity:.3}'
    '.dg .mk{fill:var(--fg-3)}.dg .mk.impl{fill:var(--accent)}'
    '.dg .cnt rect{fill:var(--bg);stroke:var(--line)}.dg .cnt text{font-size:11px;font-family:ui-monospace,monospace;'
    'fill:var(--fg-2);text-anchor:middle;font-variant-numeric:tabular-nums}'
    '.legend{display:flex;flex-wrap:wrap;gap:.4rem 1rem;font-size:.8rem;color:var(--fg-2);padding:0;list-style:none}'
    # The cover's iridescent rule (holo stops); a plain holo-b rule where border-image is dropped.
    'header{padding-bottom:1.25rem;margin-bottom:2rem;border-bottom:3px solid var(--holo-b);'
    'border-image:linear-gradient(90deg,var(--holo-a),var(--holo-b) 50%,var(--holo-c)) 1}'
    '@media (forced-colors:active){header{border-image:none;border-bottom-color:CanvasText}}'
    '@media print{.dg{overflow:visible}.dg svg{min-width:0}}'
)


def _html_document(data, sections, diagram, generated_at, source_hash, t, lang):
    title = t['title'].format(project=data['project']['name'])
    generated = t['generated'].format(at=html.escape(generated_at), hash=f'<code>{data["snapshotHash"]}</code>')
    body = [f'<header><p class="eyebrow">{html.escape(t["eyebrow"])}</p>', f'<h1>{html.escape(title)}</h1>',
            f'<p class="meta">{generated}</p>',
            f'<p class="notice">{html.escape(t[_notice(data)])}</p><p class="meta">Source: <code>{source_hash}</code></p></header>']
    for number, (heading, blocks) in enumerate(sections, 1):
        body.append(f'<section id="s{number}"><h2>{number}. {html.escape(heading)}</h2>')
        for block in blocks:
            kind = block[0]
            if kind == 'diagram':
                body.append(diagram)
            elif kind == 'h3':
                body.append(f'<h3>{html.escape(block[1])}</h3>')
            elif kind == 'p':
                body.append(f'<p>{_html_inline(block[1])}</p>')
            elif kind == 'note':
                body.append(f'<p class="note">{html.escape(block[1])}</p>')
            elif kind == 'kv':
                body.append(_html_table([t['item'], t['value']], [[label, value] for label, value in block[1]], t['none']))
            elif kind == 'table':
                body.append(_html_table(block[1], block[2], t['none'], tuple(block[3])))
            elif kind == 'anchors':
                body.append(_html_table(block[1], [cells for _, cells in block[2]], t['none'], (4,),
                                        [nid for nid, _ in block[2]]))
            elif kind == 'list':
                items = ''.join(f'<li>{_html_cell(item)}</li>' for item in block[1])
                body.append(f'<ul>{items}</ul>' if block[1] else f'<p>{html.escape(t["none"])}</p>')
        body.append('</section>')
    return html_page(title, '\n'.join(body), lang=lang, style=REPORT_STYLE)


def parse_options(kind, options):
    """Checked (collect options, requested diagram mode, language) for one report kind."""
    if kind not in KINDS:
        raise ValueError(f'unknown report kind: {kind} (supported: {", ".join(KINDS)})')
    options = dict(options or {})
    diagram_mode = options.pop('diagram', 'auto')
    if diagram_mode not in DIAGRAMS:
        raise ValueError('diagram must be auto, full, summary or none')
    lang = options.pop('lang', 'en')
    if lang not in LANGUAGES:
        raise ValueError(f'lang must be one of: {", ".join(LANGUAGES)}')
    unknown = set(options) - {'topImpact', 'recentChanges', 'drift'}
    if unknown:
        raise ValueError(f'unknown report options: {", ".join(sorted(unknown))}')
    opts = report_options(options.get('topImpact'), options.get('recentChanges'), options.get('drift'))
    return opts, diagram_mode, lang


def _hashed(data):
    """`data` as the sourceHash reads it: an open-items category that is `off` (`coverage` outside a managed
    project) is left out with its count, as the document leaves it out. A project without
    `implementation.managed` so keeps the sourceHash its saved reports carry."""
    found = data.get('openItems') or {}
    off = [name for name, value in found.get('categories', {}).items() if value['status'] == 'off']
    if not off:
        return data
    return {**data, 'openItems': {**found, **{part: {name: value for name, value in found[part].items()
                                                     if name not in off} for part in ('categories', 'counts')}}}


def report_identity(kind, opts, diagram_mode, data, edges, lang='en'):
    """(sourceHash, resolved diagram mode, nodes, layout) from collected figures, without rendering.

    The GUI uses this to tell whether a saved report is behind the model at the cost of the
    overview it already caches, instead of rendering the whole document again. The hash reads `_hashed(data)`.
    """
    nodes = [n for layer in data['layers'] for n in layer['nodes']]
    placed = layout(nodes, sorted(edges, key=lambda e: e['id']))
    mode = _diagram_mode(diagram_mode, data, placed)
    source_hash = document_hash({'report': kind, 'options': {**opts, 'diagram': mode, 'lang': lang},
                                 'data': _hashed(data)})
    return source_hash, mode, nodes, placed


def render_report(project, kind='design-status', format='markdown', options=None, *, generated_at=None):
    """Render one design-status report. `options`: topImpact, recentChanges, drift, diagram, lang (en|ko)."""
    opts, diagram_mode, lang = parse_options(kind, options)
    t = TEXT[lang]
    if format not in FORMATS:
        raise ValueError('format must be markdown or html')
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        data = collect(root, snapshot, opts, with_open_items=True)
    names = layer_names(lang)
    query = ModelQuery.from_snapshot(snapshot)
    edges = sorted(query.edges.values(), key=lambda e: e['id'])
    source_hash, mode, nodes, placed = report_identity(kind, opts, diagram_mode, data, edges, lang)
    generated_at = generated_at or _timestamp()
    sections = _sections(data, names, t, query)
    if format == 'markdown':
        diagram = ([t['diagramNone'], ''] if mode == 'none' else
                   [plain_text(_diagram_caption(data, mode, t)), ''] + _mermaid(data, nodes, edges, names, mode, t) +
                   [_md_inline(t['mermaidLegend']), ''])
        content = _markdown_document(data, sections, diagram, generated_at, source_hash, t)
    else:
        figure = ('' if mode == 'none' else
                  _svg_full(nodes, edges, placed, names, t) if mode == 'full' else _svg_summary(data, names, t))
        diagram = (f'<p>{html.escape(t["diagramNone"])}</p>' if mode == 'none' else
                   f'<p class="note">{html.escape(_diagram_caption(data, mode, t))}</p>{figure}'
                   f'<p class="note">{html.escape(t["legend"])}</p>'
                   + (f'<p class="note">{html.escape(t["legendEstimate"])}</p>' if mode == 'full' and any(standing(n) == 'estimate' for n in nodes) else ''))
        content = _html_document(data, sections, diagram, generated_at, source_hash, t, lang)
    return {'kind': 'design_report', 'report': kind, 'format': format, 'generatedAt': generated_at,
            'snapshotHash': data['snapshotHash'], 'sourceHash': source_hash,
            'options': {**opts, 'diagram': mode, 'lang': lang},
            'validation': {'structural': data['validation']['status'], 'semantic': 'unverified',
                           'implementation': 'unverified'},
            'warnings': data['warnings'], 'content': content}


def _diagram_caption(data, mode, t):
    counts = data['counts']
    if mode == 'summary':
        return t['captionSummary'].format(n=counts['nodes'])
    return t['captionFull'].format(nodes=counts['nodes'], edges=counts['edges'])
