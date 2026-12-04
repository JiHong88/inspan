"""Project discovery and non-invasive initialization using existing contracts."""

import copy
import errno
import os
from pathlib import Path
import shlex
import tempfile

from .content_validation import new_project_bindings
from .resources import SCHEMA_VERSION
from .model_store import StoreError, atomic_write, encode_json, ensure_directory, project_lock, sync_directory
from .validate import validate_documents


MODEL_DIR = ".inspan"
DEFAULT_APPROVAL_MODE = "balanced"
# Starting policies for `init --preset`. A preset fills approval.defaultMode and approval.layerModes
# of the new config.json, and optionally `implementation` (config `implementation` settings) and
# `gitignore` (init appends GITIGNORE_ENTRIES to the application's .gitignore). The name is not stored,
# and the explicit-approval risk list stays the init default; `deferReview` (loop) is copied to
# approval.deferReview, `keyScheme` (loop) is written unless init is given --key-scheme, and `ai` (loop) replaces
# the default ai setting. Later changes go through update_config like any other policy. Every preset starts a
# project inspan manages from the start (`implementation.managed`, the whole application): every code file is
# registered and bound to a Node. Every preset appends the .gitignore entries, so Git carries no runtime lock file
# or cache into a worktree or a merge.
INIT_PRESETS = {
    # A new app: the foundation stays strict, domain and product are reviewed, and design,
    # system, engineering and feature work applies without review unless it is risky.
    "greenfield": {
        "defaultMode": "balanced",
        "layerModes": {
            "L0": "strict", "L1": "balanced", "L2": "balanced", "L3": "autonomous",
            "L4": "autonomous", "L5": "autonomous", "L6": "autonomous",
        },
        "implementation": {"managed": {"roots": ["."]}},
        "gitignore": True,
    },
    # Fewer steps (docs/lite-workflow.md): the foundation stays strict, every other layer is
    # Balanced, implementation-check findings are warnings only, and .gitignore gets the entries.
    "lite": {
        "defaultMode": "balanced",
        "layerModes": {
            "L0": "strict", "L1": "balanced", "L2": "balanced", "L3": "balanced",
            "L4": "balanced", "L5": "balanced", "L6": "balanced",
        },
        "implementation": {"findings": "warn", "managed": {"roots": ["."]}},
        "gitignore": True,
    },
    # An unattended AI loop (docs/operation-approval.md#사후-검토-loop-모드): greenfield's policy, plus deferred
    # review: a request Balanced would stop for approval is applied at once and waits in the review queue
    # (approval.deferReview) unless a blocking rule holds (a strict layer, Config, split/merge, repair, a full queue,
    # and a destructive_change or weakens_rule: destructive block). Node keys are hashed (no collision between
    # branches) and a write command retries a busy gate for ai.writeWait seconds.
    "loop": {
        "defaultMode": "balanced",
        "layerModes": {
            "L0": "strict", "L1": "balanced", "L2": "balanced", "L3": "autonomous",
            "L4": "autonomous", "L5": "autonomous", "L6": "autonomous",
        },
        "deferReview": {"maxOpen": 25, "destructive": "block"},
        "keyScheme": "hashed",
        "ai": {"adapter": "auto", "writeWait": 15},
        "implementation": {"managed": {"roots": ["."]}},
        "gitignore": True,
    },
}
# Runtime files Git should not track (docs/cli.md#사용자-프로젝트와-초기화): the OS lock next to
# .inspan, derived caches, temporary files of interrupted writes, and init staging folders.
GITIGNORE_ENTRIES = (".inspan.lock", ".inspan/cache/", ".inspan-*.tmp", ".inspan-init-*/")
GITIGNORE_HEADER = "# inspan runtime files"
# The loop gate: the `inspan open-items --fail-on` categories (alias `loop`) that gate a managed project's work
# (config `implementation.managed`) before a handoff, which finish and fix check and init `next` and `change` name.
# `code` is one of them: once an edit of a registered file is committed (or outside Git, where no file counts as
# changed), `implementation` no longer sees the file and only `code` reports its stale observation. `tests` holds a
# Node whose latest test run failed; `edits` a model file edited outside Core (a bypass of approval), so a session's
# own edit stops its finish (owner human: a person repairs it). `lag` holds a Node that states an identifier the code
# once had and live code no longer has (code/design_lag): the design trails the code. `docs` holds a generated document
# (report/generated_docs) that is not the rendering of its View: stale, edited by hand, invalid, … (one
# `inspan render --doc` resolves all but an edit, whose content goes to the Nodes first).
MANAGED_GATE = "code,implementation,coverage,tests,edits,lag,docs"
# The merge gate (alias `merge`): the loop gate plus what a protected branch waits on, the person's decisions (ledger
# questions, open conflicts, deferred reviews) and the rule check hits. The CI workflow of `inspan guard ci` runs it.
MERGE_GATE = MANAGED_GATE + ",questions,conflicts,deferred,rules,drafts"
SCAN_GATE = "questions,conflicts,scan,drafts"
CUTOVER_GATE = "questions,estimates,conflicts,important,decisions,scan,migration,drafts"
INPUT_LAYERS = (
    "00-foundation", "01-domain", "02-product", "03-design",
    "04-architecture", "05-engineering", "06-features",
)


