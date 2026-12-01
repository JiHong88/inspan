"""Declared units checked against registered file text, unit candidates and import links.

Core-side use of `source_scan` (code) and `text_scan` (SQL, CSS, config keys, shell): reads one
registered file with the observation checks, then asks the scan whether each declared `test`/`symbol`
unit still appears, which
exported names and test cases are not declared, and which files import a given file (relative
imports, tsconfig/jsconfig `paths` aliases, Java packages under their source roots).
Everything here is a reading aid. A found unit is text, not a passing test; a missing one
is a renamed or deleted name, not a verdict on the design; an importer is a file to look
at, not a registered link.
"""
from collections import Counter
from difflib import SequenceMatcher
import re

from ..core.file_fingerprint import FingerprintError, read_application_file
from .source_scan import (MAX_CONFIG_BYTES, MAX_SOURCE_BYTES, ImportContext, language_of, resolve_import,
                          scan_source, case_texts, undeclared_units, unit_presence)
from .text_scan import scan_text, text_language_of

CANDIDATE_LIMIT = 50
UNIT_NOTE = ('Units are checked by a built-in text scan of Python, JavaScript/TypeScript and Java files, and of SQL, '
             'CSS, config and shell files for symbol units: found means the name appears as a definition or test case, '
             'not that it is correct.')


def scan_artifact(application_root, path):
    """`(scan, state)`: state is scanned, unsupported (extension) or unreadable (with the error code).

    A real `.env` is unsupported and never read; `.env.example` and the like are read for key names only.
    """
    return _scan_artifact(application_root, path)[:2]


def _scan_artifact(application_root, path):
    """scan_artifact plus the bytes it read (None when none were)."""
    reader = scan_source if language_of(path) else scan_text if text_language_of(path) else None
    if reader is None:
        return None, {'state': 'unsupported'}, None
    try:
        data = read_application_file(application_root, path, max_bytes=MAX_SOURCE_BYTES)
    except FingerprintError as exc:
        return None, {'state': 'unreadable', 'error': exc.code}, None
    return reader(path, data), {'state': 'scanned'}, data


def check_artifact_units(application_root, artifact, base=None):
    """Presence of each declared unit plus candidates for one Artifact.

    `base` (implementation_check: the file at the scope's base commit) is a function of the Artifact path that
    returns `(path then, bytes)` or None. Given, a missing `test` unit whose test was renamed (renamed_test_units)
    carries `renamedTo` {name, line, why[, similarity]}; one with several possible new tests carries
    `renameCandidates` [{name, line}] instead."""
    scan, status, data = _scan_artifact(application_root, artifact['path'])
    units = artifact.get('units', [])
    presence = unit_presence(units, scan)
    candidates = undeclared_units(units, scan) if scan else []
    if base is not None and scan is not None and any(
            entry['kind'] == 'test' and entry['state'] == 'missing' for entry in presence):
        before = base(artifact['path'])
        if before is not None:
            old_path, old_data = before
            old_scan = scan_source(old_path, old_data) if language_of(old_path) else None
            if old_scan is not None:
                found, possible = renamed_test_units(units, presence, _with_bodies(artifact['path'], data, scan),
                                                     _with_bodies(old_path, old_data, old_scan))
                for entry in presence:
                    if entry['unitId'] in found:
                        entry['renamedTo'] = found[entry['unitId']]
                    elif possible.get(entry['unitId']):
                        entry['renameCandidates'] = possible[entry['unitId']]
    return {'artifactId': artifact['id'], 'path': artifact['path'], 'scan': status, 'units': presence,
            'candidates': candidates[:CANDIDATE_LIMIT], 'moreCandidates': max(0, len(candidates) - CANDIDATE_LIMIT)}


def _with_bodies(path, data, scan):
    """The test cases of `scan` as [{names, name, line, text}]: `text` is the body text (source_scan.case_texts)."""
    texts = case_texts(path, data) or []
    if len(texts) != len(scan['tests']):
        texts = [None] * len(scan['tests'])  # never paired by body when the two readings disagree
    return [{'names': _names(test), 'name': test['name'], 'line': test['line'], 'text': text}
            for test, text in zip(scan['tests'], texts)]


def _names(test):
    return {test['name'], test.get('title', test['name'])} | ({test['displayName']} if test.get('displayName') else set())


