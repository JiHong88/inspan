"""Read commands over the current model: Nodes, Edges, Views, Artifacts, trash, settings, neighbourhoods, impact,
code targets and rule scope, plus `schema` (bundled files, no project). None of them writes the store, except
`config loop-mode on|off` and `config ai-decides on|off` (cli/loop_mode.py: an update_config change the person approves
at their terminal)."""

from copy import deepcopy
import json
from pathlib import Path
import re
import sys

from .common import CLIError, conflict_notice, finish, key_alias_warning, node_ref, path_filter
from ..code.code_targets import code_targets
from ..core.content_validation import ContentValidator
from ..core.query import (LAYERS, MODELING_SCHEMAS, PROPOSAL_EXAMPLE, ModelQuery, NotFoundError, bundled_schema,
                          schema_definition)
from ..core.erasure import get_erasure_status
from ..core.important import resolve as resolve_pointer
from ..code.implementation_check import (DEFAULT_FINDINGS as IMPLEMENTATION_FINDINGS, DEFAULT_IGNORE as IMPLEMENTATION_IGNORE,
                                   DEFAULT_LAYERS as IMPLEMENTATION_LAYERS, managed_settings)
from ..core.model_store import StoreError, encode_json
from ..core.project import default_config, find_project
from ..core.proposal_compiler import key_scheme
from ..core.restructuring import get_restructuring_context

BUILTIN_HELP = ("read the bundled catalog with the bindings a new project starts with (inspan init); "
                "needs no project and refuses --project")
# content-schemas and types answer from the bundled files alone with --builtin.
BUILTIN_READS = frozenset({'content-schemas', 'types'})
PAGE_LIMIT = 100
DEFAULT_PAGE = 20
CONTEXT_DEPTH, CONTEXT_MAX_CHARS = 1, 5000  # `context NODE` defaults
CONTEXT_UNBOUNDED = 10 ** 9  # `context NODE --details`: no character budget
# The default of list, edges and artifacts keeps these fields of each record (a field a record lacks is left out):
# its identity, status and one-line summary (an Edge's `reason`, what a person or an AI decides a suggested Edge from). A Node is named by its key: an Edge's `from`/`to` and a binding's `nodeId`
# stay only for a Node without one. `views` drops its sections. --details prints whole documents; --summary names the
# default.
COMPACT_FIELDS = {'list': ('id', 'key', 'layer', 'type', 'lifecycle', 'revision', 'title', 'summary'),
                  'edges': ('id', 'type', 'status', 'from', 'fromKey', 'to', 'toKey', 'revision', 'reason'),
                  'artifacts': ('id', 'path', 'revision', 'description', 'condition', 'bindings')}
COMPACT_OMITS = {'views': ('sections',)}
# artifacts --path matching at most this many files also lists each file's units in the default, one string each:
# "<unit ID> <kind> <name>" (a rename or a binding names the unit without --details).
UNIT_FILES = 3
# An Artifact's binding in the default keeps these; its `condition` keeps the state.
COMPACT_BINDING = ('nodeId', 'nodeKey', 'relation', 'status', 'unitId', 'nodePath')
# search --summary: the fields kept of each Node, beside its score and matched fields.
SEARCH_SUMMARY = ('id', 'key', 'layer', 'type', 'title', 'summary', 'lifecycle', 'revision')
# Read commands whose output lists records: with broken or detached records in the store they also
# carry brokenRecords/detachedEdges (a bare array becomes {"items": [...], ...}). Healthy stores print as before.
LISTINGS = frozenset({'list', 'search', 'edges', 'views', 'artifacts', 'types', 'references', 'trash', 'content-schemas'})


def listing_options(sub):
    """list, views, artifacts and edges: the compact default, --details, and the paged envelope (see page)."""
    shape = sub.add_mutually_exclusive_group()
    shape.add_argument("--details", action="store_true",
                       help="each record's whole document (content, reasons, watchPaths, units, sections); the "
                            "default keeps identity, status and the one-line summary")
    shape.add_argument("--summary", action="store_true", help="the compact default (same as no flag)")
    sub.add_argument("--limit", type=int, help=f"page size 1..{PAGE_LIMIT}; with --offset switches to a paged envelope")
    sub.add_argument("--offset", type=int, help="documents to skip; switches to a paged envelope")


def add_trash(commands, project):
    sub = commands.add_parser("trash", parents=[project], help="read trashed Nodes separately from the live model")
    sub.add_argument("trash_id", nargs="?")


def add_erasure(commands, project):
    sub = commands.add_parser("erasure", parents=[project], help="read permanent-erasure status without exposing payloads")
    sub.add_argument("erasure_id", nargs="?")
    sub.add_argument("--node", help="list erasure receipts for one Node")


