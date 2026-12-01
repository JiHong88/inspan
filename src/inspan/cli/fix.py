"""`inspan fix`: a code-only fix (the design is already right, the code was wrong) in two calls around the session's
own test run, with no design ChangeSet.

The first call takes the files the session edited (`--file`, or the changed files Git lists). A registered file with
a confirmed binding needs nothing: the Nodes it is bound to are the fix's scope. Another file takes `--bind
PATH=[REL:]KEY` to a live Node of the implementation layers, written as one Proposal of `basis: authored` Artifact
operations with `forNodes` (Core accepts it only for a file that is new or whose bytes differ from its latest
observation). The call then observes the edited files and the test code of the fix's Nodes (a file whose bytes did not
change under a changed design is listed as `unedited` and left unobserved unless `--reason` is given; such test code of
the run is observed with TEST_CODE_REASON) and writes a token (`design/fix-<id8>.json`). The second call (`--ran EXIT -- ARGV`) checks the token's observations, records the run
with no ChangeSet (none when no test code verifies those Nodes: `not_recorded`, unverified) and reports the gate of
the fix's files apart from the project's.
"""

import hashlib
import shlex
from pathlib import Path

from ..core.apply_engine import check_documents
from ..core.artifact_observation import (REASON_LIMIT, REASON_PLACEHOLDER, carry_observations,
                                         check_observation_reason, fix_scope,
                                         implementation_layers, observation_records, record_artifact_observations)
from ..core.model_store import project_access, read_snapshot
from ..core.project import find_project
from ..code.drift import code_role, proposal_draft
from ..code.git_read import GitError
from ..code.implementation_check import changed_scope, unit_renames
from ..code.test_runs import TestRunError, observations_fresh, record_test_run, run_targets
from ..report.scope_gate import work_scope
from .apply import CHANGE_APPROVAL, OBSERVE_INCOMPLETE
from .check import draft_files
from .common import (CLIError, add_ai_decision, ai_acknowledgement, ai_decides, encode_json, in_loop_mode, load_object,
                     loop_reason_refused, node_ref, reason_words, replace_output_bytes, shown_path, test_run_arg,
                     write_output_bytes)
from ..code.outside_commits import OUTSIDE_NOTE, OUTSIDE_NOTE_AI, OUTSIDE_NOTE_LOOP, committed_outside
from .finish import (BIND_RELATIONS, SHOWN_CODES, UNSHOWN_NOTE, read_shown, remember_shown, shown_ack,
                     ai_decide_steps, ai_observation_next, approval_note, blocked_on, TEST_OUT, argv_line, utc_now,
                     default_relation, checked_text, bind_choices, changed_rule_check, conforming_changes,
                     elsewhere_note, gate_lines,
                     left_lines, next_argv, next_lines, no_test_warning, output_after, outside_items, rename_lines,
                     rename_decision, rename_operations, rename_output, run_counts,
                     run_line, scoped_gate, split_unedited, submit, test_next, unedited_files, unedited_items,
                     unedited_lines, unverified_note, carried_note)


