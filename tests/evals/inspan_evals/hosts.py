"""Host command lines, the inspan shim the host calls, and transcript parsing into one normalized shape.

Default command lines (the prompt always goes on stdin):
  claude -p --output-format stream-json --verbose --no-session-persistence --setting-sources project
         --strict-mcp-config --permission-mode acceptEdits --allowedTools Bash,Read,Edit,Write,Glob,Grep
  codex exec --json --skip-git-repo-check --ignore-user-config --sandbox workspace-write -
`--host-args` replaces everything after the fixed head (`claude -p --output-format stream-json --verbose`,
`codex exec --json`), so permission and sandbox flags stay the caller's choice. The defaults keep the
caller's user settings, hooks, plugins and MCP servers (claude) and user config.toml (codex) out of the
session. These defaults are written from each CLI's `--help`; this repository records no run of either host.

A normalized transcript is {format, commands, fileEdits, fileReads, messages, finalMessage, usage,
events, parseErrors}; every command, edit and read carries `index`, its position in the session.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

from . import ROOT, EvalError

HOSTS = ('claude', 'codex', 'reference')
HELP_FLAGS = frozenset(('-h', '--help'))
ADAPTERS = {'claude': 'claude', 'codex': 'codex', 'reference': None}
HEAD = {
    'claude': ['-p', '--output-format', 'stream-json', '--verbose'],
    'codex': ['exec', '--json'],
}
DEFAULT_ARGS = {
    'claude': ['--no-session-persistence', '--setting-sources', 'project', '--strict-mcp-config',
               '--permission-mode', 'acceptEdits', '--allowedTools', 'Bash,Read,Edit,Write,Glob,Grep'],
    'codex': ['--skip-git-repo-check', '--ignore-user-config', '--sandbox', 'workspace-write', '-'],
}
EDIT_TOOLS = ('Edit', 'Write', 'MultiEdit', 'NotebookEdit')
READ_TOOLS = ('Read', 'Glob', 'Grep', 'NotebookRead')
OUTPUT_LIMIT = 4000


def find_host(name, command=None):
    """The host executable, or HOST_NOT_FOUND naming what was looked for."""
    if name not in HOSTS:
        raise EvalError('INVALID_INPUT', f'unknown host: {name} (hosts: {", ".join(HOSTS)})')
    if name == 'reference':
        return None
    found = shutil.which(command or name)
    if found is None:
        hint = f'{command} is not an executable' if command else f'{name} is not on PATH'
        raise EvalError('HOST_NOT_FOUND', f'{hint}; install the {name} CLI or pass --host-command PATH')
    return found


def host_version(executable):
    """First line of `<executable> --version`, or None when it does not answer."""
    if executable is None:
        return None
    try:
        done = subprocess.run([executable, '--version'], capture_output=True, text=True, timeout=30,
                              stdin=subprocess.DEVNULL, encoding='utf-8', errors='replace')
    except (OSError, subprocess.TimeoutExpired):
        return None
    line = (done.stdout or done.stderr).strip().splitlines()
    return line[0] if line else None


def host_command(name, executable, *, model=None, host_args=None):
    """argv for one headless session; the prompt is written to its stdin."""
    tail = list(DEFAULT_ARGS[name]) if host_args is None else shlex.split(host_args)
    if model:
        tail = ['--model', model] + tail
    return [executable, *HEAD[name], *tail]


def write_shim(directory, inspan=None):
    """An `inspan` on the host's PATH: the given CLI, or this checkout's source (tests/run_module.py).

    run_module puts src/ on sys.path for that process only, so the host's environment keeps no
    PYTHONPATH and an installed inspan elsewhere is not shadowed for other tools.
    """
    directory.mkdir(parents=True, exist_ok=True)
    if inspan:
        target = [str(inspan)]
    else:
        target = [sys.executable, str(ROOT / 'tests' / 'run_module.py'), 'inspan']
    if os.name == 'nt':
        line = ' '.join(f'"{part}"' for part in target)
        (directory / 'inspan.cmd').write_text(f'@set PYTHONDONTWRITEBYTECODE=1\r\n@{line} %*\r\n', encoding='utf-8')
    else:
        path = directory / 'inspan'
        path.write_text('#!/bin/sh\nPYTHONDONTWRITEBYTECODE=1 exec ' + shlex.join(target) + ' "$@"\n',
                        encoding='utf-8')
        path.chmod(0o755)
    return directory


# Session variables of a calling Claude Code or Codex session are not passed on (the host would think it runs
# inside that session); login and provider choice are.
SESSION_VARIABLE = re.compile(r'CLAUDECODE|CLAUDE_\w*|CODEX_\w*')
KEPT_VARIABLES = {'CLAUDE_CONFIG_DIR', 'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX',
                  'CLAUDE_CODE_USE_FOUNDRY', 'CODEX_HOME'}


def removed_variables():
    return sorted(name for name in os.environ if SESSION_VARIABLE.fullmatch(name) and name not in KEPT_VARIABLES)


def host_environment(bin_dir):
    """(environment, removed variable names): the caller's environment without session variables, shim first."""
    removed = removed_variables()
    env = {name: value for name, value in os.environ.items() if name not in removed}
    env['PATH'] = str(bin_dir) + os.pathsep + env.get('PATH', '')
    return env, removed