def program_name():
    """The command name for help, version and messages."""
    return "inspan"


def _check_store(root):
    if root.is_symlink() or not root.is_dir():
        raise StoreError(f"expected a real {MODEL_DIR} directory: {root}")
    if not (root / "config.json").is_file():
        hint = (f"'{program_name()} init {shlex.quote(str(root.parent))}' initializes it" if _empty_store(root) else
                "it is not an Inspan store this command can read")
        raise StoreError(f"missing config.json in {root}; initialization is incomplete: {hint}, "
                         "or pass --project <app folder> to use another project")
    return root


def _empty_store(root):
    """True when `root` is a real directory holding no files: only (nested) empty folders, no links."""
    if root.is_symlink() or not root.is_dir():
        return False
    for folder, directories, files in os.walk(root):
        if files or any((Path(folder) / name).is_symlink() for name in directories):
            return False
    return True


def _resolve_explicit(path, supplied):
    try:
        return path.resolve(strict=True)
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ENOTDIR):
            # A plain ValueError: the CLI reports it as INVALID_INPUT with the next step, not a raw errno.
            raise ValueError(f"project path does not exist: {supplied}; --project takes the application folder "
                             f"that holds {MODEL_DIR} (or the {MODEL_DIR} itself); "
                             f"'{program_name()} init <app folder>' creates one") from exc
        raise


def find_project(path=None, *, cwd=None):
    """Explicit paths never fall back to a parent; implicit search uses nearest."""
    start = Path.cwd() if cwd is None else Path(cwd)
    if path is not None:
        supplied = Path(path).expanduser()
        if not supplied.is_absolute():
            supplied = start / supplied
        # Resolve the parent, not the marker: marker symlinks must be rejected.
        if supplied.name == MODEL_DIR:
            root = _resolve_explicit(supplied.parent, path) / MODEL_DIR
        else:
            root = _resolve_explicit(supplied, path) / MODEL_DIR
        if not root.exists() and not root.is_symlink():
            raise StoreError(f"no {MODEL_DIR} in {root.parent}; --project takes the application folder that holds "
                             f"{MODEL_DIR}; '{program_name()} init {shlex.quote(str(root.parent))}' creates one")
        return _check_store(root)
    start = start.resolve(strict=True)
    for directory in (start, *start.parents):
        root = directory if directory.name == MODEL_DIR else directory / MODEL_DIR
        if root.exists() or root.is_symlink():
            return _check_store(root)
    raise StoreError(f"no .inspan found; run '{program_name()} init' in your project")