def add_fix(commands, project):
    sub = commands.add_parser(
        "fix", parents=[project],
        help="link and observe a code-only fix (no design change), then (--ran) record your test run and the gate "
             "of the fixed files; never runs tests")
    sub.add_argument("argv", nargs="*", metavar="-- TEST_COMMAND",
                     help="with --ran, after --: the test command you ran (recorded, never run)")
    first = sub.add_argument_group("first call (before your tests)")
    first.add_argument("--why", help="the bug and its cause: the fix's reason, recorded with its binding and run")
    first.add_argument("--file", dest="files", action="append", metavar="PATH",
                       help="a file you edited for the fix (repeatable; default: the changed files Git lists)")
    first.add_argument("--bind", action="append", metavar="PATH=KEY",
                       help="bind an edited file with no confirmed binding to the implementation-layer Node (key or "
                            "ID) whose current design it now follows (REL:KEY for "
                            f"{', '.join(BIND_RELATIONS[2:])}; default verifies for test code, implements otherwise; "
                            "repeatable)")
    why = first.add_mutually_exclusive_group()
    why.add_argument("--reason", help="what you inspected: needed for files a commit made outside the session "
                                      "changed since their last check; given, it is also recorded on fixed files "
                                      "whose bytes did not change under a changed design (without it they are "
                                      "listed, not observed); refused in loop mode (LOOP_REASON_REFUSED); under AI "
                                      "decision mode it goes with --ai and --evidence")
    why.add_argument("--test-run", metavar="TR_ID",
                     help="a passed, current test run recorded after those commits that verifies a Node of each such "
                          "file: acknowledges them in place of --reason (artifact-observation record --test-run)")
    add_ai_decision(first)
    second = sub.add_argument_group("second call (after your tests)")
    second.add_argument("--ran", type=int, metavar="EXIT_CODE", help="the exit code of the test command you ran")
    second.add_argument("--output", type=Path, metavar="FILE",
                        help="the test command's output: the passed/failed/skipped of every runner summary in it "
                             "(node:test, pytest, unittest, vitest, Jest), summed")
    for count in ("passed", "failed", "skipped"):
        second.add_argument(f"--{count}", type=int, metavar="N", help="the count, when --output has no summary")
    second.add_argument("--token", type=Path, metavar="FILE",
                        help="the token the first call wrote (default: the only design/fix-*.json)")
    sub.add_argument("--format", choices=("text", "json"), default="text", help="output (default: %(default)s)")


PARSERS = {'fix': add_fix}


def _fix_id(paths):
    return hashlib.sha256('\n'.join(sorted(paths)).encode('utf-8')).hexdigest()[:8]


def _files(project, args, binds):
    """The edited files: --file and every --bind path, or the changed files Git lists (code files and registered
    ones) when --file is not given."""
    if args.files:
        return list(dict.fromkeys(draft_files(project, args.files) + list(binds)))
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        try:
            scope = changed_scope(root, query)
        except (GitError, ValueError, OSError) as exc:
            raise CLIError("INVALID_INPUT", f"name the files you edited with --file (no changed files from Git: "
                                            f"{exc})") from exc
        registered = {a['path'] for a in query.artifacts.values()}
    found = [path for path in scope['files'] if path in registered or code_role(path, frozenset())[1]]
    found = list(dict.fromkeys(found + list(binds)))
    if not found:
        raise CLIError("INVALID_INPUT", "no changed code file: name the files you edited with --file")
    return found