def add_config(commands, project):
    sub = commands.add_parser("config", parents=[project], help="read project settings and their revision")
    sub.add_argument("--effective", action="store_true",
                     help="also show the values in effect where settings are omitted (content-schema bindings, implementation scope)")
    sub.add_argument("--summary", action="store_true",
                     help="only what a session needs to start (about 500 bytes): project, the approval policy with the "
                          "configured and effective decider and deferReview, and implementation.managed")
    sub.add_argument("setting", nargs="?", choices=("loop-mode", "ai-decides", "migration"),
                     help="loop-mode: read (status) or turn deferred review (approval.deferReview) on or off; "
                          "ai-decides: read (status) or turn AI decision mode (approval.decider ai: an AI decides what "
                          "the policy leaves to a person, and inspan decisions tells the person) on or off; on and off "
                          "are an update_config change the person approves at their own terminal (name and "
                          "'yes <hash8>'), never a host AI")
    sub.add_argument("loop_mode", nargs="?", choices=("on", "off", "status"), metavar="on|off|status",
                     help="with loop-mode, ai-decides or migration (default: status)")
    sub.add_argument("--legacy-root", action="append", dest="legacy_roots",
                     help="with migration on: a legacy-code folder relative to the application (repeat)")
    sub.add_argument("--scope", choices=("standard", "all"),
                     help="with ai-decides on: approval scope; all explicitly delegates every approval decision")
    sub.add_argument("--max-open", type=int, metavar="N",
                     help="with loop-mode on: deferred ChangeSets that may be open at once, 1..500 (default 25)")
    sub.add_argument("--destructive", choices=("defer", "block"),
                     help="with loop-mode on: defer (default) applies a destructive change and reviews it later; "
                          "block keeps it waiting for approval")


def add_content_schemas(commands, project):
    sub = commands.add_parser("content-schemas", parents=[project], help="read content rules and effective bindings")
    sub.add_argument("--node", help="inspect a Node's content rule and validation result (with the schema bound to it)")
    sub.add_argument("--type", dest="node_type", metavar="TYPE",
                     help="only the bindings of this Node type and the schemas they name (what a new Node holds)")
    sub.add_argument("--layer", choices=[f"L{i}" for i in range(7)], help="with or without --type: only this layer")
    sub.add_argument("--builtin", action="store_true", help=BUILTIN_HELP)


def add_list(commands, project):
    sub = commands.add_parser("list", parents=[project], help="list design Nodes")
    sub.add_argument("--layer", choices=[f"L{i}" for i in range(7)], help="only this layer")
    sub.add_argument("--type", help="only this Node type")
    sub.add_argument("--lifecycle", choices=("draft", "review", "approved", "deprecated"), help="only this lifecycle")
    listing_options(sub)


def add_get(commands, project):
    sub = commands.add_parser("get", parents=[project],
                              help="read Node documents (an Edge, View or Artifact ID reads that record, as edge, "
                                   "view and artifact do); several IDs or keys read in one call, as a list")
    sub.add_argument("refs", nargs="+", metavar="ID",
                     help="a Node ID or key; or an Edge (e_), View (v_) or Artifact (a_) ID; give several to read "
                          "them all in one call")
    sub.add_argument("--brief", action="store_true",
                     help="only what a Proposal names a record by: key, id, revision, layer, type, title, lifecycle")
    sub.add_argument("--path", action="append", metavar="POINTER", dest="pointers",
                     help="only these values (a JSON Pointer from the record root, e.g. /content/parameters or "
                          "/summary; repeatable): each record prints the --brief fields plus values {POINTER: value} "
                          "and missing [POINTER] for a pointer that does not resolve")
    sub.add_argument("--as-update", action="store_true",
                     help="with --path /content/<field>, /title or /summary: each Node as the update_node operation a "
                          "Proposal takes (nodeId, expectedRevision, a replace with the current value per pointer, an "
                          "add for one not there yet), always a list; fill reason and basis, then edit the values")
    sub.add_argument("--details", action="store_true", help="accepted: get always prints the whole document")


def add_edge(commands, project):
    sub = commands.add_parser("edge", parents=[project], help="read one Edge document")
    sub.add_argument("edge_id")


def add_types(commands, project):
    sub = commands.add_parser("types", parents=[project],
                              help="list catalog Node types per layer with this project's content schemas; read-only")
    sub.add_argument("--layer", choices=LAYERS, help="only this layer")
    sub.add_argument("--builtin", action="store_true", help=BUILTIN_HELP)
    sub.add_argument("--content", nargs="*", default=None, metavar="TYPE",
                     help="what writing a Node needs, in one read: each bound content schema as a one-line shape "
                          "(a view; content-schemas --type has the full rule), Edge types, the x-conflicts entry "
                          "and one line per type; with TYPE (one or more) only those types and their shapes")


def content_arg(given):
    """`types --content [TYPE...]` as get_types takes it: False without the flag, True for every type, else the
    names."""
    if given is None:
        return False
    return list(dict.fromkeys(given)) or True


def add_schema(commands, project):
    sub = commands.add_parser("schema", help="print a bundled JSON schema (proposal, node, edge, view); no project needed")
    sub.add_argument("name", choices=tuple(MODELING_SCHEMAS))
    sub.add_argument("--def", dest="definition", metavar="NAME",
                     help="print only this $defs entry (e.g. createNode or create_node, updateNode, linkNodes) "
                          "with the $defs it references; a top-level field (questions) prints its schema")
    sub.add_argument("--example", action="store_true",
                     help="proposal only: a small valid Proposal (create, link, update) with notes on the fields "
                          "that are easy to get wrong")


