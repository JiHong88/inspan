"""`inspan hook claude-pre-tool`: the Claude Code PreToolUse guard over approval and the design store.

agents/common.md tells a host AI never to approve its own change and never to write `.inspan/`. This hook makes the
host refuse such a tool call, or hand it to the person, before it runs:

- deny: an Edit/Write/MultiEdit/NotebookEdit of a file under `.inspan/` (but `.inspan/inputs/`, the person's source
  material) or of an `*.approval.json` file; a shell write into `.inspan/` or an approval file; `inspan … --approve` (the person's own terminal only); a pseudo-terminal wrapper around
  `inspan` (script, unbuffer, expect, pty.spawn, pexpect) or an `inspan` command that changes `CLAUDECODE` (the
  marker cli.apply.host_shell reads), which would defeat the terminal check and the audit field;
  `--non-interactive` on any `inspan` command but `approve`; a call to the GUI's decision routes (`/api/pending/`,
  `/api/deferred/`) or one carrying its `X-Inspan-Token`.
- ask: `inspan approve … --non-interactive`, the person line of a change to a value marked important, which the
  person confirms in Claude Code's own permission prompt; `git checkout|restore|rm|mv|…` of `.inspan/` paths and an
  interpreter or `find -exec|-delete` that names `.inspan/`, which may write the store outside Core.

Everything else passes without output. `--ai` under AI decision mode is not touched: the person turned that mode
on, and Core refuses it otherwise. The guard reads only the hook JSON on stdin, imports only the standard library
(it runs before every matched tool call), always exits 0, and fails open; the `permissions.deny` rules that
`adapter install claude --hook` writes still hold when `inspan` is missing from PATH.
"""
import fnmatch
import json
import os
import posixpath
import re
import shlex
import sys
from urllib.parse import unquote

MAX_INPUT = 1024 * 1024
EDIT_TOOLS = {'Edit': 'file_path', 'Write': 'file_path', 'MultiEdit': 'file_path', 'NotebookEdit': 'notebook_path'}

# `inspan` as a command word: at the start, after a blank, shell punctuation, quote, `=` or path separator; never
# the `.inspan` folder name.
_INSPAN = re.compile(r'(?:^|[\s;&|(`\'"/\\=])inspan(?:\.exe)?(?=$|[\s;&|)`\'"])')
_PTY = re.compile(r'(?:^|[\s;&|(`\'"/])(?:script|unbuffer|expect|faketty|ptyrun)(?=\s)|pty\.spawn|pexpect|openpty')
_GUI_DECISION = re.compile(r'/api/(?:pending|deferred)/|x-inspan-token', re.IGNORECASE)
_PYTHON_API = re.compile(r'(?:from|import)\s+inspan\b')
_STORE = re.compile(r'(?:^|[\s\'"=:/\\])\.inspan(?=$|[\s\'"/\\])')
_ASSIGNMENT = re.compile(r'[A-Za-z_][A-Za-z0-9_]*=')

WRAPPERS = {'time', 'command', 'builtin', 'nohup', 'sudo', 'doas', 'exec', 'nice', 'ionice', 'xargs', 'env', 'timeout'}
WRITERS = {'rm', 'rmdir', 'unlink', 'mv', 'cp', 'tee', 'touch', 'truncate', 'ln', 'install', 'rsync', 'dd', 'mkdir',
           'chmod', 'chown', 'shred', 'patch'}
IN_PLACE = {'sed', 'gsed', 'perl', 'ruby'}
INTERPRETERS = {'python', 'node', 'deno', 'bun', 'ruby', 'perl', 'php', 'osascript', 'pwsh'}
GIT_WRITES = {'checkout', 'restore', 'rm', 'mv', 'clean', 'apply', 'am', 'stash', 'reset'}
SHELLS = {'sh', 'bash', 'zsh', 'dash', 'ksh', 'fish'}

DENY_APPROVAL_WRITE = ('a host AI never writes an approval file. Ask the person to run `inspan approve` in their own '
                       'terminal or to approve in `inspan gui` (agents/common.md, section `approval`).')
ASK_API = ('this command calls Inspan\'s Python API directly, which can record an approval or write .inspan/ outside '
           'the CLI\'s checks; allow it only if you meant to.')
ASK_STORE = ('this command may change files under .inspan/ outside Inspan Core. The design model is written only by '
             'inspan change/apply (journaled and recoverable); allow it only if you meant to.')
DENY_STORE = ('files under .inspan/ are written only by Inspan Core. Write a Proposal and run `inspan change` '
              'instead (agents/common.md, section `canonical-model`).')
DENY_APPROVAL_FILE = ('a host AI never writes an approval file. Ask the person to run `inspan approve` in their own '
                      'terminal or to approve in `inspan gui` (agents/common.md, section `approval`).')
