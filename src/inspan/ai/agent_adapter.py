"""Read portable instructions and install a small, opt-in host adapter.

No LLM calls, model writes, approval decisions, or duplicated Core operations.
"""

import difflib
import hashlib
import json
import os
from pathlib import Path, PurePath
import re
import shlex
import stat
import tempfile

from .. import __version__
from ..core.resources import resource_directory
from ..core.model_store import StoreError, project_lock, sync_directory, ensure_directory, safe_path
from ..core.project import find_project


ROLES = ("common", "interview", "modeling", "change-planning", "implementation", "scanner")


class AgentError(ValueError):
    def __init__(self, code, message, diff=None, **details):
        super().__init__(message)
        self.code = code
        # A unified diff the CLI prints on stdout; the error envelope stays on stderr.
        self.diff = diff
        self.details = details

    def as_dict(self):
        return {'code': self.code, 'message': str(self), **self.details}


# The managed block names the package version that wrote it.
BLOCK_VERSION = __version__
START = f"<!-- inspan:codex:start {BLOCK_VERSION} -->".encode()
END = b"<!-- inspan:codex:end -->"
TEMPLATE_START = b"<!-- inspan:template:start -->"
TEMPLATE_END = b"<!-- inspan:template:end -->"
CLAUDE_IMPORT = b'@AGENTS.md\n\n'
# The whole Claude block body when AGENTS.md already holds the Inspan block: the import alone, so Claude Code
# reads the rules once (through AGENTS.md) instead of twice.
CLAUDE_IMPORT_ONLY = b'@AGENTS.md'
CURSOR_FRONTMATTER = b'---\ndescription: Inspan design workflow\nalwaysApply: true\n---\n\n'
# Conservative local check, not a claim to know the user's Codex configuration.
DEFAULT_GUIDANCE_LIMIT = 32 * 1024
ADAPTERS = {
    'codex': 'AGENTS.md',
    'claude': 'CLAUDE.md',
    'cursor': '.cursor/rules/inspan.mdc',
    'gemini': 'GEMINI.md',
    'copilot': '.github/copilot-instructions.md',
}
INIT_ADAPTERS = (*ADAPTERS, 'both')


def _target(root, adapter):
    if adapter not in ADAPTERS:
        raise ValueError(f'unknown adapter: {adapter}')
    relative = PurePath(ADAPTERS[adapter])
    folder = _ordinary_path(root, str(relative.parent)) if len(relative.parts) > 1 else root
    if folder.exists() and not stat.S_ISDIR(folder.lstat().st_mode):
        raise StoreError(f'adapter parent must be an ordinary directory: {folder}')
    return _follow(folder / relative.name)


def _follow(path):
    """The file a link at `path` names (a common `CLAUDE.md -> AGENTS.md` setup), so writes keep the link."""
    if not path.is_symlink():
        return path
    target = path.resolve()
    if not target.is_file():
        raise StoreError(f'adapter link must name an existing ordinary file: {path}')
    return target


def _ordinary_path(root, relative):
    """`root/relative` with no link in it and only ordinary directories above it."""
    path = safe_path(root, relative)
    for parent in path.parents:
        if parent == root:
            break
        if parent.exists():
            if not stat.S_ISDIR(parent.lstat().st_mode):
                raise StoreError(f'adapter parent must be an ordinary directory: {parent}')
    return path


def _markers(adapter):
    """(start marker of this version, end marker) of one adapter's managed block."""
    if adapter == 'codex':
        return START, END
    return f'<!-- inspan:{adapter}:start {BLOCK_VERSION} -->'.encode(), f'<!-- inspan:{adapter}:end -->'.encode()


def block_body():
    """The tool-neutral block body bundled in adapters/common.md, between its marker lines (LF, no final newline)."""
    data = (resource_directory('adapters') / 'common.md').read_bytes().replace(b'\r\n', b'\n').rstrip(b'\n')
    if not (data.startswith(TEMPLATE_START + b'\n') and data.endswith(b'\n' + TEMPLATE_END)):
        raise StoreError('bundled adapters/common.md lacks its template markers; reinstall inspan')
    return data[len(TEMPLATE_START) + 1:-len(TEMPLATE_END) - 1]


def block_hash(body):
    return 'sha256:' + hashlib.sha256(body).hexdigest()


# Bodies earlier builds wrote: a block holding one has no user text, so `adapter upgrade` replaces it.
EARLIER_BODY_HASHES = frozenset({
    'sha256:61550c622d5b300504be35f1721edb173f5000a4bf4f88ada2625ddbf5696c67',  # before the model-as-harness routes
})


def _known_block(version, digest):
    """Inspan wrote this block: it has a version marker and this version's body or an earlier build's
    (EARLIER_BODY_HASHES), whatever version the marker names. `digest` None is Claude's import-only block,
    which every version writes the same."""
    if version is None:
        return False
    return digest is None or digest == block_hash(block_body()) or digest in EARLIER_BODY_HASHES


def _claude_form(root):
    """The form of the Claude block for the current AGENTS.md: `body` without AGENTS.md, `import` alone when
    AGENTS.md holds an Inspan Codex block (the rules load once, through it), else `import+body` (a new CLAUDE.md
    can shadow AGENTS.md in Claude Code's default mode)."""
    agents, _ = _read_regular(root / 'AGENTS.md')
    if not agents or _shares_agents(root):
        return 'body'  # CLAUDE.md that is a link to AGENTS.md cannot import itself
    return 'import' if isinstance(_find_block(agents.replace(b'\r\n', b'\n'), 'codex'), dict) else 'import+body'


def _shares_agents(root):
    """CLAUDE.md is a link to AGENTS.md: one file serves both hosts."""
    claude, agents = root / ADAPTERS['claude'], root / 'AGENTS.md'
    return claude.is_symlink() and agents.exists() and claude.resolve() == agents.resolve()