def add_view(commands, project):
    sub = commands.add_parser("view", parents=[project], help="read a View's metadata and references")
    sub.add_argument("view_id")


def add_views(commands, project):
    sub = commands.add_parser("views", parents=[project], help="list Views, optionally referencing a Node")
    sub.add_argument("--node", help="only Views referencing this Node")
    listing_options(sub)


def add_artifact(commands, project):
    sub = commands.add_parser("artifact", parents=[project], help="read one registered file's metadata and bindings")
    sub.add_argument("artifact_id", help="Artifact ID (a_...); for a file path use artifacts --path")


def add_artifacts(commands, project):
    sub = commands.add_parser("artifacts", parents=[project], help="list registered files and their Node bindings")
    sub.add_argument("--node", help="only files bound to this Node (ID or key)")
    sub.add_argument("--path", help="only this registered file, the registered files under this folder, or those "
                                    "matching a relative glob such as 'src/**' or '**/*.py'; ./ and absolute paths "
                                    f"inside the application are accepted. Matching at most {UNIT_FILES} files, the "
                                    "default also lists each file's units as '<unit ID> <kind> <name>'")
    bound = sub.add_mutually_exclusive_group()
    bound.add_argument("--bound", dest="bound", action="store_const", const=True, help="only files with at least one binding")
    bound.add_argument("--unbound", dest="bound", action="store_const", const=False, help="only files without bindings")
    listing_options(sub)


def add_search(commands, project):
    sub = commands.add_parser("search", parents=[project], help="rank Nodes by title/summary/content term matches")
    sub.add_argument("text", help="space-separated search terms")
    sub.add_argument("--limit", type=int, default=10, help="results, 1..100 (default: %(default)s)")
    sub.add_argument("--summary", action="store_true",
                     help="each result as id, key, layer, type, title, summary, lifecycle and revision with its "
                          "score and the fields a term matched (title, summary, content, key, keyAliases)")


def add_edges(commands, project):
    sub = commands.add_parser("edges", parents=[project], help="list Edges, optionally around one Node")
    sub.add_argument("node_id", nargs="?", metavar="NODE", help="only Edges touching this Node (same as --node)")
    sub.add_argument("--node", help="only Edges touching this Node")
    sub.add_argument("--direction", choices=("both", "incoming", "outgoing"),
                     help="with --node, which side to list (default: both); refused without --node")
    sub.add_argument("--status", choices=("suggested", "confirmed", "rejected"), help="only this Edge status")
    listing_options(sub)


def add_references(commands, project):
    sub = commands.add_parser("references", parents=[project], help="list every Edge, View, and Artifact reference slot for a Node")
    sub.add_argument("node_id")


def add_restructure_context(commands, project):
    sub = commands.add_parser("restructure-context", parents=[project], help="read source versions and all shared reference slots for split/merge planning")
    sub.add_argument("node_ids", nargs="+")
    sub.add_argument("--out", type=Path, help="new baseline JSON file outside .inspan")


def add_related(commands, project):
    sub = commands.add_parser("related", parents=[project], help="read the Nodes and Edges within N hops of a Node")
    sub.add_argument("node_id")
    sub.add_argument("--depth", type=int, default=1, help="hops, 0..6 (default: %(default)s)")


def add_impact(commands, project):
    sub = commands.add_parser("impact", parents=[project], help="list downstream impact candidates; does not modify")
    sub.add_argument("node_id")
    sub.add_argument("--changed-path", action="append", help="JSON pointer that changed; filters first-hop watchPaths")
    sub.add_argument("--include-suggested", action="store_true",
                     help="also list Nodes reachable only through suggested Edges, marked basis: suggested; "
                          "they are not impact candidates and never propagate")


def add_code_targets(commands, project):
    sub = commands.add_parser("code-targets", parents=[project],
                              help="list files and units bound to a Node with evidence levels; a pointer, not proof")
    sub.add_argument("node_id")
    sub.add_argument("--changed-path", action="append", help="JSON pointer that changed; bindings scoped there come first")
    sub.add_argument("--path", help="only files at this path: a registered file, a folder, or a relative glob "
                                    "such as 'src/**' (as for artifacts --path)")


