"""Local file store primitives shared by readers and the transaction writer.

The adjacent, persistent lock file must never be unlinked: its OS lock is released
when the process exits. Reads share the gate, writes hold it exclusively, and the
gate is nonblocking unless the caller asks to wait for a bounded time.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import threading
import time

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None


class StoreError(ValueError):
    pass


class JsonDepthError(StoreError):
    """A document nested deeper than the interpreter can decode (Python 3.10's json raises RecursionError sooner)."""


class StoreBusyError(StoreError):
    pass


class RecoveryRequiredError(StoreError):
    """A journal must be recovered first. `transaction_ids` and `erasure_ids` name the incomplete journals when the
    recovery barrier found them (project_access); the CLI envelope turns them into `inspan recover` lines."""

    def __init__(self, message, *, transaction_ids=(), erasure_ids=()):
        super().__init__(message)
        self.transaction_ids = list(transaction_ids)
        self.erasure_ids = list(erasure_ids)


TERMINAL_STATES = {"committed", "rolled_back"}
TRANSACTION_STATES = TERMINAL_STATES | {
    "prepared", "applying", "rolling_back", "conflicted"
}
TX_NAME = re.compile(r"^tx_[a-f0-9]{32}$")
OS_METADATA_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
INDEX_PATH = "cache/transactions-index.json"
# The derived index's format; a cached index of any other format is rebuilt. Per transaction it keeps
# files: {path: [beforeHash, afterHash]}.
INDEX_FORMAT = 6
_log = logging.getLogger("inspan.core.model_store")
_held = threading.local()
_barrier = threading.local()  # see project_access
_default_wait = 0.0
_POLL_INTERVAL = 0.05
_READER_SLOTS = 64  # Windows byte-range reader slots; see _try_lock.


def is_os_metadata(name):
    """Finder, Explorer, and AppleDouble side files that no Core version writes."""
    return name.lower() in OS_METADATA_NAMES or name.startswith("._")


def set_default_wait(seconds):
    """Process-wide gate wait used when a caller passes wait=None (CLI --wait)."""
    global _default_wait
    _default_wait = max(0.0, float(seconds))


def encode_json(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + "\n").encode("utf-8")


_SURROGATE_HINT = re.compile(r"\\u[dD][89a-fA-F]|[\ud800-\udfff]")
_SURROGATE_BYTES = re.compile(rb"\\u[dD][89a-fA-F]|\xed[\xa0-\xbf]")


def decode_json(data):
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise StoreError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    def invalid_constant(value):
        raise StoreError(f"non-JSON number: {value}")

    try:
        value = json.loads(data, object_pairs_hook=unique_object,
                           parse_constant=invalid_constant)
    except RecursionError:
        raise JsonDepthError("JSON nesting too deep") from None
    # A lone surrogate decodes but can never be written back as UTF-8 (encode_json, digest):
    # such a document is not one Core reads. Checked only when the text may hold one.
    if (_SURROGATE_HINT.search(data) if isinstance(data, str) else
            _SURROGATE_BYTES.search(data) or b"\x00" in data[:4]):
        try:
            json.dumps(value, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:
            raise StoreError("lone surrogate in a JSON string (not valid UTF-8)") from None
        except RecursionError:
            raise JsonDepthError("JSON nesting too deep") from None
    return value


def byte_hash(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def document_hash(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return byte_hash(raw.encode('utf-8'))


_EARLIEST = datetime.min.replace(tzinfo=timezone.utc)


def time_order(stamp, identifier):
    """Sort key of a timestamped journal entry: its RFC 3339 time at any precision, then its id.

    Journal order of committed writes (model_repair.journal_writes) and of last writers. A time
    that does not parse, or has no zone, sorts first.
    """
    try:
        found = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    except (AttributeError, TypeError, ValueError):
        found = None
    return (found if found is not None and found.tzinfo is not None else _EARLIEST, identifier)


def manifest_checksum(manifest):
    return document_hash({key: value for key, value in manifest.items() if key != 'manifestHash'})


def safe_path(project, relative):
    """Reject traversal and symlinks below the trusted, resolved project root."""
    project = Path(project)
    rel = Path(relative)
    if rel.is_absolute() or not rel.parts or any(p in (".", "..") for p in rel.parts):
        raise StoreError(f"unsafe project path: {relative}")
    path = project
    for part in rel.parts:
        path = path / part
        if path.is_symlink():
            raise StoreError(f"symlink in managed path: {relative}")
    return path


def _transaction_entries(project):
    """The tx_-named entries of transactions/; anything else there (.DS_Store, notes, ...) is not a journal."""
    folder = safe_path(project, "transactions")
    if not folder.exists():
        return []
    return [entry for entry in sorted(folder.iterdir()) if TX_NAME.fullmatch(entry.name)]


def _read_index(project):
    """The cached index, or {} when it is missing, unreadable or of another format."""
    try:
        doc = decode_json(safe_path(project, INDEX_PATH).read_bytes())
    except (OSError, ValueError):
        return {}
    if (not isinstance(doc, dict) or doc.get("kind") != "transaction_index" or
            doc.get("format") != INDEX_FORMAT or not isinstance(doc.get("transactions"), dict)):
        return {}
    return doc["transactions"]


def _write_index(project, index):
    try:
        if not safe_path(project, "cache").is_dir():
            return  # Only a store with a cache/ area (as init creates) keeps derived files.
        atomic_write(safe_path(project, INDEX_PATH), encode_json(
            {"kind": "transaction_index", "format": INDEX_FORMAT, "transactions": index}))
    except (OSError, StoreError) as exc:
        # A derived index never fails the operation; the next gate rebuilds it.
        _log.warning("transaction index was not written (%s); journals are re-read each time", exc)


# The keys every complete index entry carries (_index_entry); a partial entry carries the header keys only.
_HEADER_KEYS = ("status", "changeSetId", "createdAt", "size", "mtime_ns")
_ENTRY_KEYS = _HEADER_KEYS + ("requestHash", "targetIds", "files")


def _usable_entry(entry, stat):
    """A terminal entry with its keys whose manifest file has not changed (size, mtime) since it was indexed."""
    return (isinstance(entry, dict) and entry.get("status") in TERMINAL_STATES and
            all(key in entry for key in (_HEADER_KEYS if entry.get("partial") is True else _ENTRY_KEYS)) and
            entry["size"] == stat.st_size and entry["mtime_ns"] == stat.st_mtime_ns)


def _index_entry(doc, stat):
    """Header facts plus what ID reservation, duplicate checks, history listings and repair checks need.

    `files` maps each journal path to its [beforeHash, afterHash] (None: no file); erased items
    carry no hashes and are left out. Only the header was verified. A manifest whose body cannot be
    summarized is marked partial so consumers load and check it in full (load_manifest names the file).
    """
    entry = {"status": doc["status"], "changeSetId": doc.get("changeSetId"), "createdAt": doc.get("createdAt"),
             "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    try:
        request = doc["request"]
        entry["requestHash"] = request["requestHash"]
        targets = {}
        for op in request["changeSet"]["operations"]:
            targets.setdefault(op["entity"], set()).add(op["targetId"])
        entry["targetIds"] = {kind: sorted(ids) for kind, ids in sorted(targets.items())}
        if "error" in doc:
            entry["error"] = doc["error"]
        entry["files"] = {item["path"]: [item["beforeHash"], item["afterHash"]]
                          for item in doc["files"] if "erased" not in item}
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        entry["partial"] = True
    return entry


def transaction_index(project, *, write=True, fresh=False):
    """Every transaction directory holding a manifest, keyed by transaction ID.

    The index under cache/ is derived and regenerable. A terminal manifest is re-read
    only when it is absent from the index or its size/mtime changed; non-terminal
    manifests are always re-read. `fresh` re-reads every manifest and reuses no cached
    entry (a repair decides from it what to write). A re-read manifest that is not JSON or whose
    status or transactionId is wrong raises RecoveryRequiredError. Its manifestHash and full
    contract (load_manifest) are checked by the operations that use that journal.
    """
    cached = _read_index(project)
    index = {}
    for directory in _transaction_entries(project):
        if directory.is_symlink() or not directory.is_dir():
            raise RecoveryRequiredError(f"invalid transaction directory: {directory.name}")
        path = safe_path(project, f"transactions/{directory.name}/manifest.json")
        if not path.exists():
            # A crash before publishing the first manifest cannot change a model.
            # atomic_write may have left an unreferenced temporary file here.
            continue
        stat = path.stat()
        entry = None if fresh else cached.get(directory.name)
        if _usable_entry(entry, stat):
            index[directory.name] = entry
            continue
        try:
            doc = decode_json(path.read_bytes())
            status = doc["status"]
            if status not in TRANSACTION_STATES or doc["transactionId"] != directory.name:
                raise ValueError("invalid transaction header")
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise RecoveryRequiredError(f"unreadable transaction: {directory.name}") from exc
        index[directory.name] = _index_entry(doc, stat)
    if write and index != cached and (index or cached):
        _write_index(project, index)
    return index


def refresh_transaction_index(project):
    """Best effort after a journal write under the gate; a failure leaves a stale index
    that the next gate rebuilds."""
    try:
        transaction_index(project)
    except (StoreError, OSError, ValueError, KeyError, TypeError):
        pass


def pending_transactions(project, *, write=False):
    """Non-terminal transaction IDs. Only the gate refreshes the derived index (write=True):
    recovery paths must not rewrite cache/ while an interrupted erasure owns it."""
    return [name for name, entry in transaction_index(project, write=write).items()
            if entry["status"] not in TERMINAL_STATES]


@contextmanager
def project_access(project, *, recovery=False, mode="write", wait=None, index=True):
    """Serialize a complete snapshot or transaction; nested Core calls reuse it.

    mode="read" shares the gate with other readers and is blocked by a writer;
    mode="write" is exclusive. The recovery barrier applies to both modes.
    wait is the bounded number of seconds to retry a busy gate (None: the
    process default set by set_default_wait, normally 0).
    index=False checks the recovery barrier without refreshing the derived
    transaction index in cache/ (a host hook writes no file).
    """
    root = Path(project).resolve(strict=True)
    if not root.is_dir():
        raise StoreError("project must be a directory")
    with project_lock(root, mode=mode, wait=wait):
        # While this thread holds the gate, no other process can create or finish a
        # journal, so a barrier already passed by an enclosing access still holds.
        # Rechecking it for every nested call rescanned all journals each time. An
        # enclosing recovery=True access never passed the barrier, so its nested
        # accesses are still checked.
        passed = _barrier_roots()
        if recovery or root in passed:
            yield root
            return
        from .erasure import pending_erasures
        # Erasures first: an interrupted erasure owns cache/ until it is resumed, so
        # no reader may regenerate the derived index underneath it.
        pending = pending_erasures(root)
        if pending:
            try:  # named too, without rewriting the index under the erasure
                transactions = pending_transactions(root)
            except RecoveryRequiredError:
                transactions = []
            raise RecoveryRequiredError("resume permanent erasure(s): " + ", ".join(pending),
                                        transaction_ids=transactions, erasure_ids=pending)
        pending = pending_transactions(root, write=index)
        if pending:
            raise RecoveryRequiredError("recover incomplete transaction(s): " + ", ".join(pending),
                                        transaction_ids=pending)
        _barrier.pid, _barrier.roots = os.getpid(), passed | {root}
        try:
            yield root
        finally:
            _barrier.roots = passed


def _barrier_roots():
    """Roots whose recovery barrier an enclosing access of this thread already passed."""
    return getattr(_barrier, "roots", frozenset()) if getattr(_barrier, "pid", None) == os.getpid() else frozenset()


def _try_lock(fd, mode):
    """One nonblocking attempt; returns the locked (offset, length) or None if busy."""
    if os.name == "nt":
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"\0")
        # msvcrt has no shared locks. A writer locks byte 0 plus every reader slot
        # as one region; each reader locks one free slot byte. Readers therefore
        # overlap any writer but never each other. Locking past EOF is allowed.
        regions = ([(0, 1 + _READER_SLOTS)] if mode == "write" else
                   [(slot, 1) for slot in range(1, 1 + _READER_SLOTS)])
        for offset, length in regions:
            os.lseek(fd, offset, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, length)
            except OSError:
                continue
            return offset, length
        return None
    try:
        fcntl.flock(fd, (fcntl.LOCK_EX if mode == "write" else fcntl.LOCK_SH) | fcntl.LOCK_NB)
    except BlockingIOError:
        return None
    return 0, 0


@contextmanager
def project_lock(project, *, mode="write", wait=None):
    """The shared OS gate, also usable before init publishes a new store.

    Existing-model callers must use project_access for the recovery barrier.
    The parent must exist. Never unlink this lock file after releasing it.

    Reentrancy within one thread: a write holder may nest read or write access;
    a read holder may nest read access only. Requesting write while holding
    read fails with StoreError instead of upgrading, because an upgrade could
    deadlock against another reader doing the same.
    """
    if mode not in ("read", "write"):
        raise StoreError(f"unknown project access mode: {mode}")
    path = Path(project)
    root = path.parent.resolve(strict=True) / path.name
    if root.is_symlink():
        raise StoreError("project lock target must not be a symlink")
    held = getattr(_held, "roots", {}) if getattr(_held, "pid", None) == os.getpid() else {}
    if root in held:
        if mode == "write" and held[root][1] == "read":
            raise StoreError("read access cannot be upgraded to write; release the read gate first")
        yield root
        return
    lock = root.with_name(root.name + ".lock")
    if lock.is_symlink():
        raise StoreError("lock file must not be a symlink")
    wait = _default_wait if wait is None else max(0.0, float(wait))
    deadline = time.monotonic() + wait
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock, flags, 0o600)
    acquired = None
    try:
        while True:
            acquired = _try_lock(fd, mode)
            if acquired is not None:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StoreBusyError("project is in use by another Core operation; retry later or wait (CLI --wait)")
            time.sleep(min(_POLL_INTERVAL, remaining))
        _held.pid = os.getpid()
        _held.roots = {**held, root: (fd, mode)}
        try:
            yield root
        finally:
            _held.roots = held
    finally:
        if acquired is not None:
            if os.name == "nt":
                os.lseek(fd, acquired[0], os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, acquired[1])
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def read_documents(project, folder, result=None):
    """{"<folder>/<name>.json": raw bytes} of one store folder, in name order. The folder's own path is checked
    once (safe_path); each file then only for being a symlink itself, since every component above it was just
    checked. Caller must hold project_access."""
    result = {} if result is None else result
    directory = safe_path(project, folder)
    for path in sorted(directory.glob("*.json")):
        rel = f"{folder}/{path.name}"
        if path.is_symlink():
            raise StoreError(f"symlink in managed path: {rel}")
        result[rel] = path.read_bytes()
    return result


def read_snapshot(project):
    """Raw canonical JSON bytes, keyed by actual path (IDs need not be filenames).

    Caller must hold project_access. Inputs, cache, and unrelated files are untouched.
    """
    result = {"config.json": safe_path(project, "config.json").read_bytes()}
    for folder in ("model/nodes", "model/edges", "model/views", "model/artifacts", "trash/nodes", "erasures/nodes", "changes"):
        read_documents(project, folder, result)
    return result


def recorded_changes(snapshot):
    """{id: (path, record)} of the ChangeSet files (changes/) in `snapshot` that read as a ChangeSet object: a
    string id and status and a list of operation objects. HistoryQuery checks every ChangeSet file in full;
    readers of the current model pass over a file that is not even this shape, and read fields with .get."""
    found = {}
    for path, raw in snapshot.items():
        if not path.startswith("changes/"):
            continue
        try:
            record = decode_json(raw)
        except (ValueError, UnicodeError):
            continue
        if (isinstance(record, dict) and isinstance(record.get("id"), str) and isinstance(record.get("status"), str)
                and isinstance(record.get("operations"), list)
                and all(isinstance(op, dict) for op in record["operations"])):
            found.setdefault(record["id"], (path, record))
    return found


def snapshot_hash(snapshot):
    hashes = {key: byte_hash(value) for key, value in sorted(snapshot.items())}
    return byte_hash(encode_json(hashes))


def sync_directory(directory):
    """POSIX durability barrier. Windows has no stdlib directory fsync."""
    if os.name != "nt":
        fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def ensure_directory(directory):
    directory = Path(directory)
    if not directory.exists():
        ensure_directory(directory.parent)
        directory.mkdir(exist_ok=True)
        sync_directory(directory.parent)
    if directory.is_symlink() or not directory.is_dir():
        raise StoreError(f"unsafe directory: {directory}")


def atomic_write(path, data):
    """Publish one file; multi-file consistency is provided by the journal."""
    path = Path(path)
    ensure_directory(path.parent)
    if path.is_symlink():
        raise StoreError(f"symlink target: {path}")
    fd, temporary = tempfile.mkstemp(prefix=".inspan-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_file(project, relative, data):
    path = safe_path(project, relative)
    if data is None:
        if path.exists():
            path.unlink()
            sync_directory(path.parent)
    else:
        atomic_write(path, data)


def read_optional(project, relative):
    path = safe_path(project, relative)
    return path.read_bytes() if path.exists() else None


def inspect_pending(project):
    """What a status display needs about interrupted work; never recovers or rewrites the index.

    The access barrier raises RecoveryRequiredError on the first pending journal. This
    read-only view lists every pending transaction and permanent erasure instead, and
    reports journals it cannot read under `unreadable` (they also block the barrier).
    """
    from .erasure import pending_erasures
    unreadable = []
    with project_access(project, recovery=True, mode="read") as root:
        try:
            erasures = [{"id": event_id} for event_id in pending_erasures(root)]
        except (ValueError, KeyError, TypeError, OSError) as exc:
            erasures = []
            unreadable.append({"kind": "erasure", "message": str(exc)})
        try:
            index = transaction_index(root, write=False)
        except (StoreError, OSError) as exc:
            index = {}
            unreadable.append({"kind": "transaction", "message": str(exc)})
    transactions = []
    for name, entry in sorted(index.items()):
        if entry["status"] in TERMINAL_STATES:
            continue
        item = {"id": name, "status": entry["status"], "changeSetId": entry.get("changeSetId")}
        if "error" in entry:
            item["error"] = entry["error"]
        transactions.append(item)
    blocked = transactions or erasures or unreadable
    return {"state": "recovery_required" if blocked else "ok", "transactions": transactions,
            "erasures": erasures, "unreadable": unreadable}
