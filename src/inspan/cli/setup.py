"""`init`, `agent`, `adapter`, `hook`, `guard` and `gui`: set up a project, connect a host AI, serve the GUI."""

import os
from pathlib import Path
import shlex
import sys

from ..ai.agent_adapter import (ROLES, ADAPTERS, INIT_ADAPTERS, AgentError, adapter_status, hook_status, install_adapter,
                               install_init_adapters, remove_adapter, show_agent, upgrade_adapter)
from ..ai.agent_context import get_agent_context
from .common import CLIError, emit, finish
from ..intake.ledger import find_ledger
from ..intake.ledger_find import found_lines  # noqa: F401 - gui.server and tests read it here
from ..code.git_read import GitError, repository_layout
from ..code.merge_guard import CI_PATH, ci_snippet, install_guard
from ..core.project import DEFAULT_APPROVAL_MODE, INIT_PRESETS, find_project, init_project
from ..core.proposal_compiler import KEY_SCHEMES


def add_init(commands, project):
    init = commands.add_parser("init", help="initialize an empty design store")
    init.add_argument("directory", nargs="?", default=".", type=Path,
                      help="application directory (default: current directory); a missing one is created "
                           "when its parent exists")
    init.add_argument("--name", help="project name (default: directory name)")
    policy = init.add_mutually_exclusive_group()
    policy.add_argument("--mode", choices=("strict", "balanced", "autonomous"),
                        help=f"approval mode (default: {DEFAULT_APPROVAL_MODE})")
    policy.add_argument("--preset", choices=tuple(INIT_PRESETS),
                        help="starting policy: greenfield = default balanced, L0 strict, L1-L2 balanced, L3-L6 autonomous; "
                             "lite = L0 strict, L1-L6 balanced and implementation-check findings as warnings; "
                             "loop = greenfield plus deferred review (approval.deferReview maxOpen 25): a change "
                             "Balanced would stop for approval is applied and waits for the person's review "
                             "(inspan change-review), unless it is strict, Config, split/merge, repair or the queue is "
                             "full; the person chooses it at their own terminal (refused without one), not a host AI. "
                             "Each starts a managed project (implementation.managed, roots .): every code file is "
                             "registered and bound to a Node, and the output's next names the loop (and the CI "
                             "workflow of inspan guard ci when the application is in a Git worktree). loop also writes "
                             f"that workflow to <worktree root>/{CI_PATH} when the application is in a Git worktree and "
                             "no such file exists (never overwritten; the output's ci says written, exists or no_git). "
                             "Each appends the standard entries to .gitignore (an init without a preset only reports "
                             "the missing entries)")
    init.add_argument("--key-scheme", choices=KEY_SCHEMES,
                      help="how new Node keys are issued (config keyScheme): sequential DOM-001, DOM-002 (default) "
                           "or hashed DOM-3F9A from the Node ID, so Nodes created on different branches rarely clash")
    init.add_argument("--adapter", choices=INIT_ADAPTERS,
                      help="after initialization, append the selected host's Inspan rules while preserving user text; "
                           "both connects codex and claude with shared rules. No hooks are installed. If connection "
                           "fails, the initialized store is kept and the error names adapter commands to finish setup")


def add_agent(commands, project):
    agent = commands.add_parser("agent", help="read role instructions or selected project context (does not run AI)")
    agent_commands = agent.add_subparsers(dest="agent_command", required=True)
    sub = agent_commands.add_parser("show", help="read common rules and the selected role")
    sub.add_argument("role", choices=ROLES)
    sub.add_argument("--format", choices=("json", "markdown"),
                     help="json (default without --brief/--toc/--section) wraps the files; markdown prints the text")
    part = sub.add_mutually_exclusive_group()
    part.add_argument("--brief", action="store_true",
                      help="print the default load: agents/common.brief.md and agents/<role>.brief.md (default format: markdown)")
    part.add_argument("--toc", action="store_true",
                      help="list the section ids, titles and byte sizes of the common rules and the role (default format: markdown)")
    part.add_argument("--section", action="append", metavar="ID[,ID...]",
                      help="print only these sections of the common rules or the role (default format: markdown)")
    sub.add_argument("--no-common", action="store_true",
                     help="with --brief, leave out the common brief (already read this session when switching roles)")
    sub = agent_commands.add_parser("context", parents=[project], help="read current Nodes selected by a project View")
    sub.add_argument("view_id")
    sub.add_argument("--max-chars", type=int, default=5000, help="compact JSON character budget (default: %(default)s)")