def default_config(project_name="project", approval=None):
    """The config.json `init` writes without a preset or mode (`approval` replaces its mode and layer modes)."""
    approval = approval or {"defaultMode": DEFAULT_APPROVAL_MODE, "layerModes": {}}
    return {
        "schemaVersion": SCHEMA_VERSION,
        "revision": 1,
        "project": {"name": project_name},
        "approval": {
            **approval,
            "requiresExplicitApprovalFor": [
                "destructive_change", "external_deploy", "schema_migration", "resolves_question",
            ],
        },
        "ai": {"adapter": "auto"},
        # Every catalog type starts with a built-in content rule; a later change is an update_config Proposal.
        "validation": {"contentSchemas": new_project_bindings()},
    }


def init_project(directory=".", *, name=None, mode=None, preset=None, key_scheme=None):
    """Publish an empty, validated store in an application directory.

    Only .inspan, its persistent lock, and private temporary staging are
    created. All cooperating initializers use the same gate as the Core.
    `mode` (default balanced) or `preset` (a name in INIT_PRESETS) sets the
    starting approval policy; they are exclusive. Every preset binds the same
    content rules (content_validation.new_project_bindings). `key_scheme`
    (sequential or hashed) is written as config keyScheme when given, else the preset's (loop: hashed).
    A preset that starts a managed project adds `next` (`managed_next`) to the result.
    A missing directory whose parent exists is created, as `mkdir` would (`createdDirectory: true` in the result;
    removed again when init then fails and it is still empty); a missing parent is INVALID_INPUT. Init never
    scaffolds an app inside it.
    """
    if preset is not None:
        if mode is not None:
            raise ValueError("choose either a preset or an approval mode, not both")
        if preset not in INIT_PRESETS:
            raise ValueError(f"unknown init preset: {preset!r}; choose one of {', '.join(sorted(INIT_PRESETS))}")
        chosen = INIT_PRESETS[preset]
        approval = {"defaultMode": chosen["defaultMode"], "layerModes": dict(chosen["layerModes"])}
        if "deferReview" in chosen:
            approval["deferReview"] = dict(chosen["deferReview"])
    else:
        chosen = {}
        approval = {"defaultMode": DEFAULT_APPROVAL_MODE if mode is None else mode, "layerModes": {}}
    created = None
    try:
        parent = Path(directory).expanduser().resolve(strict=True)
    except OSError as exc:
        wanted = Path(directory).expanduser().absolute()
        if exc.errno == errno.ENOENT and wanted.parent.is_dir() and not wanted.is_symlink():
            try:
                wanted.mkdir()
            except FileExistsError:
                pass  # made meanwhile: init it as an existing directory
            else:
                created = wanted
            parent = wanted.resolve(strict=True)
        elif exc.errno in (errno.ENOENT, errno.ENOTDIR):
            # A plain ValueError: the CLI reports it as INVALID_INPUT, not STORE_ERROR.
            raise ValueError(f"application directory does not exist: {directory}, and neither does its parent "
                             f"{wanted.parent}; create the parent first (init makes one folder, not a path)") from exc
        else:
            raise
    try:
        result = _init_store(parent, directory, name, approval, chosen, key_scheme, preset)
    except BaseException:
        if created is not None:
            try:
                created.rmdir()
            except OSError:
                pass  # it holds something now: leave it
        raise
    if created is not None:
        result["createdDirectory"] = True
    return result