SIMILAR_BODY = 0.8  # similar_body: the token similarity a renamed test's changed body keeps at least
POSITION_FLOOR = 0.5  # same_position: the token similarity a test at the same position keeps at least
SIMILARITY_TOKENS = 4000  # a body longer than this (tokens) is not compared
RATIO_TOKENS = 400  # bodies longer than this (tokens) are compared by their token counts alone (quick_ratio)
RATIO_LIMIT = 400  # difflib ratios one renamed_test_units call computes; past it, token counts alone
_TOKEN = re.compile(r'\w+|[^\w\s]')
_NAME_WORD = re.compile(r'[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+|[^\W\d_A-Za-z]+')
STEM = 2  # letters a word of a script other than ASCII (Hangul, Kana, Han, ...) and its match share at least
_NAME_STOP = frozenset({'test', 'tests', 'it', 'should', 'the', 'and', 'for', 'with', 'when', 'that', 'can', 'are',
                        'does', 'not'})


def body_similarity(first, second, exact=True):
    """How alike two body texts (case_texts) are, 0 to 1: difflib's ratio over their tokens (words, and each other
    character that is not a space), 2*matches/(len a + len b). 0 when either is unknown or over SIMILARITY_TOKENS
    tokens. The ratio is computed only when both bodies are at most RATIO_TOKENS tokens, `exact` is true and the
    token counts alone (quick_ratio, an upper bound) reach POSITION_FLOOR; otherwise the token-count similarity is
    the answer (difflib's ratio is roughly cubic on long repetitive bodies)."""
    if first is None or second is None:
        return 0.0
    a, b = _TOKEN.findall(first), _TOKEN.findall(second)
    if len(a) > SIMILARITY_TOKENS or len(b) > SIMILARITY_TOKENS:
        return 0.0
    if not a and not b:
        return 1.0
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    bound = matcher.quick_ratio()
    if not exact or bound < POSITION_FLOOR or len(a) > RATIO_TOKENS or len(b) > RATIO_TOKENS:
        return bound
    return matcher.ratio()


DIFF_CONTEXT = 4  # words of unchanged body kept on each side of a change in bodyDiff
DIFF_HUNKS = 8  # changes bodyDiff shows; the rest are counted in one last line
DIFF_CHARS = 240  # one bodyDiff line, cut with …


def body_diff(first, second):
    """How a renamed test's body changed, as a few short lines: the two body texts (case_texts: whitespace made one
    space) compared word by word, each change with DIFF_CONTEXT words around it, `[-removed-]` and `{+added+}`; at
    most DIFF_HUNKS lines of DIFF_CHARS, then `… N more changes`. [] when either text is unknown."""
    if first is None or second is None:
        return []
    a, b = first.split(' '), second.split(' ')
    groups = list(SequenceMatcher(None, a, b, autojunk=False).get_grouped_opcodes(DIFF_CONTEXT))
    lines = []
    for group in groups[:DIFF_HUNKS]:
        parts = []
        for tag, i1, i2, j1, j2 in group:
            if tag == 'equal':
                parts.append(' '.join(a[i1:i2]))
                continue
            if i2 > i1:
                parts.append(f"[-{' '.join(a[i1:i2])}-]")
            if j2 > j1:
                parts.append(f"{{+{' '.join(b[j1:j2])}+}}")
        line = ' '.join(part for part in parts if part)
        lines.append(line if len(line) <= DIFF_CHARS else line[:DIFF_CHARS - 1] + '…')
    if len(groups) > DIFF_HUNKS:
        lines.append(f'… {len(groups) - DIFF_HUNKS} more changes')
    return lines


def _name_words(name):
    """The words of a test's own title (after the last ` > ` or `.`), lower case, without filler words: ASCII words
    and numbers longer than 2 characters, and runs of other letters (Hangul, Kana, Han, accented) of at least STEM."""
    title = re.split(r' > |\.', name)[-1]
    return {word.lower() for word in _NAME_WORD.findall(title)
            if len(word) > 2 or (len(word) >= STEM and not word.isascii())} - _NAME_STOP


def _same_word(first, second):
    """Whether two title words are one word: an ASCII word or its stem (add, adds); a word of another script by its
    first STEM letters (정규화한다, 정규화해), as its endings carry the grammar."""
    if first.isascii() and second.isascii():
        return first.startswith(second) or second.startswith(first)
    return not first.isascii() and not second.isascii() and first[:STEM] == second[:STEM]


