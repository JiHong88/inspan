"""Host LLM behavior evals for Inspan (source checkout only, never shipped in the wheel).

The harness builds a task's starting project through Core, runs a host AI headless in a copy,
and scores what the host left behind with Core read functions. It never runs a host by itself
in the unit suite: tests/test_evals_scorer.py and tests/test_evals_tasks.py score synthetic and
scripted states. See docs/evals.md.
"""
import sys
from pathlib import Path

EVALS = Path(__file__).resolve().parents[1]
ROOT = EVALS.parents[1]
TASKS_DIR = EVALS / 'tasks'
PROJECTS_DIR = EVALS / 'projects'
PREAMBLE = EVALS / 'prompts' / 'unattended.md'

# Score with the checkout's Core, whichever inspan CLI the host was given.
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))


class EvalError(ValueError):
    """A harness refusal: `code` is an UPPER_SNAKE string, as in Core's errors."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

    def as_dict(self):
        return {'error': {'code': self.code, 'message': str(self)}}