def _init_store(parent, directory, name, approval, chosen, key_scheme, preset):
    """init_project after the directory is settled."""
    if not parent.is_dir():
        raise ValueError(f"application path is not a directory: {directory}; "
                         "create a directory first (init does not scaffold apps)")
    if parent.name == MODEL_DIR:
        raise StoreError(f"init expects an existing application directory, not {MODEL_DIR}")
    project_name = parent.name if name is None else name
    if not isinstance(project_name, str) or not project_name.strip():
        raise StoreError("project name must not be empty")
    config = default_config(project_name, approval)
    if "implementation" in chosen:
        config["implementation"] = copy.deepcopy(chosen["implementation"])
    if "ai" in chosen:
        config["ai"] = copy.deepcopy(chosen["ai"])
    if key_scheme is not None or "keyScheme" in chosen:
        config["keyScheme"] = key_scheme if key_scheme is not None else chosen["keyScheme"]
    # The new store holds only config.json: checking it is checking the store (before anything is written).
    errors, warnings = validate_documents({"config.json": encode_json(config)})
    if errors:
        raise StoreError("; ".join(errors))
    root = parent / MODEL_DIR
    with project_lock(root):
        if _empty_store(root):
            # An empty .inspan (a folder made by hand or left by a tool, no files in it) holds nothing to keep:
            # init replaces it. rmdir refuses a folder that gained a file meanwhile.
            for folder, _directories, _files in os.walk(root, topdown=False):
                os.rmdir(folder)
        if root.exists() or root.is_symlink():
            raise StoreError(f"refusing to overwrite existing {root}")
        with tempfile.TemporaryDirectory(prefix=".inspan-init-", dir=parent) as temporary:
            staged = Path(temporary) / MODEL_DIR
            for folder in (
                "model/nodes", "model/edges", "model/views", "model/artifacts", "changes",
                "transactions", "validations", "cache", "inputs/inbox",
                *(f"inputs/{layer}" for layer in INPUT_LAYERS),
            ):
                ensure_directory(staged / folder)
            atomic_write(staged / "config.json", encode_json(config))
            # rename publishes the complete store, not a partially initialized one.
            # External writers must not modify this path while init holds the gate.
            if root.exists() or root.is_symlink():
                raise StoreError(f"refusing to overwrite existing {root}")
            staged.rename(root)
            sync_directory(parent)
    result = {
        "status": "initialized",
        "projectRoot": str(root),
        "config": config,
        "warnings": warnings,
        "gitignore": add_gitignore_entries(parent) if chosen.get("gitignore") else gitignore_hint(parent),
    }
    if preset is not None:
        result["preset"] = preset
    if config.get("implementation", {}).get("managed") is not None:
        result["next"] = managed_next(parent)
    return result


def managed_next(app):
    """What init says after it starts a managed project (config `implementation.managed`): connect the host AI
    with the edit hook, the loop that links the code of each design change, the gates (the loop gate `MANAGED_GATE`,
    why `code` is in it and when to run it; the merge gate `MERGE_GATE` of CI), and the .gitignore entries that are the
    project's own to add. It installs nothing. The CI workflow is named only when a `.git` lies at or above the
    application (`inspan guard ci` needs a Git worktree); otherwise the gate says so."""
    project = shlex.join(["--project", str(app)])
    app = Path(app).absolute()
    in_git = any(os.path.lexists(folder / ".git") for folder in (app, *app.parents))
    return [
        f"Connect the host AI: inspan adapter install claude --hook {project} adds the rules and the edit hook, "
        "which names a code file that has no registration or no binding right after an edit. The other hosts "
        "(codex, cursor, gemini, copilot) have no hook: the handoff check and CI are their only gates.",
        "Every code file of this project is registered and bound to the Node it implements or verifies "
        "(implementation.managed). After each design change (inspan change <proposal>) write its code, then run "
        "the command that change prints: inspan finish <chg> drafts the links, submits them and observes the files "
        "(add --bind PATH=KEY where a file could belong to more than one Node; when the files of other work are on "
        "disk too, add --file PATH for each file you wrote for this change). Run your tests, then inspan finish "
        "<chg> --ran <exit code> --output <file> records them; finish must end done.",
        f"Before a handoff: inspan open-items --fail-on {MANAGED_GATE} (the loop gate, --fail-on loop; finish and fix "
        "check it; lag is a Node that states a name the code dropped: revise the Node, or record content.x-notInCode, "
        "by Proposal; docs is a generated document that is not the rendering of its View: inspan render --doc PATH). "
        "In CI: inspan open-items --fail-on merge --no-ledger (the merge gate: the loop gate plus "
        "questions, conflicts, deferred and rules) "
        + (f"(inspan guard ci {project} prints a workflow with the merge gate)." if in_git else
           "(this application is not in a Git worktree: inspan guard ci prints the CI workflow once it is).")
        + " code is in both because once an edit of a registered file is committed, or without Git, only code "
        "reports its stale observation. The gate is a snapshot of one checkout: run it in the main checkout after "
        "every delegated agent has finished and its work is merged.",
        "Add your own entries to .gitignore (node_modules, build output, virtual environments) before the first "
        "check: init appended only inspan's runtime entries, and until the first commit every file Git does not "
        "ignore counts as a changed file.",
    ]