def renamed_test_units(units, presence, now, before):
    """({unit ID: {name, line, why[, similarity]}}, {unit ID: [{name, line}]}) for the declared `test` units missing
    from the current text (`now`) whose test the earlier text (`before`, from the base commit) holds once: the new
    test each was renamed to, and the possible new tests of one that stays missing. `now`/`before` are _with_bodies
    lists. A new test is one of `now` that no declared unit names and whose name `before` does not hold; one whose
    body is the unique body of another gone test of `before` (declared or not) is that test's rename and pairs with
    no other. `why`, tried in this order:

    - `same_body`: its body text is the old test's, and that text is held by one test in each text (any test no
      declared unit names);
    - `same_position`: the anchors are the tests whose names each text holds once, kept in the order of both. Between
      the same two anchors, the tests gone from `before` and the new tests of `now` are aligned in order (_align:
      the pairs at least POSITION_FLOOR alike, body_similarity, with the largest total). It loses to another
      unpaired new test of that stretch at least as alike, or of the file at least as alike and at least
      SIMILAR_BODY (a copy: which one it became is open);
    - `similar_body`: the one new test of the file, not taken by a rule above, at least SIMILAR_BODY alike and more
      alike to this test than to any other gone test.

    A pair whose body changed is a rename only when the two titles share a word (_name_words) that fewer than half of
    the earlier titles hold: a deleted test and an unrelated new one in its place share boilerplate, not a title. It
    carries `similarity` rounded to 2 places. Two units that would take one test take none. A unit with no rename
    gets its possible new tests: the unpaired new tests of its stretch, its changed-body pair, and those at least
    SIMILAR_BODY alike."""
    declared = {unit['name'] for unit in units if unit['kind'] == 'test'}
    counts_now, counts_before = Counter(t['text'] for t in now), Counter(t['text'] for t in before)
    fresh = [i for i, test in enumerate(now) if not test['names'] & declared]
    names_before, names_now = [t['name'] for t in before], [t['name'] for t in now]
    old_names, now_set = set(names_before), set(names_now)
    new = [i for i in fresh if now[i]['name'] not in old_names]
    once_before, once_now = Counter(names_before), Counter(names_now)
    where_now = {name: at for at, name in enumerate(names_now)}
    anchors, last = [], -1  # (index before, index now) of the tests kept in both, in the order of both
    for at, name in enumerate(names_before):
        if once_before[name] == 1 and once_now.get(name) == 1 and where_now[name] > last:
            last = where_now[name]
            anchors.append((at, last))
    titles = [_name_words(name) for name in names_before]
    common = Counter(word for words in titles for word in words)

    stems = {}

    def held(word):
        """The earlier titles that hold `word`; a word of another script counts every title with a word it is
        (_same_word), so a stem most titles share is never uncommon."""
        if word.isascii():
            return common[word]
        if word[:STEM] not in stems:
            stems[word[:STEM]] = sum(any(_same_word(word, other) for other in words) for words in titles)
        return stems[word[:STEM]]
    alike, budget, named = {}, [RATIO_LIMIT], {}

    def similarity(old, index):
        if (old, index) not in alike:
            exact = budget[0] > 0
            alike[(old, index)] = body_similarity(before[old]['text'], now[index]['text'], exact)
            budget[0] -= exact
        return alike[(old, index)]

    def titled(old, index):
        """Whether `index` may be `old` renamed: the same body, or titles that share an uncommon word (or its stem:
        add, adds)."""
        if (old, index) not in named:
            words = _name_words(now[index]['name'])
            shared = {word for word in _name_words(before[old]['name'])
                      if any(_same_word(word, other) for other in words)}
            named[(old, index)] = (now[index]['text'] == before[old]['text']
                                   or any(held(word) * 2 < len(before) or len(before) < 3 for word in shared))
        return named[(old, index)]

    def titled_alike(old, index):
        """similarity for a pair that may be a rename (titled), else 0: what the stretches are aligned by."""
        return similarity(old, index) if titled(old, index) else 0.0

    def target(index, why, old):
        shown = {'name': now[index]['name'], 'line': now[index]['line'], 'why': why}
        if now[index]['text'] != before[old]['text']:
            shown['similarity'] = round(similarity(old, index), 2)
            shown['bodyDiff'] = body_diff(before[old]['text'], now[index]['text'])
        return index, shown

    olds = {}
    for entry in presence:
        if entry['kind'] != 'test' or entry['state'] != 'missing':
            continue
        earlier = [at for at, test in enumerate(before) if entry['name'] in test['names']]
        if len(earlier) == 1 and before[earlier[0]]['text'] is not None:
            olds[entry['unitId']] = earlier[0]
    found = {}
    for unit_id, old in olds.items():
        body = before[old]['text']
        same = [i for i in fresh if now[i]['text'] == body]
        if counts_before[body] == 1 and counts_now[body] == 1 and len(same) == 1:
            found[unit_id] = target(same[0], 'same_body', old)
    used = {index for index, _ in found.values()}
    matched = {olds[unit_id] for unit_id in found}
    gone = [at for at in range(len(before)) if names_before[at] not in now_set and at not in matched]
    # A new test with the unique body of a gone test no unit lost is that test's rename, not a candidate for others.
    body_now = {now[i]['text']: i for i in new if now[i]['text'] is not None and counts_now[now[i]['text']] == 1}
    elsewhere = {at: body_now[before[at]['text']] for at in gone if at not in olds.values()
                 and counts_before[before[at]['text']] == 1 and before[at]['text'] in body_now}
    used |= set(elsewhere.values())
    gone = [at for at in gone if at not in elsewhere]
    stretches, spans = {}, {}
    for unit_id, old in olds.items():
        if unit_id in found:
            continue
        low = max(((b, n) for b, n in anchors if b < old), default=(-1, -1))
        high = min(((b, n) for b, n in anchors if b > old), default=(len(before), len(now)))
        spans[unit_id] = (low, high)
        if (low, high) not in stretches:
            between = [at for at in gone if low[0] < at < high[0]]
            added = [i for i in range(low[1] + 1, high[1]) if i in new and i not in used]
            stretches[(low, high)] = (added, _align(between, added, titled_alike))
    paired = used | {index for _, pairs in stretches.values() for index in pairs.values()}
    others = [at for at in gone if before[at]['text'] is not None]
    possible = {}
    for unit_id, span in spans.items():
        old = olds[unit_id]
        added, pairs = stretches[span]
        index = pairs.get(old)
        if index is not None:
            level = similarity(old, index)
            if titled(old, index) and not (
                    any(other not in paired and titled_alike(old, other) >= level for other in added)
                    or any(other not in paired and titled_alike(old, other) >= max(level, SIMILAR_BODY)
                           for other in new)):
                found[unit_id] = target(index, 'same_position', old)
                continue
        close = [i for i in new if i not in paired and similarity(old, i) >= SIMILAR_BODY]
        if index is None and len(close) == 1 and titled(old, close[0]) and not any(
                other != old and similarity(other, close[0]) > similarity(old, close[0]) for other in others):
            found[unit_id] = target(close[0], 'similar_body', old)
            continue
        possible[unit_id] = sorted({i for i in added if i not in paired or i == index} | set(close))
    taken = {}
    for unit_id, (index, _) in found.items():
        taken.setdefault(index, []).append(unit_id)
    for index, ids in taken.items():
        if len(ids) > 1:
            for unit_id in ids:
                found.pop(unit_id)
                possible[unit_id] = sorted(set(possible.get(unit_id, ())) | {index})
    return ({unit_id: shown for unit_id, (_, shown) in found.items()},
            {unit_id: [{'name': now[i]['name'], 'line': now[i]['line']} for i in indexes]
             for unit_id, indexes in possible.items() if indexes})