def _plan(project, args, files, binds, why):
    """(operations, unresolved, Node IDs of the fix, fixBindings, registered {path: Artifact}) for the edited files."""
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        try:
            renames = unit_renames(root, query, files)
        except (GitError, ValueError, OSError):
            renames = []
    eligible = fix_scope(query.nodes, query.config, query.nodes.keys())
    registered = {a['path']: a for a in query.artifacts.values()}
    operations, unresolved, nodes, fixes = [], [], [], []
    for path in files:
        artifact = registered.get(path)
        confirmed = [b for b in (artifact or {}).get('bindings', ())
                     if b.get('status') == 'confirmed' and b.get('relation') != 'deviates']
        if path not in binds:
            if confirmed:
                nodes += [b['nodeId'] for b in confirmed]
                continue
            suggested = sorted({query.nodes[b['nodeId']]['key'] for b in (artifact or {}).get('bindings', ())
                                if b.get('status') == 'suggested' and b['nodeId'] in query.nodes})
            unresolved.append({'kind': 'binding', 'path': path, 'relation': default_relation(path),
                               **({'suggested': suggested} if suggested else {}),
                               'line': f"--bind {shlex.quote(path + '=<KEY>[,<KEY>...]')}"
                                       + (f" (suggested: {', '.join(suggested)})" if suggested else '')})
            continue
        bindings = []
        for relation, key in binds[path]:
            node_id = node_ref(project, key, query)
            if node_id not in eligible:
                raise CLIError("INVALID_INPUT", f"--bind {path}={key}: no live Node of the implementation layers "
                                                f"({', '.join(implementation_layers(query.config))}); a fix binds "
                                                "code to the Node whose design it follows")
            relation = relation or default_relation(path)
            verb = {'verifies': 'verify', 'follows': 'follow', 'consumes': 'consume'}.get(relation, 'implement')
            bindings.append({'nodeId': node_id, 'relation': relation, 'status': 'confirmed',
                             'reason': f"Edited to {verb} {query.nodes[node_id]['key']} as designed (inspan fix: "
                                       f"{why})"[:500]})
            fixes.append({'path': path, 'key': query.nodes[node_id]['key']})
        nodes += [b['nodeId'] for b in confirmed] + [b['nodeId'] for b in bindings]
        for_nodes = list(dict.fromkeys(b['nodeId'] for b in bindings))
        number = len(operations) + 1
        if artifact is None:
            operations.append({'opId': f'op_fix_{number:03d}', 'action': 'create_artifact', 'basis': 'authored',
                               'forNodes': for_nodes, 'reason': f"inspan fix: {path} edited: {why}"[:500],
                               'tempId': f'tmp:fix_{number:03d}', 'artifact': {'path': path, 'bindings': bindings}})
            continue
        changes, replacing = conforming_changes(len(artifact['bindings']), artifact['bindings'], bindings)
        for item in fixes:
            if item['path'] == path and item['key'] in {query.nodes[n]['key'] for n in replacing}:
                item['replaces'] = 'deviates'
        if changes:
            operations.append({'opId': f'op_fix_{number:03d}', 'action': 'update_artifact', 'basis': 'authored',
                               'forNodes': for_nodes, 'reason': f"inspan fix: {path} edited: {why}"[:500],
                               'artifactId': artifact['id'], 'expectedRevision': artifact['revision'],
                               'changes': changes})
    # A test renamed in its file (same body, same position or similar body): its unit is renamed in the same
    # Proposal, before the observation.
    rename_operations(renames, query, operations, 'op_fix_units')
    return operations, unresolved, list(dict.fromkeys(nodes)), fixes, renames


def _observed_scope(project, files, nodes):
    """(Artifact IDs a fix observes: the edited files and the test code of its Nodes, run warning, test code IDs)."""
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        ids = {a['id'] for a in query.artifacts.values() if a['path'] in set(files)}
        try:
            tests, warning = run_targets(query, None, extra=nodes)[1], None
        except TestRunError as exc:
            tests, warning = [], no_test_warning(exc)
    return sorted(ids | set(tests)), warning, set(tests)