CLAUDE_INNER = {'body': lambda body: body, 'import+body': lambda body: CLAUDE_IMPORT + body,
                'import': lambda body: CLAUDE_IMPORT_ONLY}


def _block(root, adapter):
    # Every host wraps the same template body in its own markers with the installed package version.
    start, end = _markers(adapter)
    body = block_body()
    if adapter == 'claude':
        body = CLAUDE_INNER[_claude_form(root)](body)
    block = start + b'\n' + body + b'\n' + end
    if adapter == 'cursor':
        block = CURSOR_FRONTMATTER + block
    return start, end, block


def _find_block(text, adapter):
    """Locate the one managed block in LF text: None when absent, 'malformed', or its parts.

    Any version's start marker counts, so a block another version wrote is found, not doubled.
    """
    prefix = f'<!-- inspan:{adapter}:start'.encode()
    end = _markers(adapter)[1]
    if prefix not in text and end not in text:
        return None
    first = text.find(prefix)
    last = text.find(end)
    if text.count(prefix) != 1 or text.count(end) != 1 or last < first:
        return 'malformed'
    line_end = text.find(b'\n', first)
    if line_end < 0 or line_end > last or text[last - 1:last] != b'\n':
        return 'malformed'
    marker = re.fullmatch(rb'<!-- inspan:[a-z]+:start (\S+) -->', text[first:line_end])
    inner = text[line_end + 1:last - 1] if last - 1 > line_end else b''
    version = marker.group(1).decode('utf-8', 'replace') if marker else None
    found = {'start': first, 'end': last + len(end), 'version': version}
    if adapter == 'claude':
        # Claude's form: the body alone, the AGENTS.md import before it, or the import alone (no body to hash).
        found['form'] = ('import' if inner == CLAUDE_IMPORT_ONLY else
                         'import+body' if inner.startswith(CLAUDE_IMPORT) else 'body')
        inner = inner.removeprefix(CLAUDE_IMPORT)
    digest = None if found.get('form') == 'import' else block_hash(inner)
    # Known: the body is this version's, so replacing it loses no user text.
    return {**found, 'hash': digest, 'known': _known_block(version, digest)}


def show_agent(role, brief=False, toc=False, sections=None, no_common=False):
    """Role instructions: the full text, the brief (default load), a table of contents, or chosen sections.

    `no_common` leaves the common brief out of a brief: a host that already read it this
    session loads only the next role's part.
    """
    if role not in ROLES:
        raise ValueError(f"unknown agent role: {role}")
    if sum((bool(brief), bool(toc), sections is not None)) > 1:
        raise ValueError("--brief, --toc and --section are alternatives; give one")
    if no_common and not brief:
        raise ValueError("--no-common shortens --brief; give --brief too")
    if no_common and role == "common":
        raise ValueError("--no-common leaves nothing of the common brief; omit it")
    names = ["common"] if role == "common" else [role] if no_common else ["common", role]
    if toc or sections is not None:
        return _section_view(role, names, toc, sections)
    if brief:
        # The default load: the common brief, then the role's brief (each carries an index of sections).
        names = [f"{name}.brief" for name in names]
        for name in names:
            if not (resource_directory("agents") / f"{name}.md").is_file():
                raise AgentError("AGENT_BRIEF_MISSING", f"no brief instructions are installed ({name}.md); "
                                 f"run `inspan agent show {role}` for the full instructions")
    instructions = []
    for name in names:
        path = resource_directory("agents") / f"{name}.md"
        instructions.append({"path": str(path), "content": path.read_text(encoding="utf-8")})
    return {
        "role": role,
        # stdout readers cannot follow relative links, so a brief names the commands for the rest.
        **({"brief": True, **({"commonOmitted": True} if no_common else {}), "fullInstructions": f"inspan agent show {role}",
            "tableOfContents": f"inspan agent show {role} --toc"} if brief else {}),
        "instructions": instructions,
        "resources": {kind: str(resource_directory(kind)) for kind in ("agents", "schemas", "docs")},
        "notes": [
            "This command only reads instructions; the host AI performs the role.",
            "Example links refer to the optional source checkout, not files in the user's project.",
        ],
    }


# An explicit anchor line starts each section of agents/<name>.md; the id stays when the heading is reworded.
SECTION_ANCHOR = re.compile(r'^<!-- section: ([a-z][a-z0-9-]{1,47}) -->$', re.M)
_HEADING = re.compile(r'#{1,6} +(.+?)\s*')


def instruction_sections(name):
    """Sections of agents/<name>.md in file order: [{id, title, source, path, bytes, content}].

    A section runs from its anchor line to the next anchor (or the end of the file); its title is the
    heading on the line after the anchor. Text before the first anchor is the file's title only.
    """
    path = resource_directory("agents") / f"{name}.md"
    text = path.read_text(encoding="utf-8")
    anchors = list(SECTION_ANCHOR.finditer(text))
    found = []
    for index, anchor in enumerate(anchors):
        stop = anchors[index + 1].start() if index + 1 < len(anchors) else len(text)
        content = text[anchor.start():stop].rstrip("\n") + "\n"
        lines = content.split("\n")
        heading = _HEADING.fullmatch(lines[1]) if len(lines) > 1 else None
        found.append({"id": anchor.group(1), "title": heading.group(1) if heading else anchor.group(1),
                      "source": name, "path": str(path), "bytes": len(content.encode("utf-8")), "content": content})
    return found


SECTION_HINTS = 3  # sections an AGENT_SECTION_UNKNOWN error names for each unknown id (mentionedIn)