def add_adapter(commands, project):
    adapter = commands.add_parser("adapter", help="connect host AI instructions to this project")
    adapter_commands = adapter.add_subparsers(dest="adapter_command", required=True)
    for action, text in (("install", "append the managed block to the host's instruction file"),
                         ("status", "report installed/missing/conflict/shadowed without writing"),
                         ("upgrade", "rewrite the managed block's version marker when its body is this version's; "
                                     "an edited block prints a unified diff and exits 2 without writing"),
                         ("remove", "remove the managed block (claude: and the hook group install added); user text stays; "
                                    "idempotent")):
        sub = adapter_commands.add_parser(action, parents=[project], help=text)
        sub.add_argument("adapter", choices=ADAPTERS)
        if action in ("install", "status"):
            sub.add_argument("--hook", action="store_true",
                             help="claude only: also " + ("merge the hooks into .claude/settings.json (PostToolUse edit "
                                                           "feedback, SessionStart harness note, UserPromptSubmit task Nodes, "
                                                           "PreToolUse approval and store guard) and the permissions.deny "
                                                           "rules for edits of the model, history, journal, config and approval files; adds the missing "
                                                           "ones to a partial install)"
                                                           if action == "install" else "require all four hooks and the deny rules for exit 0"))


def add_hook(commands, project):
    hook = commands.add_parser("hook", help="host hook entry points (read-only; always exit 0)")
    # main() dispatches every hook before argument parsing so a hook never sees an argparse error.
    hook.add_argument("hook_name", choices=("claude-post-edit", "claude-session-start", "claude-prompt", "claude-pre-tool",
                                                "git-post-merge"),
                      help="claude-post-edit: Claude Code PostToolUse JSON on stdin, feedback for the edited file on stdout; "
                           "claude-session-start: Claude Code SessionStart JSON on stdin, the harness note on stdout; "
                           "claude-prompt: Claude Code UserPromptSubmit JSON on stdin, the Nodes the prompt is about on stdout; "
                           "claude-pre-tool: Claude Code PreToolUse JSON on stdin; denies, or hands to the person, an "
                           "approval the host AI may not record and a write of .inspan/ (nothing on stdout otherwise); "
                           "git-post-merge [--project P]: after a merge, the structural errors and repair commands "
                           "(nothing when the store validates)")


def add_guard(commands, project):
    guard = commands.add_parser("guard", help="opt-in merge guard against duplicate Node keys from parallel branches")
    guard_commands = guard.add_subparsers(dest="guard_command", required=True)
    guard_commands.add_parser("install", parents=[project],
                              help="add Git post-merge and post-commit hooks (the latter for a merge commit only) "
                                   "that run inspan hook git-post-merge; an existing hook is never changed and a "
                                   "core.hooksPath outside the repository writes nothing (status conflict names the "
                                   "lines to add)")
    guard_commands.add_parser("ci", parents=[project],
                              help="print a GitHub Actions workflow that runs inspan validate --fail-on error and, in a "
                                   "managed project (implementation.managed), the merge gate inspan open-items "
                                   "--fail-on merge --no-ledger; needs a Git worktree; writes nothing")


