"""Installable CLI; model logic and safety checks stay in the Core APIs.

This module builds the parser from the command modules (setup, intake, bulk, apply, check, finish, fix, history, query,
render; imported as cli_<name>), dispatches a parsed command to its module and owns main(): the exit codes,
the error envelope on stderr, the read wait and the warning of a write command that found `.inspan` outside the
Git worktree it runs in (`outside_worktree`). What the command modules share lives in cli/common.py.
"""

import argparse
from copy import copy
import difflib
import json
import os
from pathlib import Path
import sys
import traceback

from .. import __version__
from . import apply as cli_apply
from . import answers as cli_answers
from . import audit as cli_audit
from . import bulk as cli_bulk
from . import check as cli_check
from . import finish as cli_finish
from . import fix as cli_fix
from . import history as cli_history
from . import intake as cli_intake
from . import query as cli_query
from . import render as cli_render
from . import setup as cli_setup
from .common import (HANDLED_ERRORS, OutputError, StdoutClosed, StepError, emit, error_envelope, print_json,
                     with_action)
from ..code.git_read import repository_layout
from ..code.merge_guard import run_post_merge
from ..core.model_store import set_default_wait
from ..core.project import MODEL_DIR, find_project, program_name

# Names other modules and tests import from here; each is defined in the module that uses it.
from .apply import (CHANGE_APPROVAL, OBSERVE_INCOMPLETE, PREPARED_KINDS, approval_at_terminal,  # noqa: F401
                        approve_request, describe_request, observe_after)
from .check import UNMAPPED, summarize_unmapped  # noqa: F401
from .common import (LARGE_OUTPUTS, MAX_JSON_DEPTH, CLIError, emit_output, encode_json, node_ref,  # noqa: F401
                         write_output_bytes)
from .history import review_assessment  # noqa: F401
from .query import COMPACT_FIELDS  # noqa: F401


DESCRIPTION = "Inspan: JSON design model and safe change pipeline (Proposal -> compile -> prepare -> approve -> apply)."
# Without --wait, a command that only reads the store (get, edges, validate-proposal, compile, prepare, ...) retries a
# gate held by a writer for READ_WAIT seconds; a parallel apply no longer fails it at once. Commands that write the
# store (and the GUI server, whose client retries reads itself) keep failing at once, as before.
READ_WAIT = 10.0
IMMEDIATE_COMMANDS = frozenset({'apply', 'change', 'recover', 'init', 'gui', 'adapter', 'finish', 'fix'})
# Every command in --help order, with the module that defines it (PARSERS) and runs it (run).
COMMANDS = (
    ("init", cli_setup), ("ingest", cli_intake), ("interview", cli_intake), ("scan", cli_intake), ("bulk", cli_bulk),
    ("answers", cli_answers),
    ("audit", cli_audit),
    ("agent", cli_setup), ("adapter", cli_setup), ("hook", cli_setup), ("guard", cli_setup),
    ("compile", cli_apply), ("prepare", cli_apply), ("apply", cli_apply), ("change", cli_apply), ("approve", cli_apply),
    ("recover", cli_apply), ("rollback", cli_apply), ("delete", cli_apply), ("restore", cli_apply),
    ("trash", cli_query), ("erasure", cli_query),
    ("validate", cli_check), ("repair", cli_check), ("validate-proposal", cli_check), ("quality", cli_check),
    ("config", cli_query), ("content-schemas", cli_query),
    ("log", cli_history), ("trace", cli_history), ("diff", cli_history), ("export", cli_history),
    ("impact-review", cli_history),
    ("change-review", cli_history), ("decisions", cli_history), ("important", cli_history),
    ("git", cli_history), ("artifact-observation", cli_history),
    ("list", cli_query), ("get", cli_query), ("edge", cli_query), ("types", cli_query), ("schema", cli_query),
    ("view", cli_query), ("views", cli_query),
    ("render", cli_render), ("report", cli_render), ("gui", cli_setup),
    ("artifact", cli_query), ("artifacts", cli_query), ("search", cli_query), ("edges", cli_query),
    ("references", cli_query), ("restructure-context", cli_query), ("related", cli_query), ("impact", cli_query),
    ("code-targets", cli_query), ("rules", cli_query),
    ("drift", cli_check), ("implementation-check", cli_check), ("open-items", cli_check), ("finish", cli_finish),
    ("fix", cli_fix),
    ("test-run", cli_history), ("context", cli_query),
)
COMMAND_MODULES = dict(COMMANDS)
# Left out of the command list of `inspan --help` (named in its epilog instead): no role brief, the lite flow or an
# eval asks for them. They still run and keep their own `inspan <command> --help` (docs/cli.md).
HIDDEN_COMMANDS = ("ingest", "interview", "hook", "edge", "render", "report", "artifact",
                   "restructure-context", "related")