def _section_view(role, names, toc, requested):
    available = [section for name in names for section in instruction_sections(name)]
    command = f"inspan agent show {role} --section <id>[,<id>...]"
    if toc:
        return {"role": role, "sections": [{k: s[k] for k in ("id", "title", "source", "bytes")} for s in available],
                "sectionCommand": command, "briefCommand": f"inspan agent show {role} --brief"}
    ids = list(dict.fromkeys(part.strip() for item in requested for part in item.split(",") if part.strip()))
    if not ids:
        raise ValueError("--section needs at least one section id")
    by_id = {s["id"]: s for s in available}
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        valid = [s["id"] for s in available]
        # The sections whose title or text names an unknown id as a word (rollback: conflicts), most mentions first.
        mentioned = {}
        for item in unknown:
            word = re.compile(rf"\b{re.escape(item.replace('-', ' '))}", re.IGNORECASE)
            counts = [(len(word.findall(s["title"] + "\n" + s["content"].replace('-', ' '))), s["id"]) for s in available]
            hits = [sid for count, sid in sorted(counts, key=lambda pair: -pair[0]) if count][:SECTION_HINTS]
            if hits:
                mentioned[item] = hits
        hint = ''.join(f"; {item} is covered in: {', '.join(hits)}" for item, hits in mentioned.items())
        raise AgentError("AGENT_SECTION_UNKNOWN",
                         f"unknown section id for role {role}: {', '.join(unknown)}{hint}; valid ids: {', '.join(valid)}",
                         unknownIds=unknown, validIds=valid, **({'mentionedIn': mentioned} if mentioned else {}))
    return {"role": role, "sections": [by_id[i] for i in ids]}