def _gitignore_lines(data):
    """The lines of .gitignore bytes as Git compares them: without a leading UTF-8 BOM (Git skips it), the line
    break and trailing blanks."""
    return {line.rstrip(b" \t\r") for line in data.removeprefix(b"\xef\xbb\xbf").split(b"\n")}


def _missing_entries(data):
    """(missing, negated): the entries .gitignore lacks, and those a `!entry` line re-includes on purpose.

    A negated entry is the user's choice: it is never added (an entry appended after it would override it)."""
    present = _gitignore_lines(data)
    negated = [entry for entry in GITIGNORE_ENTRIES if b"!" + entry.encode() in present]
    return [entry for entry in GITIGNORE_ENTRIES if entry.encode() not in present and entry not in negated], negated


def _negation_note(negated):
    return ("kept the negation " + ", ".join("!" + entry for entry in negated) + " in .gitignore: init does not add "
            + ", ".join(negated))


def gitignore_hint(application):
    """What `init` without a preset reports instead of writing: the entries .gitignore still lacks.

    Read-only. A missing .gitignore (or one that is not a regular file) lacks every entry.
    """
    path = Path(application) / ".gitignore"
    try:
        data = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
    except OSError:
        data = b""
    missing, negated = _missing_entries(data)
    found = {"path": str(path), "status": "hint" if missing else "present", "entries": list(GITIGNORE_ENTRIES),
             "missing": missing}
    notes = [("init does not edit .gitignore: add these lines yourself (or start with "
              "inspan init --preset lite, which appends them): " + ", ".join(missing))] if missing else []
    if negated:
        notes.append(_negation_note(negated))
    if notes:
        found["message"] = "; ".join(notes)
    return found


def add_gitignore_entries(application):
    """Append the GITIGNORE_ENTRIES that .gitignore lacks; create it when there is none. Never duplicates a line.

    Only a regular file is edited, in place (append), so its mode and other lines stay; a link or a folder
    named .gitignore is left alone (`skipped`). The model is already published when this runs, so a failure
    is reported in the result (`failed`), never raised. The line break follows the file (CRLF stays CRLF). An
    entry the file negates (`!entry`) is not added; `message` names it.
    """
    path = Path(application) / ".gitignore"

    def outcome(status, added=(), message=None):
        found = {"path": str(path), "status": status, "entries": list(GITIGNORE_ENTRIES), "added": list(added)}
        if message:
            found["message"] = message
        return found

    if path.is_symlink() or (os.path.lexists(path) and not path.is_file()):
        return outcome("skipped", message=f"{path} is not a regular file, so it was not edited; add these lines "
                                          "yourself: " + ", ".join(GITIGNORE_ENTRIES))
    try:
        data = path.read_bytes() if path.exists() else None
        missing, negated = _missing_entries(data or b"")
        note = _negation_note(negated) if negated else None
        if not missing:
            return outcome("unchanged", message=note)
        newline = b"\r\n" if data and b"\r\n" in data else b"\n"
        header = [] if GITIGNORE_HEADER.encode() in _gitignore_lines(data or b"") else [GITIGNORE_HEADER]
        text = newline.join(line.encode() for line in [*header, *missing]) + newline
        if data is None:
            with path.open("xb") as stream:
                stream.write(text)
            return outcome("created", missing)
        if data and not data.endswith(b"\n"):
            text = newline + text
        with path.open("ab") as stream:
            stream.write(text)
        return outcome("updated", missing, note)
    except OSError as exc:
        return outcome("failed", message=f"could not write {path} ({exc}); add these lines yourself: "
                                         + ", ".join(GITIGNORE_ENTRIES))