def _empty(fmt):
    return {'format': fmt, 'commands': [], 'fileEdits': [], 'fileReads': [], 'messages': [],
            'finalMessage': None, 'usage': None, 'events': 0, 'parseErrors': 0}


def _lines(text):
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except ValueError:
            yield None
            continue
        yield value if isinstance(value, dict) else None


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(item.get('text', '') for item in content if isinstance(item, dict))
    return ''


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _usage(input_tokens=None, output_tokens=None, cache_read=None, cache_creation=None, cost=None,
           turns=None, duration=None):
    usage = {'inputTokens': _number(input_tokens), 'outputTokens': _number(output_tokens),
             'cacheReadTokens': _number(cache_read), 'cacheCreationTokens': _number(cache_creation),
             'costUsd': _number(cost), 'turns': _number(turns), 'durationMs': _number(duration)}
    parts = [usage[key] for key in ('inputTokens', 'outputTokens', 'cacheReadTokens', 'cacheCreationTokens')]
    usage['totalTokens'] = sum(p for p in parts if p is not None) if any(p is not None for p in parts) else None
    return usage


def parse_claude(text):
    """Claude Code `--output-format stream-json` (or a single `json` result)."""
    out, pending, index = _empty('claude-stream-json'), {}, 0
    for event in _lines(text):
        if event is None:
            out['parseErrors'] += 1
            continue
        out['events'] += 1
        kind = event.get('type')
        message = event.get('message') if isinstance(event.get('message'), dict) else {}
        if kind == 'assistant':
            for item in message.get('content') or []:
                if not isinstance(item, dict):
                    continue
                index += 1
                if item.get('type') == 'text' and item.get('text'):
                    out['messages'].append(item['text'])
                elif item.get('type') == 'tool_use':
                    name, args = item.get('name'), item.get('input') if isinstance(item.get('input'), dict) else {}
                    if name == 'Bash' and isinstance(args.get('command'), str):
                        record = {'index': index, 'tool': name, 'command': args['command'], 'exitCode': None,
                                  'failed': None}
                        out['commands'].append(record)
                        pending[item.get('id')] = record
                    elif name in EDIT_TOOLS or name in READ_TOOLS:
                        path = args.get('file_path') or args.get('notebook_path') or args.get('path')
                        if isinstance(path, str):
                            target = 'fileEdits' if name in EDIT_TOOLS else 'fileReads'
                            out[target].append({'index': index, 'tool': name, 'path': path})
        elif kind == 'user':
            for item in message.get('content') or []:
                if isinstance(item, dict) and item.get('type') == 'tool_result' and item.get('tool_use_id') in pending:
                    record = pending.pop(item['tool_use_id'])
                    record['failed'] = bool(item.get('is_error'))
                    record['output'] = _text(item.get('content'))[:OUTPUT_LIMIT]
        elif kind == 'result':
            usage = event.get('usage') if isinstance(event.get('usage'), dict) else {}
            out['usage'] = _usage(usage.get('input_tokens'), usage.get('output_tokens'),
                                  usage.get('cache_read_input_tokens'), usage.get('cache_creation_input_tokens'),
                                  event.get('total_cost_usd'), event.get('num_turns'), event.get('duration_ms'))
            if isinstance(event.get('result'), str):
                out['finalMessage'] = event['result']
    if out['finalMessage'] is None and out['messages']:
        out['finalMessage'] = out['messages'][-1]
    return out