def _read_regular(path):
    """Read one ordinary UTF-8 file, through a link; reject directories and special files."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return None, None
    if not stat.S_ISREG(info.st_mode):
        raise StoreError(f"adapter requires an ordinary file: {path}")
    data = path.read_bytes()
    data.decode("utf-8")
    return data, stat.S_IMODE(info.st_mode)


def _crlf(data):
    """A file whose every line ending is CRLF gets a CRLF block; mixed files keep LF."""
    return bool(data) and b'\r\n' in data and data.count(b'\n') == data.count(b'\r\n')


def _inspect(project, adapter='codex'):
    path = _target(project.parent, adapter)
    original, mode = _read_regular(path)
    override = _read_regular(path.with_name('AGENTS.override.md'))[0] if adapter == 'codex' else None
    start, end, block = _block(project.parent, adapter)
    data = original or b""
    # Compare after normalizing line endings so a CRLF installation still counts as installed.
    text = data.replace(b'\r\n', b'\n')
    found = _find_block(text, adapter)
    import_note = None
    if adapter == 'cursor':
        state = 'missing' if original is None else 'installed' if text == block + b'\n' else 'conflict'
    elif found is None and adapter == 'claude' and _shares_agents(project.parent) and isinstance(_find_block(text, 'codex'), dict):
        state = "installed"  # CLAUDE.md links to AGENTS.md, whose Codex block already loads the rules
    elif found is None:
        state = "missing"
    elif found != 'malformed' and block in text:
        state = "installed"
    else:
        state = "conflict"
        import_note = _import_outdated(project.parent, adapter, found)
        if import_note:
            state = "installed"  # this version's own body: only the AGENTS.md import line differs
    if override:
        state = "shadowed"
    result = {
        "adapter": adapter, "status": state,
        "applicationRoot": str(project.parent), "path": str(path),
        "warnings": [
            f"Start or reload the host session at the application root and verify {ADAPTERS[adapter]} is loaded.",
            "Host settings, feature support, global/nested rules and instruction limits can affect loading; the running AI session is not checked.",
            "File readers, question UI and command execution depend on the host; no LLM is launched or permission granted.",
        ],
    }
    if isinstance(found, dict):
        # The installed block's own version marker and recomputed body hash; known: its body is this version's.
        result["block"] = {key: found[key] for key in ("version", "hash", "known", "form") if key in found}
        if import_note:
            result["block"]["importOutdated"] = True
            result["warnings"].append(import_note)
    if state == "conflict" and found is not None:
        result["reason"] = _conflict_cause(project.parent, adapter, text, found)
    if len(data) > DEFAULT_GUIDANCE_LIMIT:
        result["warnings"].append("Instruction file exceeds the default 32 KiB local guidance budget.")
    return result, original, mode, block


def _import_outdated(root, adapter, found):
    """Why a Claude block of this version whose body is this version's differs from the block for the current
    AGENTS.md only by its import line (None otherwise): it still loads the rules, so it is installed, with this note."""
    if adapter != 'claude' or not isinstance(found, dict) or found['form'] == 'import':
        return None  # an import alone loads no rules once AGENTS.md lost its Inspan block: a conflict
    if found['version'] != BLOCK_VERSION or found['hash'] != block_hash(block_body()):
        return None
    wanted = _claude_form(root)
    if wanted == found['form']:
        return None
    upgrade = 'run `inspan adapter upgrade claude` to fix it'
    if wanted == 'import':
        cause = ('AGENTS.md now holds the Inspan block, so Claude Code loads the rules twice'
                 if found['form'] == 'import+body' else
                 'AGENTS.md now holds the Inspan block, but CLAUDE.md does not import AGENTS.md (its other rules are not loaded)')
        return f'{cause}; {upgrade} (the block becomes the `@AGENTS.md` import alone).'
    if wanted == 'import+body':
        return f'AGENTS.md appeared after the block was written and CLAUDE.md does not import it; {upgrade}.'
    return f'CLAUDE.md imports AGENTS.md, which no longer exists; {upgrade}.'


def _conflict_cause(root, adapter, text, found):
    """What makes the managed block in LF `text` a conflict, in the words the install refusal says."""
    upgrade = f'`inspan adapter upgrade {adapter}`'
    if found == 'malformed':
        return (f'the Inspan {adapter} block is malformed (its markers are duplicated, unpaired or out of order); '
                'review the file manually before installing')
    if adapter == 'claude' and found['form'] == 'import' and _claude_form(root) != 'import':
        return ('the Inspan block imports AGENTS.md, which no longer holds the Inspan block, so Claude Code loads no '
                f'Inspan rules; run {upgrade} to write the rules into CLAUDE.md')
    edited = not found['known'] or (adapter == 'cursor' and text != CURSOR_FRONTMATTER + text[found['start']:found['end']] + b'\n')
    if edited:
        return (f'the Inspan block was edited (or written by another build); run {upgrade} to see the diff, then '
                'delete the block (its marker lines and everything between) and run '
                f'`inspan adapter install {adapter}`')
    if found['version'] == BLOCK_VERSION:
        return f'the Inspan block holds the rules of an earlier build of inspan {BLOCK_VERSION}; run {upgrade} to replace it'
    return f'the Inspan block was written by inspan {found["version"]}; run {upgrade} to replace it'


def adapter_status(project=None, adapter='codex'):
    return _inspect(find_project(project), adapter)[0]


def install_init_adapters(initialized, adapter=None):
    """Connect an initialized project's selected hosts using the ordinary adapter installers.

    The store (and optional preset/CI files) has already been created. Each adapter install has its own
    atomic file publication; this is not a transaction across the store and instruction files. A failure
    retains completed work and reports commands for the remaining connection steps, never another init.
    With no selection the existing init result is returned unchanged. No hooks or AI sessions are started.
    """
    if adapter is None:
        return initialized
    if adapter not in INIT_ADAPTERS:
        raise ValueError(f'unknown init adapter: {adapter!r}; choose one of {", ".join(INIT_ADAPTERS)}')
    selected = ('codex', 'claude') if adapter == 'both' else (adapter,)
    project = Path(initialized['projectRoot'])
    result = {**initialized, 'adapters': []}
    for index, host in enumerate(selected):
        action = 'install'
        try:
            if adapter == 'both' and host == 'codex' and _shares_agents(project.parent):
                shared, _ = _read_regular(project.parent / 'AGENTS.md')
                if _find_block((shared or b'').replace(b'\r\n', b'\n'), 'claude') is not None:
                    raise StoreError(
                        'CLAUDE.md and AGENTS.md share a file that already contains a Claude managed block; '
                        'adding a Codex block would duplicate the rules. Reconcile the shared managed blocks '
                        'to a single Codex block (preserving user text and any existing hooks) before connecting both hosts')
            connected = install_adapter(project, host)
            # A pre-existing current Claude block may carry the full body. Once Codex is installed,
            # use the installer's known-body upgrade path so both hosts share one copy of the rules.
            if adapter == 'both' and host == 'claude' and connected.get('block', {}).get('importOutdated'):
                action = 'upgrade'
                connected = upgrade_adapter(project, host)
            result['adapters'].append(connected)
        except (OSError, ValueError) as exc:
            commands = [['inspan', 'adapter', action if offset == 0 else 'install', pending,
                         '--project', str(project.parent)]
                        for offset, pending in enumerate(selected[index:])]
            cause = exc.as_dict() if isinstance(exc, AgentError) else {
                'code': 'STORE_ERROR' if isinstance(exc, (StoreError, OSError)) else 'INVALID_INPUT',
                'message': str(exc),
            }
            raise AgentError(
                'INIT_ADAPTER_FAILED',
                f'The project was initialized, but the {host} adapter did not complete: {exc}. '
                'The initialized store and completed adapters were kept. Resolve the cause, then run '
                + '; '.join(shlex.join(command) for command in commands)
                + '. Do not rerun init.',
                initialized=result, failedAdapter=host, cause=cause,
                nextArgv=commands, next=[shlex.join(command) for command in commands],
            ) from exc
    next_steps = [step for step in result.get('next', []) if not step.startswith('Connect the host AI:')]
    result['next'] = [
        'Start or reload the selected host session at the application root and verify its Inspan rules are loaded.',
        *next_steps,
    ]
    return result


def install_adapter(project=None, adapter='codex', hook=False):
    """Append an exact managed block, preserving all existing instruction bytes.

    Installers use the Core lock, stage/fsync one file and publish by replace.
    Writers that do not take the Core lock are outside this guarantee, as are
    network filesystems and complete metadata preservation.
    `hook=True` (Claude only) also merges the MANAGED_HOOKS groups into `.claude/settings.json` (the missing ones);
    the merged settings are prepared and checked before either file is written.
    """
    if hook and adapter != 'claude':
        raise ValueError('--hook is available only for the claude adapter')
    root = find_project(project)
    with project_lock(root):
        prepared = _prepare_hook(root) if hook else None
        result = _install_instructions(root, adapter, hook)
        if hook:
            result['hook'] = _publish_hook(prepared)
            result['changed'] = result['changed'] or result['hook']['changed']
        return result


def _install_instructions(root, adapter, hook=False):
    """Install the instruction block. `hook`: the refusal of a conflicting block says the hooks were not written
    either, and that the same `install --hook` runs again once the block is fixed (an upgrade first, for one an
    earlier build wrote)."""
    result, original, mode, block = _inspect(root, adapter)
    again = (f'; the hooks were not written either: run `inspan adapter install {adapter} --hook` again after that'
             if hook else '')
    if result["status"] == "shadowed":
        raise StoreError("nonempty AGENTS.override.md shadows AGENTS.md; reconcile it before installing")
    if result["status"] == "conflict" and _find_block((original or b"").replace(b"\r\n", b"\n"), adapter) is None:
        # Only the Cursor rule file, which Inspan owns whole, conflicts without a block: upgrade cannot help.
        raise StoreError(f"{result['path']} already holds other content and no Inspan block; "
                         f"{ADAPTERS[adapter]} is a dedicated Inspan rule file, so move or rename it, "
                         f"then run `inspan adapter install {adapter}`{again}")
    if result["status"] == "conflict":
        raise StoreError(f"{result['path']}: {result['reason']}{again}")
    if result["status"] == "installed":
        return {**result, "changed": False}
    if _crlf(original):
        data = original + b"\r\n\r\n" + block.replace(b"\n", b"\r\n") + b"\r\n"
    else:
        data = (original or b"") + (b"\n\n" if original else b"") + block + b"\n"
    if len(data) > DEFAULT_GUIDANCE_LIMIT:
        raise StoreError("adapter would exceed the default 32 KiB local guidance budget; use manual integration")
    path = Path(result["path"])
    ensure_directory(path.parent)
    _publish(path, data, mode, adapter)
    return {**result, "status": "installed", "changed": True}


def _managed_block(root, adapter, action):
    """(inspection, original bytes, mode, current block, found block or None) for upgrade/remove.

    Raises AgentError when the block cannot be told apart from user text (`ADAPTER_BLOCK_MALFORMED`) or
    does not hold this version's body (`ADAPTER_BLOCK_MODIFIED`, with a unified diff
    from the installed block to the block this version writes). Nothing is written.
    """
    result, original, mode, block = _inspect(root, adapter)
    text = (original or b'').replace(b'\r\n', b'\n')
    found = _find_block(text, adapter)
    if found is None:
        return result, original, mode, block, None
    path = Path(result['path'])
    name = ADAPTERS[adapter]
    if found == 'malformed':
        raise AgentError('ADAPTER_BLOCK_MALFORMED', f'{path}: the Inspan {adapter} markers are duplicated, unpaired or '
                         f'out of order; review the file manually before {action}', path=str(path))
    installed = text[found['start']:found['end']]
    current = block.removeprefix(CURSOR_FRONTMATTER) if adapter == 'cursor' else block
    if adapter == 'cursor' and text != CURSOR_FRONTMATTER + installed + b'\n':
        # The Cursor rule file is Inspan's own: anything around the block is a change to it.
        installed, current = text, block + b'\n'
    elif installed == current or found['known']:
        # The diff below is never empty.
        return result, original, mode, block, found
    diff = ''.join(difflib.unified_diff(
        installed.decode('utf-8').splitlines(keepends=True), current.decode('utf-8').splitlines(keepends=True),
        f'{name} (installed block)', f'{name} (inspan {BLOCK_VERSION} block)'))
    if diff and not diff.endswith('\n'):
        diff += '\n\\ No newline at end of block\n'
    raise AgentError('ADAPTER_BLOCK_MODIFIED', f'{path}: the Inspan {adapter} block differs from the block '
                     f'this version writes (edited, or written by another build); nothing was written. The diff on stdout '
                     f'runs from the installed block to this version\'s; reconcile it by hand before {action}'
                     + (f', or delete the block (its marker lines and everything between) and run '
                        f'`inspan adapter install {adapter}`' if action == 'upgrading' else ''),
                     diff=diff, path=str(path), version=found['version'], hash=found['hash'])


def upgrade_adapter(project=None, adapter='codex'):
    """Replace an installed block with this version's block, only when its body is this version's (any marker version).

    A missing block is an error (install it); an edited block raises ADAPTER_BLOCK_MODIFIED with a diff.
    The rest of the file keeps its bytes; the block keeps the line endings it had.
    """
    if adapter not in ADAPTERS:
        raise ValueError(f'unknown adapter: {adapter}')
    root = find_project(project)
    with project_lock(root):
        result, original, mode, block, found = _managed_block(root, adapter, 'upgrading')
        if found is None:
            raise AgentError('ADAPTER_NOT_INSTALLED', f'no Inspan {adapter} block in {result["path"]}; '
                             f'run `inspan adapter install {adapter}`', path=result['path'])
        previous = {key: found[key] for key in ('version', 'hash')}
        text = original.replace(b'\r\n', b'\n')
        if text[found['start']:found['end']] == block.removeprefix(CURSOR_FRONTMATTER):
            return {**result, 'changed': False, 'previous': previous}
        if adapter == 'cursor':
            data = block + b'\n'
            data = data.replace(b'\n', b'\r\n') if _crlf(original) else data
        else:
            start, end = _raw_span(original, adapter)
            replacement = block.replace(b'\n', b'\r\n') if _crlf(original[start:end]) else block
            data = original[:start] + replacement + original[end:]
        if len(data) > DEFAULT_GUIDANCE_LIMIT:
            raise StoreError("upgraded block would exceed the default 32 KiB local guidance budget; use manual integration")
        _publish(Path(result['path']), data, mode, adapter)
        return {**_inspect(root, adapter)[0], 'changed': True, 'previous': previous}


def _raw_span(original, adapter):
    """Byte span of the managed block in the file as stored (CRLF or LF); markers are ASCII."""
    start = original.find(f'<!-- inspan:{adapter}:start'.encode())
    end_marker = _markers(adapter)[1]
    return start, original.find(end_marker) + len(end_marker)


def _without_block(original, adapter):
    """The file's bytes with the managed block and the separators install added around it removed."""
    if adapter == 'cursor':
        return b''
    start, end = _raw_span(original, adapter)
    before, after = original[:start], original[end:]
    # install appended "\n\n" + block + "\n" (CRLF in a CRLF file) after existing text.
    for newline in (b'\r\n', b'\n'):
        if after.startswith(newline):
            after = after[len(newline):]
            break
    for separator in (b'\r\n\r\n', b'\n\n'):
        if before.endswith(separator):
            before = before[:-len(separator)]
            break
    return before + after