ALIGN_LIMIT = 2500  # gone x new tests of one stretch aligned by similarity; a larger stretch pairs in order


def _align(gone, added, similarity):
    """{gone index: added index}: the order-keeping pairing of two stretches whose pairs are at least POSITION_FLOOR
    alike with the largest total similarity (ties: the earliest pair). Over ALIGN_LIMIT pairs to weigh, the two
    stretches pair in order when they are as long, each pair still at least POSITION_FLOOR alike."""
    if not gone or not added:
        return {}
    if len(gone) * len(added) > ALIGN_LIMIT:
        if len(gone) != len(added):
            return {}
        return {old: index for old, index in zip(gone, added) if similarity(old, index) >= POSITION_FLOOR}
    rows, cols = len(gone), len(added)
    best = [[0.0] * (cols + 1) for _ in range(rows + 1)]
    for i in range(rows - 1, -1, -1):
        for j in range(cols - 1, -1, -1):
            score = max(best[i + 1][j], best[i][j + 1])
            alike = similarity(gone[i], added[j])
            if alike >= POSITION_FLOOR:
                score = max(score, alike + best[i + 1][j + 1])
            best[i][j] = score
    pairs, i, j = {}, 0, 0
    while i < rows and j < cols:
        alike = similarity(gone[i], added[j])
        if alike >= POSITION_FLOOR and abs(best[i][j] - (alike + best[i + 1][j + 1])) < 1e-9:
            pairs[gone[i]] = added[j]
            i, j = i + 1, j + 1
        elif abs(best[i][j] - best[i + 1][j]) < 1e-9:
            i += 1
        else:
            j += 1
    return pairs