class Parser(argparse.ArgumentParser):
    """argparse with a `hint:` line under each usage error (usage_hint), and unrecognized arguments reported by the
    subcommand that was given them (its usage, not the top-level one). Subcommand parsers are this class too."""

    def parse_args(self, args=None, namespace=None):
        parsed, extras = self.parse_known_args(args, namespace)
        if extras:
            command_parser(self, parsed).error('unrecognized arguments: ' + ' '.join(extras))
        return parsed

    def parse_known_args(self, args=None, namespace=None):
        previous_separator = getattr(self, '_argv_separator_consumed', False)
        self._argv_separator_consumed = False
        try:
            parsed, extras = super().parse_known_args(args, namespace)
            # Older argparse leaves a trailing '*' positional unconsumed when options follow an earlier
            # positional. The explicit separator still assigns its tail to finish/fix's recorded command.
            if '--' in extras and any(action.dest == 'argv' and not action.option_strings and action.nargs == '*'
                                     for action in self._actions):
                separator = extras.index('--')
                parsed.argv.extend(extras[separator + 1:])
                extras = extras[:separator]
            return parsed, extras
        finally:
            self._argv_separator_consumed = previous_separator

    def _get_values(self, action, arg_strings):
        # Older argparse strips '--' in each positional's conversion. Track its first consumption so
        # a literal separator in the recorded command survives, but a first separator inside argv does not.
        if (not action.option_strings and action.dest != 'argv'
                and action.nargs not in (argparse.PARSER, argparse.REMAINDER) and '--' in arg_strings):
            self._argv_separator_consumed = True
        if (action.dest == 'argv' and not action.option_strings and action.nargs == '*'
                and self._argv_separator_consumed and '--' in arg_strings and arg_strings[0] != '--'):
            remainder = copy(action)
            remainder.nargs = argparse.REMAINDER
            values = super()._get_values(remainder, arg_strings)
            for value in values:
                self._check_value(action, value)
            return values
        return super()._get_values(action, arg_strings)

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(USAGE_ERROR, f'{self.prog}: error: {message}\nhint: {usage_hint(self, message)}\n')


def command_parser(top, parsed):
    """The deepest subcommand parser `parsed` went through (`inspan agent show`), else `top`."""
    current = top
    while True:
        action = next((item for item in current._actions if isinstance(item, argparse._SubParsersAction)), None)
        name = None if action is None else getattr(parsed, action.dest, None)
        if name not in (action.choices if action is not None else {}):
            return current
        current = action.choices[name]


def usage_hint(parser, message):
    """The next step after a usage error: what --project takes, the nearest command name, else the command's help."""
    if '--project' in message and 'expected one argument' in message:
        return ('--project takes the application folder (e.g. --project .); without it the project is found from the '
                'working directory')
    if 'invalid choice' in message and ' ' not in parser.prog:  # the command name itself
        given = message.split("invalid choice: ", 1)[1].split("'")[1] if "invalid choice: '" in message else ''
        near = difflib.get_close_matches(given, list(COMMAND_MODULES), n=2)
        return (f"did you mean {' or '.join(near)}? " if near else '') + f'{parser.prog} --help lists the commands'
    return f'{parser.prog} --help lists its arguments and options'


def option_arity(cli):
    """{option string: how many value words it takes} over `cli` and every subcommand parser (the most any one
    takes, for a name two commands share)."""
    arity, parsers = {}, [cli]
    while parsers:
        current = parsers.pop()
        for action in current._actions:
            if isinstance(action, argparse._SubParsersAction):
                parsers.extend(action.choices.values())
                continue
            count = (action.nargs if isinstance(action.nargs, int) else 0 if action.nargs == 0 else
                     1 if action.nargs in (None, '?') else 1)
            for name in action.option_strings:
                arity[name] = max(arity.get(name, 0), count)
    return arity