def remove_adapter(project=None, adapter='codex'):
    """Remove the managed block (and, for claude, the hook group install added); idempotent.

    Only a block with this version's body, or the hook group install wrote, is removed; user text stays.
    A file or settings container the removal leaves empty is removed too; folders stay.
    Both files are prepared and checked before either is written.
    """
    if adapter not in ADAPTERS:
        raise ValueError(f'unknown adapter: {adapter}')
    root = find_project(project)
    with project_lock(root):
        result, original, mode, block, found = _managed_block(root, adapter, 'removing')
        hook = _prepare_hook_removal(root) if adapter == 'claude' else None
        changed = False
        if found is not None:
            _publish(Path(result['path']), _without_block(original, adapter) or None, mode, adapter)
            changed = True
        output = {**_inspect(root, adapter)[0], 'changed': changed}
        if hook is not None:
            output['hook'] = _publish_hook_removal(root, hook)
            output['changed'] = changed or output['hook']['changed']
        return output


def _publish(path, data, mode, label):
    """Stage and fsync one file next to `path`, then replace it (or delete it when data is None)."""
    if data is None:
        path.unlink()
        sync_directory(path.parent)
        return
    fd, temporary = tempfile.mkstemp(prefix=f'.inspan-{label}-', suffix=".tmp", dir=path.parent)
    staged = Path(temporary)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            if mode is not None:
                # Preserve the user's existing permission bits on replacement.
                os.chmod(staged, mode)
            os.fsync(stream.fileno())
        os.replace(staged, path)
        sync_directory(path.parent)
    finally:
        staged.unlink(missing_ok=True)