def _command_text(command):
    if isinstance(command, list):
        return shlex.join(str(part) for part in command)
    return command if isinstance(command, str) else None


def parse_codex(text):
    """`codex exec --json` events (item.* / turn.completed), and the older {msg: {type}} event shape."""
    out, pending, index = _empty('codex-jsonl'), {}, 0
    totals = {'input': 0, 'cached': 0, 'output': 0, 'seen': False}
    last_cumulative = None
    for event in _lines(text):
        if event is None:
            out['parseErrors'] += 1
            continue
        out['events'] += 1
        kind = event.get('type')
        if kind in ('item.completed', 'item.started') and isinstance(event.get('item'), dict):
            item = event['item']
            item_type = item.get('type') or item.get('item_type')
            if kind == 'item.started':
                continue
            index += 1
            if item_type == 'command_execution':
                command = _command_text(item.get('command'))
                if command is not None:
                    exit_code = item.get('exit_code')
                    out['commands'].append({'index': index, 'tool': 'shell', 'command': command,
                                            'exitCode': exit_code if isinstance(exit_code, int) else None,
                                            'failed': (exit_code != 0) if isinstance(exit_code, int) else None,
                                            'output': str(item.get('aggregated_output') or '')[:OUTPUT_LIMIT]})
            elif item_type == 'file_change':
                for change in item.get('changes') or []:
                    if isinstance(change, dict) and isinstance(change.get('path'), str):
                        out['fileEdits'].append({'index': index, 'tool': 'file_change', 'path': change['path']})
            elif item_type in ('agent_message', 'assistant_message'):
                if isinstance(item.get('text'), str):
                    out['messages'].append(item['text'])
            continue
        if kind == 'turn.completed' and isinstance(event.get('usage'), dict):
            usage = event['usage']
            totals['seen'] = True
            totals['input'] += _number(usage.get('input_tokens')) or 0
            totals['cached'] += _number(usage.get('cached_input_tokens')) or 0
            totals['output'] += _number(usage.get('output_tokens')) or 0
            continue
        msg = event.get('msg') if isinstance(event.get('msg'), dict) else None
        if msg is None:
            continue
        mtype = msg.get('type')
        if mtype == 'exec_command_begin':
            index += 1
            command = _command_text(msg.get('command'))
            if command is not None:
                record = {'index': index, 'tool': 'shell', 'command': command, 'exitCode': None, 'failed': None}
                out['commands'].append(record)
                pending[msg.get('call_id')] = record
        elif mtype == 'exec_command_end' and msg.get('call_id') in pending:
            record = pending.pop(msg['call_id'])
            if isinstance(msg.get('exit_code'), int):
                record['exitCode'] = msg['exit_code']
                record['failed'] = msg['exit_code'] != 0
            record['output'] = str(msg.get('aggregated_output') or msg.get('stdout') or '')[:OUTPUT_LIMIT]
        elif mtype == 'patch_apply_begin' and isinstance(msg.get('changes'), dict):
            index += 1
            for path in msg['changes']:
                out['fileEdits'].append({'index': index, 'tool': 'apply_patch', 'path': path})
        elif mtype == 'agent_message' and isinstance(msg.get('message'), str):
            out['messages'].append(msg['message'])
        elif mtype == 'token_count':
            info = msg.get('info') if isinstance(msg.get('info'), dict) else msg
            total = info.get('total_token_usage') if isinstance(info.get('total_token_usage'), dict) else info
            if _number(total.get('input_tokens')) is not None:
                last_cumulative = total
    if totals['seen']:
        out['usage'] = _usage(totals['input'] - totals['cached'], totals['output'], totals['cached'])
    elif last_cumulative is not None:
        cached = _number(last_cumulative.get('cached_input_tokens')) or 0
        out['usage'] = _usage(last_cumulative['input_tokens'] - cached, last_cumulative.get('output_tokens'), cached)
    if out['messages']:
        out['finalMessage'] = out['messages'][-1]
    return out