def _prepare(project, args, result):
    why = checked_text(args.why, '--why')
    if len(why) > REASON_LIMIT:
        raise CLIError("INVALID_INPUT", f"--why: at most {REASON_LIMIT} characters")
    decided = ai_acknowledgement(project, args)  # --ai --reason --evidence: the AI decision of this call
    if args.reason is not None:
        checked_text(args.reason, '--reason')
        check_observation_reason(args.reason)
    binds = bind_choices(project, args.bind)
    files = _files(project, args, binds)
    fix_id = _fix_id(files)
    result.update(fixId=fix_id, files=files, why=why)
    operations, unresolved, nodes, fixes, renames = _plan(project, args, files, binds, why)
    if fixes:
        result['fixBindings'] = fixes
    again = ['fix', '--why', why, *[w for path in files for w in ('--file', path)],
             *[w for bind in args.bind or () for w in ('--bind', bind)]]
    if unresolved:
        result.update(stage='needs_binding', status='needs_binding', left=unresolved)
        result['next'] = [argv_line(*again, *[w for item in unresolved for w in ('--bind', f"{item['path']}=<KEY>")],
                                project_arg=args.project)]
        result['notes'].append('nothing was written: give each edited file with no confirmed binding the Node whose '
                               'current design it follows (KEY,KEY; a live Node of the implementation layers); a '
                               'file whose design must change is a design change: write a Proposal instead')
        return result, 1
    if operations:
        if renames:
            result['unitRenames'] = rename_output(renames)
        submitted = submit(project, args, proposal_draft(f'prop_fix_{fix_id}', f'inspan fix: {why}', operations),
                           f'fix-{fix_id}-bind', True)
        result['bind'] = {k: submitted[k] for k in ('proposal', 'status', 'changeSetId')}
        if submitted['change'].get('deferredReview'):
            result.setdefault('deferred', []).append({'changeSetId': submitted['changeSetId'], 'stage': 'bind',
                                                      'reasons': submitted['change']['deferredReview']['reasons']})
        if submitted['exit'] not in (0, OBSERVE_INCOMPLETE):
            result.update(stage='bind', status=submitted['status'], change=submitted['change'],
                          next=submitted['change']['next'])
            if submitted['exit'] == CHANGE_APPROVAL:
                decide, renamed = rename_decision(ai_decide_steps(submitted['change'], args.project), renames)
                result.update(decide)
                result['notes'].append(approval_note(bool(decide), 'nothing was observed'))
                if renamed:
                    result['notes'].append(renamed)
            return result, submitted['exit']
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
    result['nodes'] = sorted(query.nodes[n]['key'] for n in nodes if n in query.nodes)
    ids, warning, tests = _observed_scope(project, files, nodes)
    if warning:
        result['notes'].append(warning)
    unedited, recorded = {}, 0
    stem = f'fix-{fix_id}'
    if args.reason is None or decided is not None:
        # A file whose bytes are its latest observation's under a changed design is listed, not observed: the fix
        # did not edit it. Test code of the run among them is observed with Core's reason (TEST_CODE_REASON). --ai
        # acknowledges only the ones an earlier output of this fix listed (shown_file).
        ids, unedited, recorded = split_unedited(project, ids, tests, f'inspan fix {fix_id}')
        if decided is not None:
            shown = read_shown(project, stem)
            ids = sorted({*ids, *(aid for aid in unedited if aid in shown)})
            unedited = {aid: value for aid, value in unedited.items() if aid not in shown}
    # An AI decision acknowledges an outside commit or an unedited file only once an output showed it (shown_ack).
    batch = (shown_ack(project, stem, ids, decided, reason=None if decided else args.reason,
                       test_run=test_run_arg(args)) if ids else None)
    counts = {'recorded': recorded, 'current': 0, 'error': 0, 'skipped': []}
    if batch is not None:
        counts.update(recorded=recorded + batch['counts']['recorded'], current=batch['counts']['current'],
                      error=batch['counts']['error'], skipped=[s['path'] for s in batch['skipped']])
    result['observations'] = counts
    errors = [item for item in (batch or {}).get('results', ()) if item['status'] == 'error']
    if errors:
        loop = in_loop_mode(project)
        result.update(stage='observe', status='needs_reason')
        with project_access(project, mode='read') as root:
            paths = {a['id']: a['path'] for a in check_documents(read_snapshot(root))[0].artifacts.values()}
        outside = [{'artifactId': item['artifactId'], 'path': paths.get(item['artifactId'], item['artifactId']),
                    'commits': item['error'].get('commits') or [], 'keys': item['error'].get('keys') or []}
                   for item in errors if item['error']['code'] == 'COMMITTED_OUTSIDE']
        result['left'] = [{'kind': 'observation', 'artifactId': item['artifactId'], 'line': item['error']['message']}
                          for item in errors if item['error']['code'] != 'COMMITTED_OUTSIDE'] + outside_items(outside)
        design_only = any(item['error']['code'] == 'DESIGN_CHANGE_UNACKNOWLEDGED' for item in errors)
        if ai_decides(project) and (outside or design_only):
            # Under AI decision mode one AI decision acknowledges them all (no impact review or test run is owed),
            # on a later call: this output shows them (shown_file).
            remember_shown(project, stem, [(item['artifactId'], item['error'].get('commits')) for item in errors
                                           if item['error']['code'] in SHOWN_CODES])
            result['next'] = ai_observation_next(again, (), args.project)
            if batch.get('unshown'):
                result['notes'].append(UNSHOWN_NOTE)
            result['notes'].append('no token was written: ' + (
                OUTSIDE_NOTE_AI if outside else
                'these files did not change under a changed design: compare each with its Node, then run the next '
                'line with what you compared and what it showed (an AI decision, listed by inspan decisions)'))
        elif outside:
            result['next'] = ([argv_line('artifact-observation', 'record', item['artifactId'], *reason_words(project),
                                         project_arg=args.project) for item in outside]
                              + [argv_line(*again, '--test-run', '<TR>', project_arg=args.project)]
                              if loop else [argv_line(*again, '--reason', REASON_PLACEHOLDER, project_arg=args.project)])
            result['notes'].append('no token was written: ' + (OUTSIDE_NOTE_LOOP if loop else OUTSIDE_NOTE))
        elif design_only:
            result['next'] = [argv_line(*again, *(('--test-run', '<TR>') if loop else ('--reason', REASON_PLACEHOLDER)),
                                        project_arg=args.project)]
            result['notes'].append('these files did not change under a changed design: look at each and say what '
                                   'you inspected with ' + ('--test-run' if loop else '--reason')
                                   + '; no token was written')
        return result, 1
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        observed = []
        for artifact_id in ids:
            records = observation_records(root, artifact_id)
            if records:
                observed.append({'artifactId': artifact_id, 'observationId': records[-1]['id']})
        fresh = observations_fresh(root, query, observed)
        unregistered = sorted(set(files) - {a['path'] for a in query.artifacts.values()})
    if not fresh or counts['skipped'] or unregistered:
        result.update(stage='observe', status='observe_failed')
        result['notes'].append('a fixed file has no current observation (missing, unregistered, unreadable, or '
                               'changed meanwhile)' + (f": {', '.join(unregistered)}" if unregistered else '')
                               + ': fix it and run this command again')
        return result, 1
    token = {'kind': 'fix_token', 'fixId': fix_id, 'why': why, 'files': files, 'nodeIds': nodes,
             'startedAt': utc_now(), 'observations': observed,
             **({'unedited': sorted(path for path, _ in unedited.values())} if unedited else {}),
             **({'bindChangeSetId': result['bind']['changeSetId']} if result.get('bind') else {})}
    path = project.parent / 'design' / f'fix-{fix_id}.json'
    path.parent.mkdir(exist_ok=True)
    (replace_output_bytes if path.exists() else write_output_bytes)(path, encode_json(token), project)
    out = shown_path(project.parent / TEST_OUT)
    result.update(stage='observed', status='observed', token=shown_path(path))
    if unedited:
        result['unedited'] = unedited_items(unedited, reason_words(project))
        if ai_decides(project):
            remember_shown(project, stem, [(aid, ()) for aid in unedited])
        result['notes'].append('files whose bytes did not change under a changed design were not observed '
                               '(unedited): they stay stale in open-items, outside this fix\'s gate')
    result['next'] = [test_next(('fix', '--token', shown_path(path)), [], out, args.project)]
    return result, 0