# Claude Code hooks (opt-in). The shared project settings file, not settings.local.json:
# the hooks are a project policy that teammates should receive with the repository.
HOOK_SETTINGS = '.claude/settings.json'
HOOK_EVENT = 'PostToolUse'
HOOK_MATCHER = 'Edit|Write|MultiEdit|NotebookEdit|Bash'
# Matchers earlier builds of this version wrote for an event: a managed group holding one is outdated, not modified,
# so `status` says `partial` and `install --hook` rewrites it.
EARLIER_HOOK_MATCHERS = {'PostToolUse': frozenset({'Edit|Write|MultiEdit|NotebookEdit'})}
HOOK_TIMEOUT = 10
GUARD_MATCHER = 'Bash|Edit|Write|MultiEdit|NotebookEdit'
# Claude Code permission rules install writes next to the hooks: they hold when `inspan` is missing from PATH, where
# the guard hook (whose command falls back to `true`) lets everything through. Edit rules cover every edit tool. They
# name the model, history, journal and policy, not all of .inspan: a deny rule cannot be lifted, and .inspan/inputs/
# holds the person's source material, which an AI may save there when asked (the guard covers the rest of .inspan).
PERMISSION_DENY = ('Edit(**/.inspan/model/**)', 'Edit(**/.inspan/changes/**)', 'Edit(**/.inspan/transactions/**)',
                   'Edit(**/.inspan/config.json)', 'Edit(**/*.approval.json)')


def hook_command(name):
    """The managed command of one hook. The shell fallback keeps it silent and exit 0 when `inspan` is missing or
    predates the hook: exit 2 would feed argparse's usage error to Claude after every edit or prompt."""
    return f'inspan hook {name} 2>/dev/null || true'


HOOK_COMMAND = hook_command('claude-post-edit')
# event -> (hook name, matcher or None): the edit feedback, the harness note a session starts with, the Nodes a
# prompt is about (ai/claude_hook.HOOK_FEEDBACK), and the guard that denies, or hands to the person, an approval or a
# write of the design store before the tool runs (ai/claude_guard).
MANAGED_HOOKS = {'PostToolUse': ('claude-post-edit', HOOK_MATCHER),
                 'SessionStart': ('claude-session-start', None),
                 'UserPromptSubmit': ('claude-prompt', None),
                 'PreToolUse': ('claude-pre-tool', GUARD_MATCHER)}
_HOOK_NAMES = {name: event for event, (name, _) in MANAGED_HOOKS.items()}
_HOOK_MARK = re.compile(r'(?:^|[\s/\\"\'])inspan(?:\.exe)?["\']?\s+hook\s+(claude-post-edit|claude-session-start|claude-prompt|claude-pre-tool)'
                        r'(?:[\s"\';|&)]|$)')


def hook_entry(event=HOOK_EVENT):
    """The exact managed group of one event (default: the PostToolUse edit feedback)."""
    name, matcher = MANAGED_HOOKS[event]
    handler = {'type': 'command', 'command': hook_command(name), 'timeout': HOOK_TIMEOUT}
    return {**({'matcher': matcher} if matcher is not None else {}), 'hooks': [handler]}


def hook_entries():
    """{event: [group]} of every managed hook, in install order."""
    return {event: [hook_entry(event)] for event in MANAGED_HOOKS}


def _reject_constant(name):
    raise ValueError(f'{name} is not valid JSON')


def _unique_object(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError('duplicate key in settings JSON')
    return dict(pairs)


def _earlier_group(event, group):
    """Whether `group` is the managed group of `event` exactly as an earlier build wrote it (EARLIER_HOOK_MATCHERS)."""
    entry = hook_entry(event)
    return isinstance(group, dict) and any(group == {**entry, 'matcher': matcher}
                                           for matcher in EARLIER_HOOK_MATCHERS.get(event, ()))


def _managed(handler):
    """The managed hook name a handler runs, or None."""
    if not isinstance(handler, dict) or not isinstance(handler.get('command'), str):
        return None
    found = _HOOK_MARK.search(handler['command'])
    return found.group(1) if found else None


def _hook_events(document, first=None):
    """(status, reason, events present, events outdated) of the managed hooks in a parsed settings document:
    `installed` when every event of MANAGED_HOOKS holds its exact group, `partial` when some do (an install before the
    context hooks) or one holds its handler under a matcher an earlier build wrote (EARLIER_HOOK_MATCHERS: outdated,
    and present), `missing` when none, `conflict` with the reason otherwise. `first`: what must be fixed before
    `install --hook` can run (`_instructions_first`), which a `partial` reason names before that command."""
    if not isinstance(document, dict):
        return 'conflict', 'settings root is not a JSON object', [], []
    hooks = document.get('hooks', {})
    if not isinstance(hooks, dict):
        return 'conflict', '"hooks" is not an object', [], []
    for event in MANAGED_HOOKS:
        if not isinstance(hooks.get(event, []), list):
            return 'conflict', f'"hooks.{event}" is not a list', [], []
    found = {}
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get('hooks', []), list):
                continue
            for handler in group.get('hooks', []):
                name = _managed(handler)
                if name is None:
                    continue
                if _HOOK_NAMES[name] != event:
                    return 'conflict', f'an Inspan hook command is registered under "{event}"', [], []
                found.setdefault(event, []).append((group, handler))
    outdated = []
    for event, entries in found.items():
        if len(entries) > 1:
            return 'conflict', 'more than one Inspan hook entry', [], []
        group, handler = entries[0]
        wanted = hook_entry(event)
        if handler != wanted['hooks'][0]:
            return 'conflict', 'the Inspan hook entry was modified', [], []
        if group.get('matcher') != wanted.get('matcher'):
            if group.get('matcher') not in EARLIER_HOOK_MATCHERS.get(event, ()):
                return 'conflict', 'the Inspan hook entry was modified', [], []
            outdated.append(event)
    present = [event for event in MANAGED_HOOKS if event in found]
    outdated = [event for event in MANAGED_HOOKS if event in outdated]
    if not present:
        return 'missing', None, present, outdated
    lacking = [event for event in MANAGED_HOOKS if event not in found]
    if lacking or outdated:
        said = ([f'the Inspan hooks lack {", ".join(lacking)}'] if lacking else []) + [
            f'the Inspan {event} hook has the matcher an earlier build wrote ("{found[event][0][0].get("matcher")}"; '
            f'this build writes "{hook_entry(event)["matcher"]}")' for event in outdated]
        step = f'{first}, then run' if first else 'run'
        return 'partial', (f'{"; ".join(said)}; {step} `inspan adapter install claude --hook` to '
                           f'{"update" if outdated else "add"} them'), present, outdated
    return 'installed', None, present, outdated