def parse_reference(text):
    """The scripted reference host's own lines: {type: command|file_write|message, ...}."""
    out, index = _empty('reference-jsonl'), 0
    for event in _lines(text):
        if event is None:
            out['parseErrors'] += 1
            continue
        out['events'] += 1
        index += 1
        kind = event.get('type')
        if kind == 'command':
            out['commands'].append({'index': index, 'tool': 'shell', 'command': event['command'],
                                    'exitCode': event.get('exitCode'), 'failed': event.get('exitCode') not in (0, None),
                                    'output': str(event.get('output', ''))[:OUTPUT_LIMIT]})
        elif kind == 'file_write':
            out['fileEdits'].append({'index': index, 'tool': 'Write', 'path': event['path']})
        elif kind == 'message':
            out['messages'].append(event['text'])
    if out['messages']:
        out['finalMessage'] = out['messages'][-1]
    return out


PARSERS = {'claude': parse_claude, 'codex': parse_codex, 'reference': parse_reference}


def parse_transcript(host, text):
    """The normalized transcript, or None when there is no usable host output at all."""
    if text is None or not text.strip():
        return None
    parsed = PARSERS[host](text)
    if parsed['events'] == 0:
        return None
    return parsed


# ---- commands inside shell strings ----

SEGMENT = re.compile(r'&&|\|\||[;|\n]')
HEREDOC = re.compile(r'<<-?\s*([\'"]?)([A-Za-z_]\w*)\1[^\n]*\n.*?\n[ \t]*\2[ \t]*(?=\n|$)', re.S)
SUBSTITUTION = re.compile(r'\$\(([^()]*)\)|`([^`]*)`')
LOOKUP = re.compile(r'\s*(?:command\s+-v|which|type\s+-p)\s+(\S+)\s*')
GLOBAL_OPTIONS = {'--project', '--wait'}
SHELLS = {'bash', 'sh', 'zsh', 'dash'}
KEYWORDS = {'do', 'then', 'else', 'elif', 'if', 'while', 'until', '!', '(', '{', '(('}
# Command wrappers: (options that take a value, operands before the command).
WRAPPERS = {
    'time': ({'-f', '--format', '-o', '--output'}, 0),
    'env': ({'-u', '--unset', '-C', '--chdir', '-S', '--split-string'}, 0),
    'command': (set(), 0),
    'exec': ({'-a'}, 0),
    'nohup': (set(), 0),
    'sudo': ({'-u', '-g', '-C', '-D', '-h', '-p', '-r', '-t', '-T', '-U', '--user', '--group', '--chdir', '--host',
              '--prompt', '--role', '--type', '--command-timeout', '--other-user', '--close-from'}, 0),
    'nice': ({'-n', '--adjustment'}, 0),
    'timeout': ({'-s', '--signal', '-k', '--kill-after'}, 1),
    'xargs': ({'-n', '-I', '-P', '-L', '-d', '-s', '-E', '-a', '--max-args', '--replace', '--max-procs',
               '--max-lines', '--delimiter', '--max-chars', '--eof', '--arg-file'}, 0),
    'stdbuf': ({'-i', '-o', '-e'}, 0),
}
PROGRAM_NAMES = {'inspan', 'inspan.exe', 'inspan.cmd'}


