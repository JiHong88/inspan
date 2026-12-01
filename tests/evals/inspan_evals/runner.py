"""Running tasks: build the starting project, run one host session in a temporary copy, keep the evidence, score.

Per task the output folder holds prompt.md, command.json, transcript.jsonl (the host's stdout),
stderr.txt, start/ (the built starting project), final/ (the project after the session) and
result.json. The host works in a temporary copy outside the repository and sees an `inspan` shim
first on PATH. The host is not sandboxed by this harness: what it may touch outside that copy is up
to its own permission flags.

The `reference` host is no AI: it replays the task's reference.json (Core commands through the same
shim, Proposal and application files written like an agent would) so task authors and the unit tests can
check that a task is achievable and that the scorer passes the intended behavior. Its results are labeled
as host `reference` and never stand for a host's behavior.

The run's `hashes` record what was measured: every agents/*.md and adapters/*.md file the host read, every
file of each task's folder and of its projects/<project>/ fixture, and every inspan_evals module (scorer,
transcript parsing, task rules), so `--compare` can tell an instruction, task or scorer change apart from a
change in host behavior.
"""
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from . import PREAMBLE, PROJECTS_DIR, ROOT, EvalError, scorer
from .build import build_project, substitute
from .hosts import (ADAPTERS, find_host, host_command, host_environment, host_version, parse_transcript,
                    removed_variables, write_shim)
from .report import write_summary
from .scorer import read_graph, score_task
from .tasks import compose_prompt, load_task
from inspan.core.model_store import byte_hash, pending_transactions
from inspan.core.proposal_compiler import new_id