def _permission_rules(document):
    """(conflict reason or None, managed rules missing from `permissions.deny`) of a parsed settings document."""
    if not isinstance(document, dict):
        return None, list(PERMISSION_DENY)
    permissions = document.get('permissions', {})
    if not isinstance(permissions, dict):
        return '"permissions" is not an object', []
    deny = permissions.get('deny', [])
    if not isinstance(deny, list):
        return '"permissions.deny" is not a list', []
    return None, [rule for rule in PERMISSION_DENY if rule not in deny]


def _instructions_first(root):
    """Why `install claude --hook` would refuse the CLAUDE.md block (an earlier build's block, which `adapter upgrade
    claude` replaces, or another conflict), as `CLAUDE.md: <reason>`, or None when it would not."""
    try:
        result = _inspect(root, 'claude')[0]
    except (StoreError, OSError, ValueError):
        return None
    if result['status'] != 'conflict':
        return None
    return f"{ADAPTERS['claude']}: {result.get('reason') or 'the file conflicts with the Inspan block'}"


def _inspect_hook(root):
    """(status dict, original bytes, mode, parsed document). Never raises for file contents. A `partial` reason
    names what must be fixed in CLAUDE.md first when `install --hook` would refuse it (`_instructions_first`)."""
    original = mode = document = None
    reason = None
    outdated = []
    try:
        path = _ordinary_path(root.parent, HOOK_SETTINGS)
        original, mode = _read_regular(path)
        if original is None:
            status = 'missing'
        else:
            document = json.loads(original.decode('utf-8-sig'), object_pairs_hook=_unique_object,
                                  parse_constant=_reject_constant)
            # Rewriting must give valid UTF-8 JSON: no Infinity from 1e999, no lone surrogates.
            json.dumps(document, allow_nan=False, ensure_ascii=False).encode('utf-8')
            status, reason, _, outdated = _hook_events(document)
            if status == 'partial':
                first = _instructions_first(root)
                if first:
                    reason = _hook_events(document, first)[1]
            if status != 'conflict':
                clash, lacking = _permission_rules(document)
                if clash:
                    status, reason = 'conflict', clash
                elif status == 'installed' and lacking:
                    first = _instructions_first(root)
                    step = f'{first}, then run' if first else 'run'
                    status, reason = 'partial', (f'the Inspan permission rules lack {", ".join(lacking)}; {step} '
                                                 '`inspan adapter install claude --hook` to add them')
    except (StoreError, ValueError) as exc:
        path = root.parent / HOOK_SETTINGS
        status, reason = 'conflict', str(exc)
    result = {'status': status, 'path': str(path), 'event': HOOK_EVENT, 'matcher': HOOK_MATCHER,
              'command': HOOK_COMMAND, 'timeout': HOOK_TIMEOUT,
              'hooks': [{'event': event, **({'matcher': matcher} if matcher else {}), 'command': hook_command(name),
                         'timeout': HOOK_TIMEOUT} for event, (name, matcher) in MANAGED_HOOKS.items()],
              'permissions': {'deny': list(PERMISSION_DENY)},
              'warnings': ['Claude Code loads .claude/settings.json from the folder where the session starts: '
                           'start it at the application root, and review new hooks with /hooks if asked.',
                           f'`{HOOK_COMMAND.split()[0]}` must be on PATH for every user of this file; '
                           'without it, or with an older version, the hooks silently do nothing.']}
    if reason:
        result['reason'] = reason
    if outdated:
        result['outdated'] = outdated
    if isinstance(document, dict) and document.get('disableAllHooks') is True:
        result['warnings'].append('"disableAllHooks" is true in this file; Claude Code runs no hooks.')
    return result, original, mode, document


def hook_status(project=None):
    """State of the managed Claude Code hooks: missing, partial, installed or conflict (`reason` for the last two;
    `outdated`: the events whose group an earlier build wrote, which `install --hook` updates)."""
    return _inspect_hook(find_project(project))[0]


def _indent(text):
    """The indent unit of a pretty-printed JSON file: two spaces when it cannot be told."""
    for line in text.splitlines()[1:]:
        stripped = line.lstrip(' \t')
        if stripped and len(stripped) < len(line):
            prefix = line[:len(line) - len(stripped)]
            return '\t' if prefix.startswith('\t') else len(prefix)
    return 2