def joined_options(raw, arity=None):
    """The first word of `raw` that is several options passed as one argument (`--bind a=K --bind b=K`): it starts with
    --NAME and holds whitespace, its first part (before the first whitespace) holds no `=` (`--reason=Keep the rows`
    is one option and its value) and either names an option (`arity`, from `option_arity`; `--bind a=K` alone) or a
    later part starts with `--` too. A word an option takes as its value is never one: the word after an option that
    takes one, and the words of an option that takes several (`--evidence REF DESC`, `--confirm-edge E BECAUSE`). A
    shell variable holding options is one word in zsh (no word splitting) and in any quoted "$VAR"; argparse then
    reads it as a positional. None when there is none; words after a bare `--` (a test command) are never read."""
    arity = arity or {}
    skip = 0
    for index, word in enumerate(raw):
        if word == '--':
            return None
        if skip:
            skip -= 1
            continue
        if word in arity:
            skip = max(arity[word] - 1, 0) if arity[word] > 1 else 0
        previous = raw[index - 1] if index else ''
        if not (word.startswith('--') and len(word) > 2 and word[2].isalpha() and any(c.isspace() for c in word)):
            continue
        if previous.startswith('-') and '=' not in previous:
            continue  # the value of the option before it
        head, *rest = word.split()
        if '=' in head:
            continue
        if head in arity or any(part.startswith('--') for part in rest):
            return word
    return None


JOINED_HINT = ('several options were passed as one argument (a shell variable holding them is one word in zsh, and '
               'in any quoted "$VAR"): pass each option and value as its own word, e.g. an array B=(--bind a=K '
               '--bind b=K) used as "${B[@]}", or write the options out')


def parser():
    program = program_name()
    cli = Parser(prog=program, description=DESCRIPTION,
                                  epilog=f"Less common commands, not listed above: {', '.join(HIDDEN_COMMANDS)}. "
                                         f"See '{program} <command> --help' for each command.")
    cli.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    project = Parser(add_help=False)
    # A separate dest lets main() reject two different values instead of letting the later one win.
    project.add_argument("--project", dest="subproject", metavar="PROJECT", type=Path, default=argparse.SUPPRESS,
                         help="application directory or .inspan (default: search parents)")
    cli.add_argument("--project", type=Path, default=argparse.SUPPRESS,
                     help="application directory or .inspan")
    for owner in (project, cli):
        owner.add_argument("--wait", type=float, default=argparse.SUPPRESS, metavar="SECONDS",
                           help=f"retry a busy project gate for up to SECONDS before STORE_BUSY (default: {READ_WAIT:g} "
                                "for commands that only read the store, 0 for apply, change, recover, init, gui, adapter, "
                                "finish, fix, record, change-review accept, decisions ack, important keep and config "
                                "loop-mode|ai-decides; config ai.writeWait, when set, for apply, change, recover, finish, "
                                "fix, record, accept, ack and keep)")
    commands = cli.add_subparsers(dest="command", required=True, metavar="<command>")
    for name, module in COMMANDS:
        module.PARSERS[name](commands, project)
    for line in [line for line in commands._choices_actions if line.dest in HIDDEN_COMMANDS]:
        commands._choices_actions.remove(line)  # its one-line help moves to the command's own --help
        hidden = commands.choices[line.dest]
        hidden.description = hidden.description or line.help
    return cli


def select_project(args):
    """Reject two different --project values instead of letting the later one win silently."""
    outer, inner = getattr(args, "project", None), getattr(args, "subproject", None)

    def store(path):
        # resolve() like find_project, so `app` and `app/x/..` (or a symlink) name one store.
        path = path.expanduser().absolute().resolve()
        return path if path.name == MODEL_DIR else path / MODEL_DIR

    if outer is not None and inner is not None and store(outer) != store(inner):
        raise ValueError(f"--project specified twice with different values: {outer} and {inner}")
    return inner if inner is not None else outer


def default_wait(args):
    """--wait when it is not given: READ_WAIT for a command that only reads the store, 0 for one that writes it."""
    if args.command in IMMEDIATE_COMMANDS or args.command == 'audit':
        return 0.0
    if any(value in ('record', 'accept', 'ack', 'keep') for name, value in vars(args).items() if name.endswith('_command')):
        return 0.0
    if args.command == 'config' and getattr(args, 'loop_mode', None) in ('on', 'off'):
        return 0.0  # config loop-mode|ai-decides on|off apply an update_config change
    return READ_WAIT