DENY_APPROVE = ('`--approve` is for the person in their own terminal; a host AI never runs it. Ask the person to run '
                'the printed command themselves, or to approve in `inspan gui`.')
DENY_PTY = ('a pseudo-terminal wrapper around inspan defeats the approval terminal check and records a false '
            '`approvedVia`. Stop and ask the person to approve in their own terminal or in `inspan gui`.')
DENY_NON_INTERACTIVE = ('`--non-interactive` records a person\'s decision without them; a host AI never passes it '
                        'here. Ask the person to run the command in their own terminal.')
DENY_GUI = ('`inspan gui` decisions are the person\'s: a host AI never calls its decision routes or uses its token. '
            'Ask the person to decide in the GUI.')
ASK_PERSON_LINE = ('the host AI wants to record YOUR approval (approvedVia non_interactive). Allow only if you said '
                   'yes to this exact change in this conversation and the --by name and --reason words are yours.')


def _option_given(words, option):
    """Whether `option` is among `words`, as argparse reads them: the whole name or any unambiguous-looking prefix
    of it of three characters or more (`--non-inter`), with or without `=value`."""
    for word in words:
        name = word.split('=', 1)[0]
        if name.startswith('--') and len(name) >= 3 and option.startswith(name):
            return True
    return False


def _subcommands(words):
    """The first non-option word after each `inspan` word (`inspan approve`, `python -m inspan approve`)."""
    found = []
    for index, word in enumerate(words):
        if re.fullmatch(r'inspan(?:\.exe)?', os.path.basename(word)):
            rest = iter(words[index + 1:])
            for word in rest:
                if word in ('--project', '--wait'):  # global options with a value
                    next(rest, None)
                elif not word.startswith('-'):
                    found.append(word)
                    break
    return found


def _tokens(command):
    """All shell words of `command`, quotes removed (`ins""pan` is `inspan`); None when it cannot be split."""
    parts = _parts(command)
    if parts is None:
        return None
    return [word for part in parts for word in part]