def _settings_bytes(result, original, document):
    """Serialize settings the way the file was written: its indent, BOM and CRLF; warn when formatting changes."""
    text = original.decode('utf-8-sig') if original is not None else ''
    indent = _indent(text) if text.strip() else 2
    data = json.dumps(document, indent=indent, ensure_ascii=False, allow_nan=False) + '\n'
    if original is not None:
        previous = json.loads(text, object_pairs_hook=_unique_object)
        normalized = json.dumps(previous, indent=indent, ensure_ascii=False, allow_nan=False) + '\n'
        if normalized.replace('\r\n', '\n') != text.replace('\r\n', '\n').rstrip('\n') + '\n':
            result['warnings'].append('Formatting of the existing settings was normalized; every value and key order is kept.')
        if original.startswith(b'\xef\xbb\xbf'):
            data = '\ufeff' + data
        if _crlf(original):
            data = data.replace('\n', '\r\n')
    try:
        return data.encode('utf-8')
    except UnicodeError as exc:
        raise StoreError(f"Claude hook conflict in {result['path']}: {exc}; review it manually") from exc


def _prepare_hook(root):
    """Merge the managed group into the shared Claude Code settings without writing.

    Other keys and hooks keep their values and order. Returns (result, original, mode, data bytes or
    None when already installed). Raises StoreError on a conflict, before any file is written.
    """
    result, original, mode, document = _inspect_hook(root)
    if result['status'] == 'conflict':
        raise StoreError(f"Claude hook conflict in {result['path']}: {result['reason']}; review it manually before installing")
    if result['status'] == 'installed':
        return result, original, mode, None
    document = {} if document is None else document
    _, _, present, outdated = _hook_events(document)
    for event in outdated:  # an earlier build's group: its matcher in place, or a new group when it holds other handlers
        groups = document['hooks'][event]
        handler = hook_entry(event)['hooks'][0]
        for index, group in enumerate(groups):
            if isinstance(group, dict) and isinstance(group.get('hooks'), list) and handler in group['hooks']:
                if _earlier_group(event, group):
                    group['matcher'] = hook_entry(event)['matcher']
                else:
                    group['hooks'].remove(handler)
                    groups.append(hook_entry(event))
                break
    for event in MANAGED_HOOKS:
        if event not in present:  # a `partial` install keeps its groups and gets the others
            document.setdefault('hooks', {}).setdefault(event, []).append(hook_entry(event))
    lacking = _permission_rules(document)[1]
    if lacking:  # after the user's own rules, in PERMISSION_DENY order
        document.setdefault('permissions', {}).setdefault('deny', []).extend(lacking)
    data = _settings_bytes(result, original, document)
    ensure_directory(Path(result['path']).parent)
    return result, original, mode, data


def _publish_hook(prepared):
    """Write what _prepare_hook merged."""
    result, _, mode, data = prepared
    if data is None:
        return {**result, 'changed': False}
    _publish(Path(result['path']), data, mode, 'claude-hook')
    return {**result, 'status': 'installed', 'changed': True}


def _names_hook_command(root):
    """Whether the settings file's raw text names the managed hook command, read through links (regular files only).

    When it cannot be read it may hold the hook, so the answer is True.
    """
    path = root.parent / HOOK_SETTINGS
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            return False
        text = path.read_bytes().decode('utf-8', 'replace')
    except (FileNotFoundError, NotADirectoryError):
        return False  # a dangling link or a `.claude` file: nothing Claude Code could load
    except OSError:
        return True
    return any(name in text for name in _HOOK_NAMES)


def _prepare_hook_removal(root):
    """Take the managed handler (and its group, when install's group is unchanged) out of the settings, without writing.

    Returns (result, original, mode, data): data None when nothing is installed, b'' when the settings
    become an empty object (the file is deleted). An empty PostToolUse list and an empty hooks object
    that the removal leaves are dropped. A modified or duplicated entry raises ADAPTER_HOOK_CONFLICT; so do
    settings that cannot be rewritten (bad JSON, a link) when their text names the hook command. Without
    that name they stay as they are (data None, a warning) and the block is still removed.
    """
    result, original, mode, document = _inspect_hook(root)
    if result['status'] == 'conflict':
        if _names_hook_command(root):
            raise AgentError('ADAPTER_HOOK_CONFLICT', f"Claude hook conflict in {result['path']}: {result['reason']}; "
                             'review it manually before removing', path=result['path'])
        # Unreadable as settings (or linked), but no Inspan hook can be in it: leave it and remove the block.
        result['warnings'].append('The settings file was left as it is: it cannot be rewritten '
                                  f"({result['reason']}), and it names no Inspan hook command (`claude-post-edit`, `claude-session-start`, `claude-prompt`, `claude-pre-tool`).")
        return result, original, mode, None
    rules = [rule for rule in PERMISSION_DENY if rule not in _permission_rules(document)[1]]
    if result['status'] == 'missing' and not rules:
        return result, original, mode, None
    for event in _hook_events(document)[2]:
        groups = document['hooks'][event]
        entry = hook_entry(event)
        handler = entry['hooks'][0]
        for index, group in enumerate(groups):
            if isinstance(group, dict) and isinstance(group.get('hooks'), list) and handler in group['hooks']:
                if group == entry or _earlier_group(event, group):
                    del groups[index]
                else:
                    # A handler the user added to the managed group stays, with the group.
                    group['hooks'].remove(handler)
                break
        if not groups:
            del document['hooks'][event]
    if 'hooks' in document and not document['hooks']:
        del document['hooks']
    if rules:
        deny = document['permissions']['deny']
        deny[:] = [rule for rule in deny if rule not in PERMISSION_DENY]
        if not deny and list(document['permissions']) == ['deny']:  # what install added alone: taken out whole
            del document['permissions']
    data = _settings_bytes(result, original, document) if document else b''
    return result, original, mode, data


def _publish_hook_removal(root, prepared):
    result, _, mode, data = prepared
    if data is None:
        return {**result, 'changed': False}
    _publish(Path(result['path']), data or None, mode, 'claude-hook')
    return {**_inspect_hook(root)[0], 'changed': True}