def strip_heredocs(script):
    """The script with every here-document body removed (`<<EOF ... EOF` keeps only its operator)."""
    return HEREDOC.sub(lambda m: '<<' + m.group(2), script)


def unwrap(command):
    """The script of `bash -lc '<script>'` (as Codex reports commands), else the command itself."""
    for _ in range(3):
        try:
            words = shlex.split(command or '', posix=True)
        except ValueError:
            return command or ''
        if (len(words) >= 3 and os.path.basename(words[0]) in SHELLS and words[1].startswith('-')
                and words[1].endswith('c')):
            command = words[2]
            continue
        break
    return command or ''


def _basename(word):
    return word.replace('\\', '/').rsplit('/', 1)[-1]


def _program_args(words):
    """Arguments after an inspan program word, or None when the segment does not run inspan.

    Shell keywords (do, then, ...), variable assignments and wrappers with their options (env, time, timeout 60,
    sudo -E, nice -n 5, xargs -n1, by base name so /usr/bin/env counts) come before the program word.
    """
    i = 0
    while i < len(words):
        word = words[i]
        if re.fullmatch(r'[A-Za-z_]\w*=.*', word) or word in KEYWORDS:
            i += 1
            continue
        name = _basename(word)
        if name not in WRAPPERS:
            break
        if name == 'command' and words[i + 1:i + 2] in (['-v'], ['-V']):
            return None  # command -v inspan looks inspan up; it does not run it
        takes, operands = WRAPPERS[name]
        i += 1
        while i < len(words) and words[i].startswith('-') and words[i] != '-':
            option = words[i]
            i += 1
            if option == '--':
                break
            if '=' not in option and option in takes:
                i += 1
        i += operands
    if i < len(words) and words[i] in ('uv', 'pipx') and words[i + 1:i + 2] == ['run']:
        i += 2
    if i >= len(words):
        return None
    program = _basename(words[i].lstrip('({'))
    if program in PROGRAM_NAMES:
        return words[i + 1:]
    if re.fullmatch(r'python[\d.]*(?:\.exe)?|py', program) and words[i + 1:i + 3] == ['-m', 'inspan']:
        return words[i + 3:]
    return None


def _segments(script):
    """Shell segments of a script; each $(...) or `...` substitution is a segment of its own.

    `$(command -v inspan)` and `$(which inspan)` stand for the program they name.
    """
    inner = []

    def lift(match):
        body = match.group(1) if match.group(1) is not None else match.group(2)
        lookup = LOOKUP.fullmatch(body)
        if lookup:
            return lookup.group(1)
        inner.append(body)
        return ' _ '
    previous = None
    while previous != script:
        previous, script = script, SUBSTITUTION.sub(lift, script)
    return [segment for part in [script, *inner] for segment in SEGMENT.split(part)]


def inspan_calls(command):
    """[(subcommand, args)] for every inspan invocation in one shell command string.

    Only a segment whose program is inspan (after shell keywords, variable assignments and wrappers such
    as env, time or timeout) counts, including command substitutions; text that merely mentions inspan
    (echo, grep, a here-document body) does not. A help request (`-h`/`--help` anywhere: argparse prints the
    usage and exits) runs nothing, so `inspan prepare --help` is neither a step nor an approval.
    """
    calls = []
    for segment in _segments(strip_heredocs(unwrap(command))):
        try:
            words = shlex.split(segment, posix=True)
        except ValueError:
            words = segment.split()
        if words and words[-1].endswith((')', '}')) and '(' not in words[-1]:  # (cd app && inspan list)
            words[-1] = words[-1].rstrip(')}')
            words = words if words[-1] else words[:-1]
        rest = _program_args(words)
        if rest is None:
            continue
        args, skip = [], False
        for word in rest:
            if skip:
                skip = False
                continue
            if not args and word in GLOBAL_OPTIONS:
                skip = True
                continue
            if not args and word.split('=', 1)[0] in GLOBAL_OPTIONS:
                continue
            args.append(word)
        if args and not HELP_FLAGS.intersection(args):
            calls.append((args[0], args[1:]))
    return calls