def summarize_units(checks):
    """Counts over check_artifact_units results.

    `status` is `checked` unless every file was unsupported or unreadable, in which case it is
    `not_checked` with a `reason`; `scan` counts files by scan state.
    """
    states = [u['state'] for c in checks for u in c['units']]
    scan = {state: sum(c['scan']['state'] == state for c in checks) for state in ('scanned', 'unsupported', 'unreadable')}
    summary = {'status': 'checked' if scan['scanned'] or not checks else 'not_checked', 'basis': 'source_scan', 'scan': scan,
               'declared': len(states), 'found': states.count('found'), 'missing': states.count('missing'),
               'notChecked': states.count('not_checked'),
               'candidates': sum(len(c['candidates']) + c['moreCandidates'] for c in checks), 'note': UNIT_NOTE}
    if summary['status'] == 'not_checked':
        summary['reason'] = 'no registered file of a scanned type (code, SQL, CSS, config or shell) could be read'
    return summary


def unit_candidate_operations(checks, artifacts_by_id, start=1):
    """Draft `update_artifact` operations that declare the candidates; a reviewer removes what is not a unit."""
    operations = []
    for check in sorted(checks, key=lambda c: c['path']):
        if not check['candidates']:
            continue
        artifact = artifacts_by_id[check['artifactId']]
        units = [{'tempId': f'tmp:unit_{len(operations) + 1:03d}_{i:03d}', 'kind': c['kind'], 'name': c['name']}
                 for i, c in enumerate(check['candidates'], 1)]
        if artifact.get('units'):
            changes = [{'op': 'add', 'path': '/units/-', 'value': unit} for unit in units]
        else:
            changes = [{'op': 'add', 'path': '/units', 'value': units}]
        reason = 'drift report: exported names and test cases not declared as units'
        if check['moreCandidates']:
            reason += f' (first {CANDIDATE_LIMIT} of {CANDIDATE_LIMIT + check["moreCandidates"]}; the rest are not listed)'
        operations.append({'opId': f'op_drift_units_{start + len(operations):03d}', 'action': 'update_artifact',
                           'basis': 'inferred', 'reason': reason,
                           'artifactId': artifact['id'], 'expectedRevision': artifact['revision'], 'changes': changes})
    return operations


def proposal_unit_warnings(proposal, project):
    """(warnings, units checked) for the `test`/`symbol` units a Proposal declares, and the existing units its new
    bindings name, whose name the file's text does not show (unit_presence `missing`). The same check drift reports
    as `missing_unit` after apply, run before it: a typo in a unit name is caught before review. Warnings only (the
    scan is a text scan). A file that is not there yet (code written for the change), unreadable or of a type the scan
    does not read is skipped. `project` is the .inspan folder; its Artifacts give an update_artifact's file and units.
    """
    from ..core.model_store import project_access, read_snapshot  # late: a read only validate-proposal needs
    from ..core.validate import partition_snapshot
    with project_access(project, mode='read') as root:
        artifacts = partition_snapshot(read_snapshot(root)).tables['artifact']
    app = project.parent
    warnings, checked = [], 0
    for op in proposal.get('operations', []) if isinstance(proposal, dict) else []:
        if not isinstance(op, dict):
            continue
        targets = _proposal_units(op, artifacts)
        if targets is None:
            continue
        path, units = targets
        units = [unit for unit in units if unit.get('kind') in ('test', 'symbol') and isinstance(unit.get('name'), str)]
        if not units or not isinstance(path, str):
            continue
        try:
            scan, status = scan_artifact(app, path)
        except (ValueError, OSError):
            continue
        if status['state'] != 'scanned':
            continue
        for entry in unit_presence(units, scan):
            checked += entry['state'] != 'not_checked'
            if entry['state'] == 'missing':
                warnings.append(f"{op.get('opId')}: unit {entry['name']} ({entry['kind']}) is not found in {path}; "
                                'drift will report missing_unit (check the name, or declare the unit once it exists)')
    return warnings, checked