def writes(args):
    """Whether a command writes the store (`default_wait` is 0 for it), an approval or an output file it was given
    (`--out`, `--suggest-out`, `--draft-out`, ...)."""
    return (default_wait(args) == 0.0 or args.command == 'approve'
            or any(value is not None for name, value in vars(args).items() if name == 'out' or name.endswith('_out')))


def outside_worktree(args):
    """The warning ({code, message}) of a write command (`writes`) that found `.inspan` by searching the parents
    of the current folder, outside the Git worktree the current folder is in; else None.

    A Git worktree nested in the application (`.claude/worktrees/<name>`) has no `.inspan` while the design is
    not committed on its branch, so the search goes up to the parent checkout's: the command then works on that
    model and that application folder, and sees none of the worktree's files. Nothing is refused. No warning
    with --project (the caller chose), from the application folder itself, outside Git, or for a command that
    resolves no project (init, the input commands)."""
    if (args.project is not None or args.command == 'init' or COMMAND_MODULES[args.command] in (cli_intake, cli_bulk)
            or not writes(args)):
        return None
    try:
        store, here = find_project(), Path.cwd().resolve()
        if here == store.parent:
            return None  # `.inspan` lies in the current folder: no worktree boundary between them
        top = repository_layout(here)['repo']
    except (ValueError, OSError):  # no project, or no readable Git worktree here
        return None
    app = store.parent
    if app == top or top in app.parents:
        return None
    return {'code': 'PROJECT_OUTSIDE_WORKTREE',
            'message': f'{store} was found by searching the parent folders and is outside the Git worktree of the '
                       f'current folder ({top}): this command works on that model and on the files of {app}, not on '
                       'the files of this worktree. This worktree has no .inspan of its own (most likely the design '
                       'is not committed on its branch): link the code written here after the merge, in that '
                       'checkout, or name a model with --project'}


# Commands whose dict result a driver (an orchestrator or a loop) branches on: main() adds `exitCode` (the process
# status) as the last key of their stdout JSON. Documents that are saved and read back (get, context, compile,
# prepare, approve, rollback, delete, restore, export, ...) never carry it: prepare's output is what approve hashes.
EXIT_CODE_COMMANDS = frozenset({'change', 'apply', 'recover', 'finish', 'fix', 'open-items', 'validate',
                                'implementation-check', 'decisions', 'answers', 'audit'})


def driver_result(args):
    """Whether the stdout JSON of this command is a driver result (EXIT_CODE_COMMANDS, artifact-observation record,
    config loop-mode|ai-decides|migration)."""
    if args.command in EXIT_CODE_COMMANDS:
        return True
    if args.command == 'artifact-observation':
        return getattr(args, 'observation_command', None) == 'record'
    return args.command == 'config' and getattr(args, 'setting', None) in ('loop-mode', 'ai-decides', 'migration')


def with_exit_code(args, result, status):
    """`result` with `exitCode` last when it is a driver result printed as JSON (never text or JSON Lines)."""
    if isinstance(result, dict) and driver_result(args):
        return {**{key: value for key, value in result.items() if key != 'exitCode'}, 'exitCode': status}
    return result


def error_output(error, status):
    """The stderr JSON of a failed command: the error object and the process status."""
    return {"error": error, "exitCode": status}


# Process statuses beside 0-5 (docs/cli.md 출력·종료 코드): argparse usage errors print plain text, not an error
# envelope, so only their status sets them apart; a retryable error (ERROR_ACTIONS `retryable`) gives a shell loop
# "run the same command again" without reading stderr. Every other refused command is 2.
USAGE_ERROR = 64  # EX_USAGE
RETRY_LATER = 75  # EX_TEMPFAIL


def error_status(error):
    """The process status of a refused command's error object: RETRY_LATER when it is retryable, else 2."""
    return RETRY_LATER if error.get("retryable") else 2


# Commands that take config ai.writeWait as their --wait when it is not given (write_wait); init, gui and adapter never
# do (the GUI server would hold its HTTP requests for the wait).
WRITE_WAIT_COMMANDS = frozenset({'apply', 'change', 'recover', 'finish', 'fix'})
WRITE_WAIT_SUBCOMMANDS = ('record', 'accept', 'ack', 'keep')