def add_gui(commands, project):
    sub = commands.add_parser('gui', parents=[project],
                              help='serve the local GUI on 127.0.0.1 (review writes and the pending card\'s approve, apply and '
                                   'reject on; --read-only turns them off)')
    sub.add_argument('--port', type=int, default=0, help='port (default: 0, any free port)')
    sub.add_argument('--no-browser', action='store_true', help='print the URL without opening a browser')
    sub.add_argument('--export-dir', type=Path, help='folder for saved documents (default: <app>/design/docs)')
    # The review writes and the pending card's decisions are on unless --read-only.
    sub.add_argument('--read-only', dest='edit', action='store_false',
                     help='serve without writes: the Review tab reads batches and defers but prepares, abandons and '
                          'records nothing, and the pending card approves, applies and rejects nothing (default: '
                          'writes on)')
    sub.add_argument('--work-dir', type=Path,
                     help='folder of review sessions and defers, written unless --read-only and read always '
                          '(default: <app>/design/gui)')
    sub.add_argument('--ledger', type=Path, help='bulk-input ledger JSON; shows a read-only progress card (needs --index). '
                                                 'Default: the newest ledger of this project and its index, found in '
                                                 '<app>/design/, <app>/ or the current folder, and a newer one '
                                                 'found there while the server runs (see --no-ledger)')
    sub.add_argument('--index', type=Path, help='section index the ledger was made for')
    sub.add_argument('--no-ledger', action='store_true', help='do not look for a ledger when --ledger is not given')
    sub.add_argument('--root', type=Path, help='read the sources below this folder instead of the index root (moved project, another checkout of the same files); needs --ledger')


PARSERS = {'init': add_init, 'agent': add_agent, 'adapter': add_adapter, 'hook': add_hook, 'guard': add_guard,
           'gui': add_gui}


def agent_markdown(args, result):
    """`agent show` as text: the files, the brief with its pointers, a section table, or the chosen sections."""
    role = result["role"]
    if args.toc:
        rows = "".join(f"| `{s['id']}` | {s['title'].replace('|', '/')} | {s['source']} | {s['bytes']} |\n"
                       for s in result["sections"])
        return (f"# Sections: {role}\n\nRead only the sections you need: `{result['sectionCommand']}`.\n"
                f"Every turn: `{result['briefCommand']}`.\n\n| id | title | file | bytes |\n| --- | --- | --- | --- |\n" + rows)
    if args.section is not None:
        return "\n".join(s["content"] for s in result["sections"])
    text = "\n\n".join(item["content"].rstrip("\n") for item in result["instructions"]) + "\n"
    if args.brief:
        scope = "common rules" if role == "common" else "common rules and this role"
        text += (f"\n---\nWhen stuck, list sections with `{result['tableOfContents']}` and read one with "
                 f"`inspan agent show {role} --section <id>`.\n"
                 f"Full instructions ({scope}): `{result['fullInstructions']}`\n")
    return text


def gui_ledger(store, cwd=None):
    """`inspan gui` without --ledger: (ledger, index, None) of ledger.find_ledger, said on stderr, or None.
    Two newest ledgers, one without its index beside it, or a folder with too many files to read pick nothing
    and print one line saying what to pass (found_lines)."""
    found = find_ledger(store, Path.cwd() if cwd is None else cwd)
    for line in found_lines(found):
        print(line, file=sys.stderr, flush=True)
    if found['status'] == 'found':
        return Path(found['ledger']), Path(found['index']), None
    return None


def write_ci_workflow(store):
    """Write the `inspan guard ci` workflow (merge_guard.ci_snippet) of the project at `store` to <worktree root>/
    merge_guard.CI_PATH for `init --preset loop`: {status, path}. `written` creates the file (and its folders); `exists`
    leaves a file that is there unchanged (never overwritten); `no_git` (path None) when the application is not in a
    Git worktree. Here, not in core/project: core does not import code/merge_guard."""
    try:
        repo = repository_layout(Path(store).parent.resolve())['repo']
        text = ci_snippet(store)
    except GitError as exc:
        return {"status": "no_git", "path": None, "reason": exc.code}
    path = repo / CI_PATH
    if os.path.lexists(path):
        return {"status": "exists", "path": str(path)}
    path.parent.mkdir(parents=True, exist_ok=True)
    try:  # O_EXCL: a file that appeared meanwhile is left as it is
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        return {"status": "exists", "path": str(path)}
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(text.encode("utf-8"))
    return {"status": "written", "path": str(path)}