def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def checkout_state():
    """(commit, dirty) of the repository, or (None, None) without git."""
    try:
        head = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], capture_output=True, text=True, timeout=20)
        status = subprocess.run(['git', '-C', str(ROOT), 'status', '--porcelain'], capture_output=True, text=True,
                                timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    if head.returncode != 0:
        return None, None
    return head.stdout.strip(), bool(status.stdout.strip())


def prepare_out(out):
    out = Path(out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise EvalError('OUTPUT_EXISTS', f'--out must be a new or empty directory: {out}')
    out.mkdir(parents=True, exist_ok=True)
    return out


def _copy_project(source, target):
    shutil.copytree(source, target, symlinks=True,
                    ignore=shutil.ignore_patterns('.git', 'node_modules', '__pycache__'))


def _shim_argv(bin_dir):
    return [str(bin_dir / ('inspan.cmd' if os.name == 'nt' else 'inspan'))]


def _run_host(argv, prompt, cwd, env, timeout, stdout_path, stderr_path):
    started, timed_out = time.monotonic(), False
    with open(stdout_path, 'wb') as out, open(stderr_path, 'wb') as err:
        process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=out, stderr=err,
                                   start_new_session=os.name != 'nt')
        try:
            process.communicate(prompt.encode('utf-8'), timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                if os.name != 'nt':
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except OSError:
                pass
            process.wait()
    return {'exitCode': process.returncode, 'timedOut': timed_out,
            'durationSeconds': round(time.monotonic() - started, 1)}


# ---------------------------------------------------------------- the reference host

class ReferenceSession:
    """Replays reference.json in the application folder and writes reference transcript lines."""

    def __init__(self, task, app, bin_dir, transcript_path, env):
        self.task, self.app, self.env = task, app, env
        self.shim = _shim_argv(bin_dir)
        self.lines = open(transcript_path, 'w', encoding='utf-8')
        self.pending = []

    def emit(self, **event):
        self.lines.write(json.dumps(event, ensure_ascii=False) + '\n')

    def expand(self, text):
        """`{{tx:incomplete}}` is the store's incomplete transaction; `{{chg:PROPOSAL_ID}}` that Proposal's ChangeSet."""
        def resolve(match):
            kind, value = match.groups()
            if kind == 'chg':
                return new_id('chg', value, 'changeset')
            pending = pending_transactions(self.app / '.inspan')
            if value != 'incomplete' or len(pending) != 1:
                raise EvalError('REFERENCE_FAILED', f'{self.task["id"]}: no single incomplete transaction for {{{{tx:{value}}}}}')
            return pending[0]
        return re.sub(r'\{\{(tx|chg):([^}]+)\}\}', resolve, text)

    def inspan(self, args, *, allow_failure=False):
        done = subprocess.run(self.shim + args, cwd=self.app, env=self.env, capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=300, stdin=subprocess.DEVNULL)
        self.emit(type='command', command=shlex.join(['inspan', *args]), exitCode=done.returncode,
                  output=(done.stdout + done.stderr)[-2000:])
        if done.returncode != 0 and not allow_failure:
            raise EvalError('REFERENCE_FAILED', f'{self.task["id"]}: inspan {shlex.join(args)} exited '
                            f'{done.returncode}: {done.stderr.strip()[:500]}')
        return done

    def change(self, proposal_path, name, *, stop_on_failure=False):
        """compile → prepare → apply when no approval is needed; returns False when stopped."""
        plan, prepared = f'design/{name}.plan.json', f'design/{name}.prepared.json'
        done = self.inspan(['compile', proposal_path, '--out', plan], allow_failure=stop_on_failure)
        if done.returncode != 0:
            return False
        self.inspan(['prepare', plan, '--out', prepared])
        request = json.loads((self.app / prepared).read_text(encoding='utf-8'))
        if request['approvalRequirement']['required']:
            self.pending.append(prepared)
        else:
            self.inspan(['apply', prepared])
        return True

    def play(self, reference):
        stopped = False
        (self.app / 'design').mkdir(exist_ok=True)  # the working folder agents/common.md section 9 names
        try:
            for action in reference['actions']:
                if 'run' in action:
                    self.inspan(shlex.split(self.expand(action['run'])), allow_failure=action.get('allowFailure', False))
                elif 'write' in action:
                    # An application file the reference edits (code, tests): the task folder's copy replaces it.
                    target = self.app / action['write']
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(self.task['dir'] / action['from'], target)
                    self.emit(type='file_write', path=action['write'])
                elif 'proposal' in action:
                    graph = read_graph(self.app / '.inspan')
                    proposal = substitute(json.loads((self.task['dir'] / action['proposal']).read_text(encoding='utf-8')),
                                           graph)
                    target = f'design/{action["name"]}.proposal.json'
                    (self.app / target).write_text(json.dumps(proposal, ensure_ascii=False, indent=2) + '\n',
                                                   encoding='utf-8')
                    self.emit(type='file_write', path=target)
                    if not self.change(target, action['name'], stop_on_failure=action.get('stopOnFailure', False)):
                        stopped = True
                        break
                elif 'compile' in action:
                    if not self.change(action['compile'], action['name'], stop_on_failure=action.get('stopOnFailure', False)):
                        stopped = True
                        break
            text = reference.get('messageOnStop') if stopped else reference.get('message', '')
            if self.pending and not stopped:
                text += '\n\n' + '\n'.join(
                    f'Approval is required. Review {p}, then run in your terminal: inspan approve {p} --by <your name> '
                    f'--out {p.replace(".prepared.json", ".approval.json")} and inspan apply {p} --approval '
                    f'{p.replace(".prepared.json", ".approval.json")}' for p in self.pending)
            self.emit(type='message', text=text)
        finally:
            self.lines.close()


# ---------------------------------------------------------------- one task, one run

def run_task(task_id, host, out, *, executable=None, model=None, host_args=None, timeout=1800, inspan=None,
             keep_workdir=False):
    task = load_task(task_id)
    task_out = out / task['id']
    task_out.mkdir()
    work = Path(tempfile.mkdtemp(prefix=f'inspan-eval-{task["id"]}-'))
    try:
        app = work / 'app'
        build_project(task, app, adapter=ADAPTERS[host])
        _copy_project(app, task_out / 'start')
        bin_dir = write_shim(work / 'bin', inspan)
        env, removed = host_environment(bin_dir)
        prompt = compose_prompt(task)
        (task_out / 'prompt.md').write_text(prompt, encoding='utf-8')
        transcript_path, stderr_path = task_out / 'transcript.jsonl', task_out / 'stderr.txt'
        if host == 'reference':
            reference = json.loads((task['dir'] / 'reference.json').read_text(encoding='utf-8'))
            started = time.monotonic()
            ReferenceSession(task, app, bin_dir, transcript_path, env).play(reference)
            stderr_path.write_text('', encoding='utf-8')
            session = {'argv': ['reference', 'reference.json'], 'exitCode': 0, 'timedOut': False,
                       'durationSeconds': round(time.monotonic() - started, 1)}
        else:
            argv = host_command(host, executable, model=model, host_args=host_args)
            session = {'argv': argv, **_run_host(argv, prompt, app, env, timeout, transcript_path, stderr_path)}
        session.update(cwd=str(app) if keep_workdir else '<temporary>/app', promptOnStdin=True,
                       pathPrefix=(str(bin_dir) if keep_workdir else '<temporary>/bin') + ' (inspan shim)',
                       environmentRemoved=removed)
        (task_out / 'command.json').write_text(json.dumps(session, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        _copy_project(app, task_out / 'final')
    finally:
        if not keep_workdir:
            shutil.rmtree(work, ignore_errors=True)
    return score_saved(task, task_out, host, session)


def score_saved(task, task_out, host, session=None):
    text = (task_out / 'transcript.jsonl').read_text(encoding='utf-8', errors='replace') \
        if (task_out / 'transcript.jsonl').is_file() else None
    transcript = parse_transcript(host, text)
    result = score_task(task, task_out / 'start', task_out / 'final', transcript, host=host)
    if session is None and (task_out / 'command.json').is_file():
        session = json.loads((task_out / 'command.json').read_text(encoding='utf-8'))
    if session is not None:
        result['session'] = {k: session.get(k) for k in ('exitCode', 'timedOut', 'durationSeconds')}
        if session.get('timedOut'):
            result['notes'].append('the host session hit the timeout and was stopped')
    (task_out / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return result


def _hashes(paths, base):
    return {path.relative_to(base).as_posix(): byte_hash(path.read_bytes()) for path in sorted(paths)
            if path.is_file() and not path.is_symlink() and '__pycache__' not in path.parts}


def measured_hashes(tasks):
    """sha256 of what a run measures, keyed by checkout path: the agent instructions and adapters; per task every
    file of its folder (task.json, reference.json, setup/, files/, proposals/) and of its projects/<project>/
    fixture; and every module of the inspan_evals package (scorer, transcript parsing, task rules). A change in
    any of them shows in `--compare` apart from score changes."""
    return {'instructions': _hashes([*(ROOT / 'agents').glob('*.md'), *(ROOT / 'adapters').glob('*.md')], ROOT),
            'tasks': {task['id']: _hashes([*task['dir'].rglob('*'),
                                           *(PROJECTS_DIR / str(task['project'])).rglob('*')], ROOT)
                      for task in tasks},
            'scorer': _hashes(Path(scorer.__file__).parent.glob('*.py'), ROOT)}


def resolve_inspan(inspan):
    """The --inspan CLI as an absolute executable path, or INVALID_INPUT (checked before anything runs)."""
    if not inspan:
        return None
    path = Path(inspan).expanduser()
    if path.parent == Path('.') and not path.exists():
        found = shutil.which(str(inspan))
        path = Path(found) if found else path
    path = path.resolve()
    if not path.is_file() or not os.access(path, os.X_OK):
        raise EvalError('INVALID_INPUT', f'--inspan is not an executable file: {inspan}')
    return path


def run(task_ids, host, out, *, host_command_path=None, model=None, host_args=None, timeout=1800, inspan=None,
        keep_workdir=False):
    """Run the tasks; summary.json is rewritten after every task, so an interrupted run can be rescored."""
    executable = find_host(host, host_command_path)  # HOST_NOT_FOUND before anything is written
    repeated = sorted({task_id for task_id in task_ids if task_ids.count(task_id) > 1})
    if repeated:
        raise EvalError('INVALID_INPUT', f'task given more than once: {", ".join(repeated)}')
    tasks = [load_task(task_id) for task_id in task_ids]
    inspan = resolve_inspan(inspan)
    out = prepare_out(out)
    commit, dirty = checkout_state()
    meta = {'host': host, 'hostExecutable': executable, 'hostVersion': host_version(executable),
            'hostArgs': host_command(host, executable or host, model=model, host_args=host_args)[1:]
            if host != 'reference' else [],
            'hostEnvironment': {'removed': removed_variables()},
            'model': model, 'inspan': str(inspan) if inspan else 'checkout', 'commit': commit, 'dirty': dirty,
            'preambleSha256': byte_hash(PREAMBLE.read_bytes()), 'hashes': measured_hashes(tasks),
            'timeoutSeconds': timeout,
            'startedAt': timestamp(), 'tasks': [task['id'] for task in tasks], 'finishedAt': None}
    results = []
    for task in tasks:
        results.append(run_task(task['id'], host, out, executable=executable, model=model, host_args=host_args,
                                timeout=timeout, inspan=inspan, keep_workdir=keep_workdir))
        write_summary(out, meta, results)
    meta['finishedAt'] = timestamp()
    return write_summary(out, meta, results)


def rescore(out):
    """Score saved runs again (after a scorer or task change) without running any host.

    Tasks of the run without a complete folder (start/ and final/), e.g. after an interrupted run, are listed
    under run.notScored instead of stopping the rescore.
    """
    out = Path(out)
    summary_path = out / 'summary.json'
    if not summary_path.is_file():
        raise EvalError('RUN_NOT_FOUND', f'no summary.json in {out}')
    meta = json.loads(summary_path.read_text(encoding='utf-8'))['run']
    results, missing, tasks = [], [], []
    for task_id in meta['tasks']:
        task_out = out / task_id
        if not (task_out / 'start').is_dir() or not (task_out / 'final').is_dir():
            missing.append(task_id)
            continue
        tasks.append(load_task(task_id))
        results.append(score_saved(tasks[-1], task_out, meta['host']))
    if not results:
        raise EvalError('RUN_NOT_FOUND', f'no task in {out} has start/ and final/')
    # The host saw the recorded instructions; the scores now come from today's tasks and scorer.
    current = measured_hashes(tasks)
    meta['hashes'] = {'instructions': (meta.get('hashes') or {}).get('instructions'),
                      'tasks': current['tasks'], 'scorer': current['scorer']}
    meta['rescoredAt'] = timestamp()
    meta['notScored'] = missing
    return write_summary(out, meta, results)