def _token(project, args):
    if args.token is not None:
        path = args.token
    else:
        found = sorted((project.parent / 'design').glob('fix-*.json'))
        found = [p for p in found if not p.name.endswith(('.proposal.json', '.plan.json', '.prepared.json',
                                                         '.approval.json'))]
        if len(found) != 1:
            raise CLIError("INVALID_INPUT", "name the token the first call wrote: --token design/fix-<id>.json"
                                            + (f" (found {', '.join(shown_path(p) for p in found)})" if found else
                                               ' (run inspan fix --why ... before your tests)'))
        path = found[0]
    try:
        token = load_object(path)
    except (OSError, ValueError, CLIError) as exc:
        raise CLIError("INVALID_INPUT", f"no fix token at {path}: run inspan fix --why ... before your tests") from exc
    if not isinstance(token, dict) or token.get('kind') != 'fix_token':
        raise CLIError("INVALID_INPUT", f"{path} is no fix token: run inspan fix --why ... before your tests")
    return token, Path(path)


def _record(project, args, result):
    if not args.argv:
        raise CLIError("INVALID_INPUT", "give the test command you ran after --: ... --ran $? -- node --test tests/")
    token, path = _token(project, args)
    result.update(fixId=token['fixId'], files=token['files'], why=token['why'])
    output_after(args, token, 'inspan fix')
    items, carried = carry_observations(project, token['observations'])
    if carried:
        token = {**token, 'observations': items}
        replace_output_bytes(path, encode_json(token), project)
        result.setdefault('notes', []).append(carried_note(carried))
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        if not observations_fresh(root, query, token['observations']):
            raise TestRunError('STALE_OBSERVATION', "a file changed after inspan fix observed it: run that again, then "
                                                    "your tests; old output is never attached")
        try:
            node_ids, artifact_ids = run_targets(query, None, extra=token['nodeIds'])
            why = None
        except TestRunError as exc:
            if not getattr(exc, 'no_test_code', False):
                raise
            node_ids, artifact_ids, why = [], [], str(exc)
        observed = {item['artifactId'] for item in token['observations']}
        unobserved = [query.artifacts[a]['path'] for a in artifact_ids if a not in observed and a in query.artifacts]
        if unobserved:
            raise TestRunError('STALE_OBSERVATION', f"{unobserved[0]} was not observed by inspan fix before the tests: "
                                                    "run that again, then your tests")
    if why is None:
        output = f"; output {shown_path(args.output)}" if args.output is not None else ''
        run = {'nodeIds': node_ids, 'artifactIds': artifact_ids, 'command': {'argv': list(args.argv), 'cwd': '.'},
               'startedAt': token['startedAt'], 'finishedAt': utc_now(), 'exitCode': args.ran,
               'summary': run_counts(args), 'note': f"inspan fix: {token['why']}{output}"[:4000]}
        record = record_test_run(project, run)['record']
        result['testRun'] = {'status': 'recorded', 'id': record['id'], 'outcome': record['outcome'],
                             'summary': record['request']['summary'], 'nodeIds': record['request']['nodeIds']}
        ran_ok = record['outcome'] == 'passed'
        if not ran_ok:
            result['notes'].append(f"the run is recorded as {record['outcome']}: fix the code and run both calls again")
    else:
        result['testRun'] = {'status': 'not_recorded', 'why': why, 'exitCode': args.ran}
        result['notes'].append(unverified_note(project, token['nodeIds']))
        ran_ok = args.ran == 0
        if not ran_ok:
            result['notes'].append(f"the tests exited {args.ran}: fix the code and run both calls again")
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
    # A file the first call listed as unedited stays outside the gate only while it still is: one edited since then
    # has bytes nobody observed, so it is back in the gate (as finish_scope recomputes it).
    listed = {a['id']: a['path'] for a in query.artifacts.values() if a['path'] in set(token.get('unedited', ()))}
    quiet = {path for path, _ in unedited_files(project, sorted(listed)).values()}
    files = set(token['files']) - quiet
    scope = work_scope([token.get('bindChangeSetId')],
                       [a['id'] for a in query.artifacts.values() if a['path'] in files], files)
    result.update(scoped_gate(project, args, scope, lambda *_: None))
    if 'lag' in result['scopeGate']['failed']:
        result['notes'].append(LAG_NOTE)
    if 'docs' in result['scopeGate']['failed']:
        result['notes'].append(DOCS_NOTE)
    if quiet:
        result['unedited'] = [{'kind': 'unedited_under_changed_design', 'path': path,
                               'line': f"{path} did not change under a changed design: not observed by this fix"}
                              for path in sorted(quiet)]
    done = (result['scopeGate']['status'] == 'passed' and not any(item['owner'] == 'ai' for item in result['left'])
            and ran_ok)
    result.update(stage='recorded', status='done' if done else 'open')
    if done:
        result['ruleCheck'] = changed_rule_check(project)
    note = elsewhere_note(result)
    if note:
        result['notes'].append(note)
    result['ranOk'] = ran_ok
    return result, 0 if done else 1