def add_rules(commands, project):
    sub = commands.add_parser("rules", parents=[project],
                              help="rule scope from content.appliesTo globs: which rules govern a file (--path), which "
                                   "registered files a rule governs (RULE), or every scoped rule; read-only")
    sub.add_argument("node_id", nargs="?", help="rule Node ID or key: its scope, files in scope and their judgements")
    sub.add_argument("--path", dest="rule_path", help="one file (registered or not): rules whose scope matches it and "
                                                      "its follows/deviates bindings")
    sub.add_argument("--check", action="store_true",
                     help="run the rules' content.checks line patterns over the files in scope (registered files; "
                          "with RULE only that rule, with --path only that file): violation candidates, not verdicts")
    sub.add_argument("--changed", action="store_true",
                     help="with --check: only files changed since --base (default HEAD) plus the working tree, registered "
                          "or not, each hit marked introduced or not")
    sub.add_argument("--base", help="with --check --changed: the commit hits are compared with")
    sub.add_argument("--all-files", action="store_true",
                     help="with --check: every application file in scope, registered or not (Git's list, at most 5000)")
    sub.add_argument("--suggest-out", type=Path, metavar="NEW_FILE",
                     help="with --check: write a draft Proposal that records each listed hit of a registered file as a "
                          "suggested deviates binding (nodePath /content/checks/<i>) to a new file")
    sub.add_argument("--details", action="store_true", help="with --check: every hit of an item, and the known ones")


def add_context(commands, project):
    sub = commands.add_parser("context", parents=[project],
                              help="without NODE: the session-start bundle (approval state, scoped rules, type names, "
                                   "open-items summary, prepared requests, where the details are); with NODE: a "
                                   "bounded neighbourhood with declared omissions")
    sub.add_argument("node_id", nargs="?", metavar="NODE",
                     help="Node ID or key: read its neighbourhood (omit it for the session-start bundle)")
    sub.add_argument("--depth", type=int, help=f"with NODE: hops, 0..6 (default: {CONTEXT_DEPTH})")
    sub.add_argument("--max-chars", type=int,
                     help=f"with NODE: compact JSON character budget (default: {CONTEXT_MAX_CHARS})")
    sub.add_argument("--details", action="store_true",
                     help="with NODE: no character budget, so every Node of the neighbourhood comes with its content "
                          "(instead of --max-chars)")
    sub.add_argument("--path", dest="scope_paths", action="append", metavar="FILE",
                     help="bundle only, repeatable: a file of the ticket; adds the rules that govern it and the Nodes "
                          "it is bound to")
    sub.add_argument("--node", dest="scope_nodes", action="append", metavar="KEY",
                     help="bundle only, repeatable: a Node of the ticket (ID or key); adds its revision and its "
                          "content schema as one line")
    sub.add_argument("--task", metavar="TEXT",
                     help="bundle only: the ticket's text; Core picks the Nodes it is about (terms in titles and "
                          "content, then their confirmed neighbours) and prints them with their content")
    sub.add_argument("--task-file", metavar="PATH",
                     help="bundle only: --task read from a UTF-8 file (- reads stdin)")
    sub.add_argument("--format", choices=("text", "json"),
                     help="bundle only: output (default: text); with NODE the output is JSON")
    sub.add_argument("--summary", action="store_true",
                     help="bundle only, text: a later session's start: approval, the model, the Node index, the "
                          "open-items counts and gates, prepared requests and the report line; leaves out the type "
                          "names, suggested Edges, open-item lines and the details commands")


PARSERS = {'trash': add_trash, 'erasure': add_erasure, 'config': add_config, 'content-schemas': add_content_schemas,
           'list': add_list, 'get': add_get, 'edge': add_edge, 'types': add_types, 'schema': add_schema,
           'view': add_view, 'views': add_views, 'artifact': add_artifact, 'artifacts': add_artifacts,
           'search': add_search, 'edges': add_edges, 'references': add_references,
           'restructure-context': add_restructure_context, 'related': add_related, 'impact': add_impact,
           'code-targets': add_code_targets, 'rules': add_rules, 'context': add_context}


def compact(command, item):
    """One record as the default of `command` prints it (COMPACT_FIELDS): an Artifact's bindings keep the Node, the
    relation, the status and the part (unitId, nodePath), its condition the state, and `unitCount` replaces its
    units."""
    if command in COMPACT_OMITS:
        return {key: value for key, value in item.items() if key not in COMPACT_OMITS[command]}
    out = {key: item[key] for key in COMPACT_FIELDS[command] if key in item}
    if command == 'edges':
        for end in ('from', 'to'):
            if out.get(f'{end}Key') is not None:
                del out[end]
    if command == 'artifacts':
        out['bindings'] = [{key: b[key] for key in COMPACT_BINDING
                            if key in b and not (key == 'nodeId' and b.get('nodeKey') is not None)}
                           for b in item.get('bindings', [])]
        if isinstance(item.get('condition'), dict):
            out['condition'] = {key: value for key, value in item['condition'].items() if key == 'state'}
        if item.get('units'):
            out['unitCount'] = len(item['units'])
    return out


def page(items, args):
    """The compact default (or whole documents with --details) and the optional paged envelope; the bare array stays
    the default shape."""
    if not getattr(args, "details", False):
        items = [compact(args.command, item) for item in items]
    limit, offset = getattr(args, "limit", None), getattr(args, "offset", None)
    if limit is None and offset is None:
        return items
    limit = DEFAULT_PAGE if limit is None else limit
    offset = 0 if offset is None else offset
    if not 1 <= limit <= PAGE_LIMIT or offset < 0:
        raise ValueError(f"limit must be 1..{PAGE_LIMIT} and offset a nonnegative integer")
    return {"items": items[offset:offset + limit], "total": len(items),
            "offset": offset, "limit": limit, "hasMore": offset + limit < len(items)}