def _parts(command):
    """Simple commands of `command` (split at ; && || | & and new lines) as word lists, plus ['>', target] for each
    output redirection; None when it cannot be split (unbalanced quotes)."""
    lexer = shlex.shlex(command.replace('\n', ' ;\n'), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ''
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    parts, words, index = [], [], 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token or not set(token) <= set('();<>|&'):
            words.append(token)
            continue
        if '>' in token:
            if index < len(tokens):
                parts.append(['>', tokens[index]])
                index += 1
            if words and words[-1].isdigit():  # the descriptor of `2>`
                words.pop()
            continue
        if token in ('<', '<<', '<<<'):
            index += 1
            continue
        if words:
            parts.append(words)
        words = []
    if words:
        parts.append(words)
    return parts


def _head(words):
    """(command name, its arguments) of one simple command, assignments and wrappers (sudo, env, timeout …) taken
    off with their own options."""
    while words:
        name = os.path.basename(words[0])
        if _ASSIGNMENT.match(words[0]):
            words = words[1:]
        elif name in WRAPPERS:
            words = words[1:]
            while words and (words[0].startswith('-') or _ASSIGNMENT.match(words[0])
                             or re.fullmatch(r'\d+(?:\.\d+)?[smhd]?', words[0])):
                words = words[1:]
        else:
            return name, words[1:]
    return '', []


def _normal(path):
    """`path` with `\\` as `/` and `.`/`..` steps resolved, so `.inspan/inputs/../model` is `.inspan/model`."""
    return posixpath.normpath(path.replace('\\', '/')) if path else path


_INPUTS = re.compile(r'\.inspan[\\/]+inputs(?:$|[\\/])')


def _names_store(word):
    """Whether `word` names `.inspan` or a path through it, also as a glob (`.insp*/model`); never one through
    `.inspan/inputs/`, the person's source material."""
    if _INPUTS.search(_normal(word)):
        return False
    if _STORE.search(' ' + word):
        return True
    return any(set(part) & set('*?[') and fnmatch.fnmatch('.inspan', part) for part in re.split(r'[\\/]+', word))


def _names_approval(word):
    return word.rstrip('\'"').endswith('.approval.json')


def _store_decision(command, depth=0):
    """'deny', 'ask' or None for a shell command that may write `.inspan/`."""
    if not (_STORE.search(command) or '.approval.json' in command or 'insp' in command):
        return None
    parts = _parts(command)
    if parts is None:
        return 'ask' if _STORE.search(command) else None
    decision, inside = None, False
    for words in parts:
        if words[0] == '>':
            if _names_store(words[1]) or inside:
                return 'deny'
            if _names_approval(words[1]):
                return 'deny-approval'
            continue
        name, rest = _head(words)
        if name in ('cd', 'pushd'):
            inside = inside or any(_names_store(word) for word in rest)
            continue
        named = inside or any(_names_store(word) for word in rest)
        if name in WRITERS and rest and _names_approval(rest[-1]):
            return 'deny-approval'
        if name == 'find' and any(w in ('-delete', '-exec', '-execdir') for w in rest) and any(
                'insp' in w for w in rest):
            found = 'ask'
        elif name in SHELLS and '-c' in rest and depth < 3:
            inner = rest[rest.index('-c') + 1:rest.index('-c') + 2]
            found = _store_decision(inner[0], depth + 1) if inner else None
        elif name == 'eval' and depth < 3:
            found = _store_decision(' '.join(rest), depth + 1)
        elif not named:
            found = None
        elif name in WRITERS:
            found = 'deny'
        elif name in IN_PLACE and any(word.startswith(('-i', '--in-place')) for word in rest):
            found = 'deny'
        elif name == 'git' and any(word in GIT_WRITES for word in rest):
            found = 'ask'
        elif name.rstrip('0123456789.') in INTERPRETERS:
            found = 'ask'
        elif name == 'find' and any(word in ('-delete', '-exec', '-execdir') for word in rest):
            found = 'ask'
        else:
            found = None
        if found in ('deny', 'deny-approval'):
            return found
        decision = decision or found
    return decision


def bash_decision(command):
    """(decision, reason) for a Bash command, or None to let it run."""
    if _GUI_DECISION.search(command) or _GUI_DECISION.search(unquote(command)):  # also %70ending
        return 'deny', DENY_GUI
    tokens = _tokens(command)
    plain = ' '.join(tokens) if tokens is not None else command
    if _INSPAN.search(command) or _INSPAN.search(plain):
        words = tokens if tokens is not None else command.split()
        if _PTY.search(command) or _PTY.search(plain):
            return 'deny', DENY_PTY
        if 'CLAUDECODE' in command:  # unsetting the marker Core reads to refuse a host AI's terminal
            return 'deny', DENY_PTY
        if any(word.split('=', 1)[0] == '--approve' for word in words):
            return 'deny', DENY_APPROVE
        if _option_given(words, '--non-interactive'):
            if 'approve' in _subcommands(words):
                return 'ask', ASK_PERSON_LINE
            return 'deny', DENY_NON_INTERACTIVE
    store = _store_decision(command)
    if store:
        return 'deny' if store.startswith('deny') else store, {
            'deny': DENY_STORE, 'deny-approval': DENY_APPROVAL_WRITE, 'ask': ASK_STORE}[store]
    if _PYTHON_API.search(command):
        return 'ask', ASK_API
    return None


def edit_decision(path):
    """(decision, reason) for an edit tool writing `path`, or None."""
    if not isinstance(path, str) or not path:
        return None
    parts = _normal(path).split('/')
    if '.inspan' in parts[:-1]:
        below = parts[len(parts) - 1 - parts[::-1].index('.inspan') + 1:]
        if below[:1] != ['inputs'] or len(below) < 2:
            return 'deny', DENY_STORE
    if parts[-1].endswith('.approval.json'):
        return 'deny', DENY_APPROVAL_FILE
    return None


def decide(payload):
    """(decision, reason) for one PreToolUse payload, or None."""
    if not isinstance(payload, dict):
        return None
    tool, given = payload.get('tool_name'), payload.get('tool_input')
    if not isinstance(given, dict):
        return None
    if tool == 'Bash':
        command = given.get('command')
        return bash_decision(command) if isinstance(command, str) else None
    if tool in EDIT_TOOLS:
        return edit_decision(given.get(EDIT_TOOLS[tool]))
    return None


def guard_output(decision, reason):
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': decision,
                                   'permissionDecisionReason': f'Inspan: {reason}'}}


def run(stdin=None, stdout=None):
    """Hook entry point: always returns 0 and writes nothing to stderr (except with INSPAN_DEBUG)."""
    try:
        stream = stdin if stdin is not None else sys.stdin.buffer
        data = stream.read(MAX_INPUT + 1)
        if isinstance(data, str):
            data = data.encode('utf-8')
        if not data or len(data) > MAX_INPUT:
            return 0
        found = decide(json.loads(data.decode('utf-8')))
        if found:
            out = stdout if stdout is not None else sys.stdout
            out.write(json.dumps(guard_output(*found)) + '\n')
            out.flush()
    except Exception:  # noqa: BLE001 - a hook must never fail the tool call on its own error
        if os.environ.get('INSPAN_DEBUG'):
            import traceback
            traceback.print_exc()
    return 0