# The note of a fix whose scope gate fails on `lag`: the fix kept the design, but its Nodes state names the code dropped.
LAG_NOTE = ('design lag on its Nodes: they state identifiers the code no longer has, and --why does not clear that; '
            'revise each Node by Proposal, or add content.x-notInCode [{term, why}] by Proposal where it still holds')

# The note of a fix whose scope gate fails on `docs`: a generated document among its files is not its View's rendering.
DOCS_NOTE = ('a generated document among its files is not the rendering of its View: a hand edit there is not design '
             'and --why does not keep it; carry what the edit decides into the Nodes by Proposal, then inspan render '
             '--doc PATH (the left line says which words acknowledge the overwrite)')


def run(args):
    project = find_project(getattr(args, "project", None))
    first = [flag for flag, given in (("--why", args.why), ("--file", args.files), ("--bind", args.bind),
                                      ("--reason", args.reason), ("--test-run", args.test_run), ("--ai", args.ai),
                                      ("--evidence", args.evidence)) if given]
    second = [flag for flag, given in (("--output", args.output), ("--passed", args.passed is not None),
                                       ("--failed", args.failed is not None), ("--skipped", args.skipped is not None),
                                       ("--token", args.token), ("-- TEST_COMMAND", args.argv)) if given]
    recording = args.ran is not None
    if recording and first:
        raise CLIError("INVALID_INPUT", f"{', '.join(first)} belong to the first call, before the tests")
    if not recording and second:
        raise CLIError("INVALID_INPUT", f"{', '.join(second)} go with --ran, after the tests")
    if not recording and not args.why:
        raise CLIError("INVALID_INPUT", "--why: say what the bug was and why (the first call), or give --ran after "
                                        "your tests")
    loop_reason_refused(project, args)
    result = {'kind': 'fix_result', 'stage': None, 'status': None, 'bind': None, 'notes': [], 'next': []}
    result, status = (_record if recording else _prepare)(project, args, result)
    result['nextArgv'] = next_argv(result['next'])
    result.update(blocked_on(result, status, ran_ok=result.pop('ranOk', None)))
    return (result if args.format == 'json' else fix_text(result)), status