def effective_config(config):
    """Values in effect where config.json leaves them out: content-schema bindings, the implementation scope and
    the keyScheme new Node keys follow."""
    policy = ContentValidator(config).policy()
    implementation = config.get('implementation') or {}
    return {'validation': {'unmappedContent': policy['unmappedContent'],
                           'contentSchemas': [{key: item[key] for key in ('layer', 'type', 'schemaId', 'version')
                                               if key in item} for item in policy['bindings']]},
            'implementation': {'layers': list(implementation.get('layers', IMPLEMENTATION_LAYERS)),
                               'ignore': list(implementation.get('ignore', IMPLEMENTATION_IGNORE)),
                               'findings': implementation.get('findings', IMPLEMENTATION_FINDINGS),
                               # Only a managed project has the key: its lifecycles in effect are shown beside its roots.
                               **({'managed': managed_settings(config)} if implementation.get('managed') else {})},
            'keyScheme': key_scheme(config)}


def run(args):
    command = args.command
    if command == "schema":
        if getattr(args, "project", None) is not None:
            raise ValueError("schema prints bundled files; omit --project")
        if args.example:
            if args.name != 'proposal' or args.definition is not None:
                raise ValueError("--example is for inspan schema proposal, without --def")
            return deepcopy(PROPOSAL_EXAMPLE), 0
        if args.definition is not None:
            return schema_definition(args.name, args.definition), 0
        return bundled_schema(args.name), 0
    if getattr(args, "builtin", False):
        return builtin_read(args), 0
    try:
        project = find_project(getattr(args, "project", None))
    except ValueError as exc:
        if command in BUILTIN_READS and type(exc) in (StoreError, ValueError):  # not busy or recovery
            raise type(exc)(f"{exc}; {command} --builtin reads the bundled rules without a project") from exc
        raise
    if command == "config" and getattr(args, 'scope', None) is not None and (args.setting != 'ai-decides' or args.loop_mode != 'on'):
        raise ValueError('--scope goes with config ai-decides on')
    if command == "config" and (args.setting is not None or args.loop_mode is not None):
        if args.setting is None:
            raise ValueError("on|off|status follows loop-mode, ai-decides or migration, ai|confirm|status follows important: "
                             "inspan config loop-mode " + args.loop_mode)
        if args.effective or args.summary:
            raise ValueError(f"--effective and --summary read the settings; omit them with {args.setting}")
        from .loop_mode import run_loop_mode  # writes through update_config; the reads below never write
        return finish(args, project, run_loop_mode(args, project))
    if command == "config" and getattr(args, "legacy_roots", None):
        raise ValueError("--legacy-root goes with config migration on")
    if command == "config" and (args.max_open is not None or args.destructive is not None):
        raise ValueError("--max-open and --destructive go with config loop-mode on")
    if command == "config" and args.summary:
        if args.effective:
            raise ValueError("--summary and --effective are two reads: give one")
        return finish(args, project, config_summary(project))
    if command == "context":
        context_options(args)
        if args.node_id is None:
            return session_bundle(args, project)
    if command == "erasure":
        result = get_erasure_status(project, args.erasure_id, node_id=args.node)
    elif command == "restructure-context":
        result = get_restructuring_context(project, args.node_ids)
    elif command == "code-targets":
        result = code_targets(project, node_ref(project, args.node_id), args.changed_path,
                              path_filter=path_filter(project, args.path), path=args.path)
    elif command == "rules" and args.check:
        return rule_checks(args, project)
    elif command == "rules":
        from ..core.rule_scope import files_for_rule, list_rules, rules_for_path
        for flag, given in (('--changed', args.changed), ('--base', args.base), ('--all-files', args.all_files),
                            ('--suggest-out', args.suggest_out), ('--details', args.details)):
            if given:
                raise CLIError('INVALID_INPUT', f'{flag} goes with --check')
        if args.node_id is not None and args.rule_path is not None:
            raise CLIError('INVALID_INPUT', 'rules takes a rule Node or --path FILE, not both (rules --check takes both)')
        result = (rules_for_path(project, args.rule_path) if args.rule_path is not None else
                  files_for_rule(project, node_ref(project, args.node_id)) if args.node_id is not None else
                  list_rules(project))
    else:
        result = model_read(args, project)
    result, status = finish(args, project, result)
    return (compact_json(result) if command == 'get' else result), status


