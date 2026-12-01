"""Locate bundled contracts in installations and the original source checkout."""

from functools import lru_cache
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker


def require_date_time_format(checkers=None):
    """Every bundled `format: date-time` must be checked the same way on every machine.

    jsonschema registers that checker only when rfc3339-validator is importable, so a
    missing package would silently accept any string as a timestamp and make schema
    results depend on the pip environment. Fail at import instead.
    """
    if 'date-time' not in (FormatChecker.checkers if checkers is None else checkers):
        raise RuntimeError('jsonschema has no date-time format checker: install the declared '
                           'dependency rfc3339-validator (pip install rfc3339-validator)')


require_date_time_format()


def resource_directory(kind):
    """Bundled contracts next to the package (wheel), else the source checkout's top level.

    A wheel unpacks schemas/, agents/, docs/ and adapters/ inside the inspan package.
    A source checkout (src/inspan) and an editable install keep them at the repository
    root, two levels above the package; they are data folders, not importable packages.
    The GUI's static files live in the package itself (inspan/gui), so both find it here.
    """
    if kind not in ("schemas", "agents", "docs", "adapters", "gui"):
        raise ValueError(f"unknown resource directory: {kind}")
    package = Path(__file__).resolve().parents[1]  # inspan/, one above inspan/core
    for candidate in (package / kind, package.parents[1] / kind):
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError(f"bundled {kind} directory is missing; reinstall inspan")


# Every bundled contract and record has one version; each schema
# names it as a const, so a record of another version fails its schema.
SCHEMA_VERSION = "0.0.1"


def schema_directory():
    """The current data contracts; schemaVersion is independent of their filesystem location."""
    return resource_directory("schemas")


def schema_messages(validator, value):
    """What a reader reports for one record: every schema error."""
    return [error.message for error in validator.iter_errors(value)]


@lru_cache(maxsize=None)
def bundled_validator(name, part=None):
    """The validator of one bundled schema (or of its `$defs/<part>`), built once per process.

    Bundled schemas are package data: they do not change while the process runs.
    """
    schema = json.loads((schema_directory() / name).read_bytes())
    if part is not None:
        schema['$ref'] = '#/$defs/' + part
    return Draft202012Validator(schema, format_checker=FormatChecker())