def add_unit_warnings(result, proposal, project):
    """Add proposal_unit_warnings to a check_proposal `result` (validate-proposal, `inspan change`): its warnings,
    and `checks.unitNames` (units whose name was looked up in their file). Status and errors stay as they are."""
    if result.get('errors'):
        return result
    try:
        warnings, checked = proposal_unit_warnings(proposal, project)
    except (ValueError, OSError):  # an unreadable store is the checks' own error, reported there
        return result
    result['warnings'] = result['warnings'] + warnings
    if isinstance(result.get('checks'), dict):
        result['checks']['unitNames'] = checked
    return result


def _proposal_units(op, artifacts):
    """(file path, units to check) of one create_artifact or update_artifact operation, else None. Units carry
    `id` (their tempId when new) for unit_presence; an update checks the units it adds and the units its added
    bindings name."""
    if op.get('action') == 'create_artifact' and isinstance(op.get('artifact'), dict):
        value = op['artifact']
        units = [unit for unit in value.get('units') or [] if isinstance(unit, dict)]
        return value.get('path'), [{**unit, 'id': unit.get('id') or unit.get('tempId')} for unit in units]
    if op.get('action') != 'update_artifact' or op.get('artifactId') not in artifacts:
        return None
    before = artifacts[op['artifactId']]
    path, added, named = before.get('path'), [], set()
    for change in op.get('changes') or []:
        if not isinstance(change, dict) or change.get('op') not in ('add', 'replace'):
            continue
        where, value = str(change.get('path', '')), change.get('value')
        values = value if isinstance(value, list) else [value]
        if where == '/path' and isinstance(value, str):
            path = value
        elif where.startswith('/units'):
            added += [{**unit, 'id': unit.get('id') or unit.get('tempId')} for unit in values if isinstance(unit, dict)]
        elif where.startswith('/bindings'):
            named |= {binding['unitId'] for binding in values if isinstance(binding, dict)
                      and isinstance(binding.get('unitId'), str)}
    existing = [unit for unit in before.get('units', []) if unit['id'] in named]
    return path, added + existing


def importers_of(application_root, files, targets, registered):
    """Files among `files` whose imports resolve to one of `targets` (application-relative paths).

    `registered` maps a path to its Artifact ID. Files that cannot be scanned are skipped, and so
    are the targets themselves: they are already listed as targets. Aliases come from the nearest
    tsconfig/jsconfig read from disk; Java source roots from the scanned files' packages.
    """
    exists = set(files) | set(targets)
    wanted = set(targets)
    context = ImportContext(_config_reader(application_root))
    scans = {}
    for path in sorted(exists - wanted):
        if language_of(path) is None:
            continue  # SQL, CSS, config and shell files import nothing this scan resolves
        scan = scan_artifact(application_root, path)[0]
        if scan is not None:
            scans[path] = scan
            if scan['language'] == 'java':
                context.add_java_file(path, scan.get('package'))
    related = []
    for path, scan in scans.items():
        hits = sorted({resolved for i in scan['imports']
                       for resolved in [resolve_import(path, i['spec'], scan['language'], exists.__contains__, context)]
                       if resolved in wanted and resolved != path})
        if hits:
            related.append({'path': path, 'imports': hits, 'artifactId': registered.get(path),
                            'basis': 'import', 'evidence': 'inferred'})
    return related


def _config_reader(application_root):
    """Text of a tsconfig/jsconfig (or a config it extends) under the application root, or None."""
    def read(path):
        if not path.endswith('.json'):
            return None
        try:
            return read_application_file(application_root, path, max_bytes=MAX_CONFIG_BYTES).decode('utf-8-sig', 'replace')
        except FingerprintError:
            return None
    return read