def rule_checks(args, project):
    """`rules --check`: code/rule_check.check_rules, and its --suggest-out draft written to a new file (stdout then
    carries only the draft's counts). Read-only: exit 0 whatever it finds."""
    from ..code.rule_check import check_rules
    from .check import new_draft
    from .common import emit_output, precheck_outputs
    try:
        if args.suggest_out is not None:
            new_draft(precheck_outputs, (args.suggest_out,), project)
        result = check_rules(project, node_id=None if args.node_id is None else node_ref(project, args.node_id),
                             path=args.rule_path, changed=args.changed, base=args.base, all_files=args.all_files,
                             details=args.details, suggest=args.suggest_out is not None)
    except ValueError as exc:
        if type(exc) is not ValueError:
            raise
        raise CLIError('INVALID_INPUT', str(exc)) from exc
    if args.suggest_out is not None:
        proposal = result.pop('suggestedProposal')
        result['suggestion'] = {'operations': len(proposal['operations']) if proposal else 0, 'output': None}
        if proposal is not None:
            new_draft(emit_output, args.suggest_out, encode_json(proposal), project, result)
            result['suggestion']['output'] = str(args.suggest_out)
    return finish(args, project, result)


def keyed_bindings(query, artifact):
    """An Artifact with each binding's Node key (`nodeKey`) beside its `nodeId`: read output only, like the
    `fromKey`/`toKey` of `edges`; the stored binding has the ID alone."""
    def keyed(binding):
        key = (query.nodes.get(binding['nodeId']) or {}).get('key')
        out = {}
        for name, value in binding.items():
            out[name] = value
            if name == 'nodeId':
                out['nodeKey'] = key  # next to the ID it names; None for a Node without a key
        return out
    return {**artifact, 'bindings': [keyed(binding) for binding in artifact.get('bindings', [])]}


# get --brief: what a Proposal names a record by (nodeId, expectedRevision), without its content.
BRIEF = ('key', 'id', 'revision', 'layer', 'type', 'title', 'lifecycle')


def selected_values(record, pointers):
    """`get --path`: a record's BRIEF fields plus `values` {pointer: value} of the pointers that resolve and `missing`
    [pointer] for the rest (a JSON Pointer from the record root; important.resolve)."""
    out = {key: record[key] for key in BRIEF if key in record}
    values, missing = {}, []
    for pointer in pointers:
        found, value = resolve_pointer(record, pointer)
        if found:
            values[pointer] = value
        elif pointer not in missing:
            missing.append(pointer)
    out['values'] = values
    if missing:
        out['missing'] = missing
    return out


# get --as-update: the placeholders of the operation's own words, which the writer replaces (validate-proposal refuses
# them as they are: basis by its enum, reason as a printed placeholder, validate_proposal.placeholder_errors).
UPDATE_REASON = '<one short sentence citing the request>'
UPDATE_BASIS = '<user_explicit|source_explicit|inferred>'


def update_pointer(pointer):
    """Whether an update_node change may name this JSON Pointer: /title, /summary or one under /content/."""
    return pointer in ('/title', '/summary') or (pointer.startswith('/content/') and len(pointer) > len('/content/'))


def update_operation(node, pointers):
    """`get --as-update`: the update_node operation of one Node, with its ID and revision and one change per pointer
    (`replace` with the current value; `add` with null for a pointer not there yet). Read-only."""
    changes = []
    for pointer in dict.fromkeys(pointers):
        found, value = resolve_pointer(node, pointer)
        changes.append({'op': 'replace', 'path': pointer, 'value': value} if found else
                       {'op': 'add', 'path': pointer, 'value': None})
    slug = re.sub(r'[^A-Za-z0-9_-]', '_', node.get('key') or node['id'][2:])[:56]
    return {'opId': f'op_update_{slug}', 'action': 'update_node', 'reason': UPDATE_REASON, 'basis': UPDATE_BASIS,
            'nodeId': node['id'], 'expectedRevision': node['revision'], 'changes': changes}