def run(args):
    command = args.command
    if command == "agent" and args.agent_command == "show":
        if getattr(args, "project", None) is not None:
            raise ValueError("agent show reads installed instructions; omit --project")
        result = show_agent(args.role, brief=args.brief, toc=args.toc, sections=args.section, no_common=args.no_common)
        reading = args.brief or args.toc or args.section is not None
        if (args.format or ("markdown" if reading else "json")) == "markdown":
            return agent_markdown(args, result), 0
        return result, 0
    if command == "adapter":
        project = getattr(args, "project", None)
        if getattr(args, "hook", False) and args.adapter != "claude":
            raise ValueError("--hook is available only for the claude adapter")
        if args.adapter_command == "install":
            return install_adapter(project, args.adapter, hook=args.hook), 0
        if args.adapter_command in ("upgrade", "remove"):
            try:
                return (upgrade_adapter if args.adapter_command == "upgrade" else remove_adapter)(project, args.adapter), 0
            except AgentError as exc:
                if exc.diff:
                    # The diff is the data a person reviews; the error envelope still goes to stderr.
                    emit(exc.diff)
                raise
        result = adapter_status(project, args.adapter)
        ok = result["status"] == "installed"
        if args.adapter == "claude":
            # Reported always; it decides the exit code only when --hook asks for it.
            result["hook"] = hook_status(project)
            ok = ok and (not args.hook or result["hook"]["status"] == "installed")
        return result, 0 if ok else 2
    if command == "init":
        if getattr(args, "project", None) is not None:
            raise ValueError("init uses its directory argument; omit --project")
        if args.preset is not None and "deferReview" in INIT_PRESETS[args.preset]:
            from .apply import interactive, no_terminal as cli_no_terminal  # late: only a deferred-review preset asks
            if not interactive():
                # Deferred review lets changes apply before the person looks: the person chooses it at their own
                # terminal, as with `config loop-mode on`; a host AI's shell is refused and nothing is written.
                raise CLIError("NON_INTERACTIVE_APPROVAL",
                               f"--preset {args.preset} turns on deferred review (approval.deferReview), which the "
                               "person chooses at their own terminal: " + cli_no_terminal() + ", so nothing was "
                               "initialized; ask the person to run "
                               + shlex.join(["inspan", "init", str(args.directory), "--preset", args.preset,
                                             *(["--adapter", args.adapter] if args.adapter is not None else [])])
                               + " in their own terminal, or initialize with --preset greenfield")
        result = init_project(args.directory, name=args.name, mode=args.mode, preset=args.preset,
                              key_scheme=args.key_scheme)
        if args.preset is not None and "deferReview" in INIT_PRESETS[args.preset]:
            result["ci"] = write_ci_workflow(result["projectRoot"])
            if result["ci"]["status"] == "written":
                result.setdefault("next", []).append(
                    f"init wrote the CI workflow {result['ci']['path']} (inspan validate and the merge gate "
                    "inspan open-items --fail-on merge --no-ledger): set its install step, then commit it.")
        return install_init_adapters(result, args.adapter), 0
    if command == "guard":
        if args.guard_command == "ci":
            return ci_snippet(getattr(args, "project", None)), 0
        result = install_guard(getattr(args, "project", None))
        return result, 0 if result["status"] == "installed" else 2
    if command == 'gui':
        from ..gui.server import serve  # the server imports the CLI modules
        if not 0 <= args.port <= 65535:
            raise ValueError('--port must be 0..65535')
        if (args.ledger is None) != (args.index is None):
            raise ValueError('--ledger and --index go together')
        if args.root is not None and args.ledger is None:
            raise ValueError('--root reads the sources of --ledger/--index; give them too')
        if args.no_ledger and args.ledger is not None:
            raise ValueError('--no-ledger and --ledger contradict each other; give one')
        bulk = (args.ledger, args.index, args.root) if args.ledger is not None else None
        auto = bulk is None and not args.no_ledger
        if auto:
            bulk = gui_ledger(find_project(getattr(args, 'project', None)))
        return serve(getattr(args, 'project', None), args.port, not args.no_browser, args.export_dir, bulk=bulk,
                     edit=args.edit, work_dir=args.work_dir, bulk_auto=auto), 0
    # agent context: the Nodes a View selects
    project = find_project(getattr(args, "project", None))
    return finish(args, project, get_agent_context(project, args.view_id, args.max_chars))