def write_wait(args):
    """Config ai.writeWait (seconds, 0..120) for a write command without --wait (WRITE_WAIT_COMMANDS, or a record,
    accept, ack or keep subcommand), else None. The project's config.json is read without the gate; any read error is
    ignored (the command then fails or waits as before)."""
    subcommand = any(value in WRITE_WAIT_SUBCOMMANDS for name, value in vars(args).items() if name.endswith('_command'))
    if args.command in ('init', 'gui', 'adapter') or (args.command not in WRITE_WAIT_COMMANDS and not subcommand):
        return None
    try:
        config = json.loads((find_project(args.project) / 'config.json').read_bytes())
        value = config['ai']['writeWait']
    except Exception:  # noqa: BLE001 - no project, no config, no setting: the default stays
        return None
    return float(value) if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 120 else None


def run(args):
    wait = getattr(args, "wait", None)
    if wait is None:
        wait = default_wait(args)
        if wait == 0.0:
            wait = write_wait(args) or 0.0
    set_default_wait(wait)
    return COMMAND_MODULES[args.command].run(args)


def stdout_closed():
    """Exit like a process killed by SIGPIPE, without an error envelope.

    stdout is pointed at the null device so the interpreter's final flush cannot print
    "Exception ignored ... BrokenPipeError". An embedded stdout without a descriptor is left alone.
    """
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, sys.stdout.fileno())
        finally:
            os.close(devnull)
    except (OSError, ValueError, AttributeError):
        pass
    return 141


def main(argv=None):
    raw = sys.argv[1:] if argv is None else list(argv)
    if raw[:2] == ["hook", "claude-pre-tool"]:
        from ..ai import claude_guard
        return claude_guard.run()
    if raw[:1] == ["hook"] and raw[1:2] in (["claude-post-edit"], ["claude-session-start"], ["claude-prompt"]):
        from ..ai.claude_hook import run_hook
        return run_hook(raw[1])
    if raw[:2] == ["hook", "git-post-merge"]:
        return run_post_merge(raw[2:])
    joined = joined_options(raw, option_arity(parser()))
    if joined is not None:
        shown = joined if len(joined) <= 80 else joined[:77] + '...'
        print_json(error_output(with_action({"code": "INVALID_INPUT", "message": f"{shown!r}: {JOINED_HINT}"}), 2),
                   sys.stderr)
        return 2
    args = parser().parse_args(argv)
    if args.command == "hook":
        if args.hook_name == "git-post-merge":
            # A global --project before `hook` names the project; nothing else is read.
            project = getattr(args, "project", None)
            return run_post_merge(["--project", str(project)] if project is not None else [])
        # Global options before `hook` are accepted and ignored; the hook resolves its project from stdin.
        from ..ai.claude_hook import run_hook
        return run_hook(args.hook_name)
    try:
        args.project = select_project(args)
        warning = outside_worktree(args)
        if warning is not None:  # one line on stderr; stdout stays the command's own output
            print_json({'warning': warning}, sys.stderr)
        result, status = run(args)
        emit(with_exit_code(args, result, status))
        return status
    except StdoutClosed:
        return stdout_closed()
    except KeyboardInterrupt:
        print_json(error_output(with_action({"code": "INTERRUPTED", "message": "interrupted by the user"}), 130),
                   sys.stderr)
        return 130
    except OutputError as exc:
        # The Core finished; report the result and the file failure separately.
        try:
            emit(with_exit_code(args, exc.result, 2))
        except StdoutClosed:
            stdout_closed()
        print_json(error_output(with_action({"code": "OUTPUT_WRITE_FAILED", "message": str(exc)}), 2), sys.stderr)
        return 2
    except StepError as exc:
        status = error_status(exc.error)
        try:
            emit(with_exit_code(args, exc.result, status))
        except StdoutClosed:
            stdout_closed()
        print_json(error_output(exc.error, status), sys.stderr)
        return status
    except HANDLED_ERRORS as exc:
        error = error_envelope(exc)
        print_json(error_output(error, error_status(error)), sys.stderr)
        return error_status(error)
    except Exception as exc:
        # Unexpected failures must not look like validation failures (exit 1) or print a bare traceback.
        if os.environ.get("INSPAN_DEBUG"):
            traceback.print_exc()
        print_json(error_output(with_action({"code": "INTERNAL_ERROR", "message": str(exc),
                                             "type": type(exc).__name__}), 3), sys.stderr)
        return 3
    finally:
        # The read default (READ_WAIT) is per command: an embedding process's later Core calls fail at once again.
        set_default_wait(0.0)


if __name__ == "__main__":
    raise SystemExit(main())