def compact_json(value):
    """What `get` prints: compact JSON (no spaces after separators), one line for one record and one line per record
    inside the brackets for several. The same JSON as indented output, in fewer bytes."""
    def line(item):
        return json.dumps(item, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    if isinstance(value, list):
        return ('[\n' + ',\n'.join(line(item) for item in value) + '\n]\n') if value else '[]\n'
    return line(value) + '\n'


def get_record(query, ref):
    """`get`: the Node an ID or key names; an Edge, View or Artifact ID reads that record (as `edge`, `view` and
    `artifact`). An unknown ID with one of their prefixes (or chg_) is NotFoundError naming the command for it."""
    if ref not in query.nodes:
        if ref in query.edges:
            return query.get_edge(ref)
        if ref in query.views:
            return query.get_view(ref)
        if ref in query.artifacts:
            return keyed_bindings(query, query.get_artifact(ref))
    try:
        return query.get_node(ref)
    except NotFoundError as exc:
        for prefix, hint in (('chg_', f'a ChangeSet ID: inspan trace {ref}'),
                             ('a_', 'an Artifact ID: inspan artifacts --path FILE lists the registered files'),
                             ('e_', 'an Edge ID: inspan edges --node KEY lists a Node\'s Edges, inspan edge ID '
                                    'reads one'),
                             ('v_', 'a View ID: inspan views lists them')):
            if ref.startswith(prefix):
                raise NotFoundError(f'{exc}; it looks like {hint}') from None
        raise


def builtin_read(args):
    """content-schemas and types over the bundled catalog and the config `inspan init` writes, without a store."""
    if getattr(args, "project", None) is not None:
        raise ValueError(f"{args.command} --builtin reads bundled files; omit --project")
    if getattr(args, "node", None) is not None:
        raise ValueError("--node reads a project's Node; --builtin has none")
    query = ModelQuery.from_snapshot({'config.json': encode_json(default_config())})
    if args.command == "types":
        result = query.get_types(args.layer, content=content_arg(args.content))
    else:
        try:
            result = query.get_content_schemas(None, args.node_type, args.layer)
        except ValueError as exc:
            raise CLIError("INVALID_INPUT", str(exc)) from exc
    return {'source': 'builtin', **result}


def context_options(args):
    """`context` reads a Node's neighbourhood (NODE, --depth, --max-chars) or, without NODE, the session-start bundle
    (--path, --node, --format): options of the other form are refused, not ignored."""
    if args.node_id is not None:
        if args.details and args.max_chars is not None:
            raise CLIError('INVALID_INPUT', '--details lifts the character budget that --max-chars sets: give one')
        for flag, given in (('--path', args.scope_paths), ('--node', args.scope_nodes), ('--format', args.format),
                            ('--summary', args.summary or None), ('--task', args.task),
                            ('--task-file', args.task_file)):
            if given:
                raise CLIError('INVALID_INPUT', f'{flag} goes with the session-start bundle (inspan context without '
                                                f'NODE); NODE reads one neighbourhood: inspan context {args.node_id}')
    else:
        for flag, given in (('--depth', args.depth), ('--max-chars', args.max_chars), ('--details', args.details or None)):
            if given is not None:
                raise CLIError('INVALID_INPUT', f'{flag} goes with NODE (inspan context NODE {flag} ...); '
                                                'without NODE context prints the session-start bundle')


def task_text_arg(args):
    """The task text of `--task` or `--task-file` (one of them; None when neither): a blank one is refused."""
    if args.task is not None and args.task_file is not None:
        raise CLIError('INVALID_INPUT', 'give the task once: --task TEXT or --task-file PATH')
    text = args.task
    if args.task_file is not None:
        try:
            text = (sys.stdin.buffer.read() if args.task_file == '-' else Path(args.task_file).read_bytes()).decode('utf-8')
        except OSError as exc:
            raise CLIError('INVALID_INPUT', f'cannot read --task-file {args.task_file}: {exc.strerror or exc}') from exc
        except UnicodeDecodeError as exc:
            raise CLIError('INVALID_INPUT', f'--task-file {args.task_file} is not UTF-8') from exc
    if text is not None and not text.strip():
        raise CLIError('INVALID_INPUT', 'the task text is blank')
    return text


def session_bundle(args, project):
    """`inspan context` without NODE: report/session_start, as text (default) or JSON."""
    from ..intake.ledger_sources import ledger_questions
    from ..report.session_start import session_start, session_start_text
    questions = ledger_questions(project, cwd=Path.cwd())
    result = session_start(project, paths=args.scope_paths or (), nodes=args.scope_nodes or (),
                           task=task_text_arg(args), project_arg=args.project, cwd=Path.cwd(), questions=questions)
    if args.format == 'json':
        if args.summary:
            raise CLIError('INVALID_INPUT', '--summary shortens the text bundle; --format json prints the whole bundle')
        return finish(args, project, result)
    return session_start_text(result, summary=args.summary), 0


def config_summary(project):
    """`config --summary`: the settings a session starts from, in one small read (report/session_start.approval_summary).
    `decider` is approval.decider as config.json holds it and `effective` the decider Core counts
    (ai_decisions.effective_decider: `ai` only when a change Core applied set it); `deferReview` and `managed` are null
    when absent."""
    from ..core.ai_decisions import effective_ai_scope, effective_decider
    from ..core.model_store import project_access, read_snapshot
    from ..report.session_start import approval_summary
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        config = ModelQuery.from_snapshot(snapshot).get_config()
        effective = effective_decider(root, snapshot)
        scope = effective_ai_scope(root, snapshot)
    return approval_summary(config, effective, scope)


def model_read(args, project):
    """The commands that read one snapshot through ModelQuery (the others run their own Core reads)."""
    command = args.command
    query = ModelQuery(project)
    # A Node key (FEAT-001) names its Node wherever these reads take a Node ID.
    for name in ('node_id', 'node'):
        if getattr(args, name, None) is not None:
            key_alias_warning(query, getattr(args, name))
            setattr(args, name, query.node_id(getattr(args, name)))
    if command == "list":
        result = page(query.list_nodes(args.layer, args.type, args.lifecycle), args)
    elif command == "trash":
        result = query.get_trash(args.trash_id)
    elif command == "config":
        result = query.get_config()
        if args.effective:
            result = {**result, 'effective': effective_config(result)}
    elif command == "content-schemas":
        try:
            result = query.get_content_schemas(args.node, args.node_type, args.layer)
        except ValueError as exc:
            raise CLIError("INVALID_INPUT", str(exc)) from exc
    elif command == "get":
        pointers = args.pointers or []
        bad = [pointer for pointer in pointers if not pointer.startswith('/')]
        if bad:
            raise CLIError("INVALID_INPUT", f"--path takes a JSON Pointer from the record root, e.g. "
                                            f"/content/parameters or /summary: {bad[0]}")
        if args.as_update:
            if args.brief:
                raise CLIError("INVALID_INPUT", "--as-update and --brief are two forms of get: give one")
            if not pointers:
                raise CLIError("INVALID_INPUT", "--as-update takes the values to change: add --path /content/<field> "
                                                "(or /title, /summary)")
            bad = [pointer for pointer in pointers if not update_pointer(pointer)]
            if bad:
                raise CLIError("INVALID_INPUT", f"--as-update: an update_node changes /content/<field>, /title or "
                                                f"/summary, not {bad[0]}")
        records = []
        for ref in args.refs:
            key_alias_warning(query, ref)
            record = get_record(query, query.node_id(ref))
            if args.as_update:
                if record.get('id') not in query.nodes:
                    raise CLIError("INVALID_INPUT", f"--as-update reads Nodes; {ref} is no Node")
                records.append(update_operation(record, pointers))
            elif pointers:
                records.append(selected_values(record, pointers))
            else:
                records.append({key: record[key] for key in BRIEF if key in record} if args.brief else record)
        result = records if args.as_update else records[0] if len(records) == 1 else records
    elif command == "edge":
        result = query.get_edge(args.edge_id)
    elif command == "types":
        result = query.get_types(args.layer, content=content_arg(args.content))
    elif command == "view":
        result = query.get_view(args.view_id)
    elif command == "views":
        result = page(query.get_views(args.node), args)
    elif command == "artifact":
        result = keyed_bindings(query, query.get_artifact(args.artifact_id))
    elif command == "artifacts":
        matches = path_filter(project, args.path)
        items = [keyed_bindings(query, item) for item in query.get_artifacts(args.node, bound=args.bound)
                 if matches is None or matches(item['path'])]
        result = page(items, args)
        if args.path is not None and not args.details and len(items) <= UNIT_FILES:
            units = {item['id']: item.get('units') or [] for item in items}
            for out in (result['items'] if isinstance(result, dict) else result):
                if units[out['id']]:
                    out['units'] = [f"{unit['id']} {unit['kind']} {unit['name']}" for unit in units[out['id']]]
    elif command == "search":
        if args.summary:
            result = [{**{key: node[key] for key in SEARCH_SUMMARY if key in node}, 'score': score, 'matched': matched}
                      for node, score, matched in query.search_nodes(args.text, args.limit, scored=True)]
        else:
            result = query.search_nodes(args.text, args.limit)
    elif command == "edges":
        if args.node_id is not None:
            if args.node is not None and args.node != args.node_id:
                raise CLIError("INVALID_INPUT", "NODE and --node name different Nodes; give the Node once")
            args.node = args.node_id
        if args.direction is not None and args.node is None:
            raise CLIError("INVALID_INPUT", "--direction chooses a side of --node; add --node <id>")
        keys = {node_id: node.get('key') for node_id, node in query.nodes.items()}
        # Each end's key beside its ID (read output only; the stored Edge has IDs alone).
        result = page([{**edge, 'fromKey': keys.get(edge['from']), 'toKey': keys.get(edge['to'])}
                       for edge in query.get_edges(args.node, args.direction or "both", args.status)], args)
    elif command == "references":
        result = query.get_node_references(args.node_id)
    elif command == "related":
        result = query.related(args.node_id, args.depth)
    elif command == "impact":
        bad = [path for path in args.changed_path or [] if not path.startswith('/')]
        if bad:
            raise CLIError("INVALID_INPUT", f"--changed-path takes a JSON Pointer starting with /, "
                                            f"e.g. /content/states: {bad[0]}")
        result = query.impact(args.node_id, args.changed_path, include_suggested=args.include_suggested)
        incomplete = query.incomplete([args.node_id, *(item['nodeId'] for item in result)])
        if incomplete:
            result = {'items': result, 'incomplete': incomplete}
    else:
        result = query.context(args.node_id, CONTEXT_DEPTH if args.depth is None else args.depth,
                               CONTEXT_UNBOUNDED if args.details else
                               CONTEXT_MAX_CHARS if args.max_chars is None else args.max_chars,
                               fit=args.max_chars is None)
    if command in ('get', 'search', 'list'):  # the Nodes this read shows that an open conflict record names
        shown = (([result] if isinstance(result, dict) else result) if command == 'get'
                 else result['items'] if isinstance(result, dict) else result)
        conflict_notice(query, [item.get('id') or item['nodeId'] for item in shown
                                if isinstance(item, dict) and ('id' in item or 'nodeId' in item)])
    if command in LISTINGS and not (command == 'trash' and args.trash_id) and not (
            command == 'content-schemas' and (args.node or args.node_type or args.layer)):
        focus = getattr(args, 'node_id', None) or getattr(args, 'node', None)
        extra = query.annotations(None if focus is None else [focus])
        if extra:
            result = {**result, **extra} if isinstance(result, dict) else {'items': result, **extra}
    return result