def fix_text(result):
    lines = [f"fix {result.get('fixId') or ''}: {result['status']}".replace('  ', ' ')]
    if result.get('why'):
        lines.append(f"why: {result['why']}")
    if result.get('files'):
        lines.append(f"files: {', '.join(result['files'])}")
    if result.get('nodes'):
        lines.append(f"Nodes the fix follows: {', '.join(result['nodes'])}")
    lines += rename_lines(result)
    for item in result.get('fixBindings', ()):
        lines.append(f"fix binding: {item['path']} -> {item['key']}"
                     + (f" (replaces its {item['replaces']} binding)" if item.get('replaces') else ''))
    if result.get('bind'):
        step = result['bind']
        lines.append(f"bind: {step['status']} {step['changeSetId'] or ''} ({step['proposal']})".replace('  ', ' '))
    for item in result.get('deferred', ()):
        lines.append(f"review deferred: {item['changeSetId']} ({item['stage']}): {'; '.join(item['reasons']) or '-'}")
    if result.get('change'):
        lines += [f"  error: {e}" for e in result['change']['validation']['errors']]
    observations = result.get('observations')
    if observations:
        lines.append(f"observe: {observations['recorded']} recorded, {observations['current']} current"
                     + (f", {observations['error']} error" if observations['error'] else '')
                     + (f", skipped {', '.join(observations['skipped'])}" if observations['skipped'] else ''))
    if result.get('token'):
        lines.append(f"token: {result['token']} (observed now; Core never runs your tests)")
    if result.get('testRun'):
        lines.append(run_line(result['testRun']))
    lines += gate_lines(result)
    lines += unedited_lines(result)
    left = result.get('left') or []
    lines += left_lines(left)
    if result['status'] == 'done':
        lines.append("done: nothing is left for you in the fixed files' scope")
    lines += [f"note: {note}" for note in result['notes']]
    lines += next_lines(result)
    return '\n'.join(lines) + '\n'
