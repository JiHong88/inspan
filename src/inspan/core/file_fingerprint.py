"""Read a bounded, checked file snapshot without modifying application files.

Hashes describe bytes, not correctness or a test result. The caller supplies the
trusted application root; only an explicit relative file below it is inspected.
"""
import errno
import hashlib
import os
from pathlib import Path
import re
import stat

_CHUNK_SIZE = 1024 * 1024
_RESERVED = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.IGNORECASE)


class FingerprintError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

    def as_dict(self):
        return {"code": self.code, "message": str(self)}


def relative_file_path(value):
    """Accept one portable, unambiguous path; never normalize traversal away."""
    if not isinstance(value, str) or not value:
        raise FingerprintError("INVALID_FILE_PATH", "an explicit relative file path is required")
    parts = value.split("/")
    if (any(not part or part in (".", "..") for part in parts)
            or any(ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF
                   or char in '\\:*?"<>|' for char in value)
            or any(part.endswith((".", " ")) or _RESERVED.match(part) for part in parts)):
        raise FingerprintError("INVALID_FILE_PATH", "use a normalized relative path with portable file names")
    if any(part.casefold() in (".inspan", ".inspan.lock", ".git") for part in parts):
        raise FingerprintError("INVALID_FILE_PATH", "managed design and Git internals are not application artifacts")
    return value


def _read_capture(fd, size, limit):
    """SHA-256 of the first `size` bytes (the size at open), and a prefix of up to `limit` bytes."""
    digest, total = hashlib.sha256(), 0
    prefix = bytearray()
    while total < size:
        data = os.read(fd, min(_CHUNK_SIZE, size - total))
        if not data:
            break
        total += len(data)
        digest.update(data)
        if len(prefix) < limit:
            prefix.extend(data[:limit - len(prefix)])
    return digest.hexdigest(), total, bytes(prefix)


def _check_type(info, directory):
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if stat.S_ISLNK(info.st_mode) or reparse:
        raise FingerprintError("UNSAFE_FILE", "symbolic links and reparse points are not supported")
    if not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
        raise FingerprintError("UNSAFE_FILE", "artifact paths must traverse directories to a regular file")


def fingerprint_file(application_root, relative_path):
    """Return path, SHA-256 and byte size, or an explicit missing/unsafe/read error.

    Every path component is checked with lstat (no symlinks, directories down to
    a regular file) and the file is opened with no-follow semantics. An edit made
    while or after reading shows up as a changed file on the next observation.
    """
    return _observe(application_root, relative_path)


def read_application_file(application_root, relative_path, *, max_bytes):
    """Bytes of one application file, read with the same checks as fingerprint_file.

    Raises FILE_TOO_LARGE above `max_bytes` instead of reading a partial file.
    """
    return _observe(application_root, relative_path, capture=max_bytes, max_bytes=max_bytes)['bytes']


def _os_failure(error, path):
    """The FingerprintError for an OSError met while observing `path` (missing, unsafe or unreadable)."""
    if error.errno == errno.ENOENT:
        code = "FILE_MISSING"
    elif error.errno in (errno.ELOOP, errno.ENOTDIR):
        code = "UNSAFE_FILE"
    else:
        code = "FILE_UNREADABLE"
    return FingerprintError(code, f"cannot observe {path}: {error.strerror or type(error).__name__}")


def _observe(application_root, relative_path, **options):
    path = relative_file_path(relative_path)
    try:
        root = Path(application_root).resolve(strict=True)
        return _fingerprint(root, path, **options)
    except FingerprintError:
        raise
    except OSError as error:
        raise _os_failure(error, path) from error


def read_source_file(source, *, max_bytes=20 * 1024 * 1024, capture_bytes=48004):
    """Read an explicitly designated input, including an inputs/ file.

    The selected parent is the trusted root; the leaf cannot be a symlink. Uses
    the same file checks as Artifact observations, without registering an
    Artifact or copying the input into the canonical model. A missing, unsafe or
    unreadable file raises FingerprintError (FILE_MISSING, UNSAFE_FILE,
    FILE_UNREADABLE) like fingerprint_file, never a bare OSError.
    """
    path = Path(source).expanduser().absolute()
    if not isinstance(capture_bytes, int) or isinstance(capture_bytes, bool) or not 0 <= capture_bytes <= max_bytes:
        raise FingerprintError('INVALID_FILE_PATH', 'invalid source capture size')
    name = relative_file_path(path.name)
    try:
        root = path.parent.resolve(strict=True)
        result = _fingerprint(root, name, capture=capture_bytes, max_bytes=max_bytes)
    except FingerprintError:
        raise
    except OSError as error:
        raise _os_failure(error, path.name) from error
    return {**result, 'path': str(root / path.name)}


def _fingerprint(root, path, *, capture=None, max_bytes=None):
    _check_type(os.lstat(root), True)
    current = root
    parts = path.split("/")
    for index, part in enumerate(parts):
        current = current / part
        _check_type(os.lstat(current), index < len(parts) - 1)
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    fd = os.open(current, flags)
    try:
        info = os.fstat(fd)
        _check_type(info, False)
        if max_bytes is not None and info.st_size > max_bytes:
            raise FingerprintError('FILE_TOO_LARGE', f'input exceeds {max_bytes} bytes')
        digest, size, prefix = _read_capture(fd, info.st_size, capture or 0)
    finally:
        os.close(fd)
    result = {"path": path, "sha256": digest, "size": size}
    return result if capture is None else {**result, 'bytes': prefix}
