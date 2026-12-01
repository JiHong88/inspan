"""File evidence must be explicit, free of links, bounded and read-only."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import errno
import hashlib
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from fs_support import symlink_or_skip

ROOT = Path(__file__).resolve().parents[1]
from inspan.core import file_fingerprint as files


class FileFingerprintTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="inspan-file-evidence-")
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name).resolve()
        (self.project / "src").mkdir()
        self.target = self.project / "src/example.py"
        self.target.write_bytes(b"value = 1\n")

    def observe(self, path="src/example.py"):
        return files.fingerprint_file(self.project, path)

    def failure(self, code, action):
        with self.assertRaises(files.FingerprintError) as caught:
            action()
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_hashes_exact_bytes_and_does_not_modify_source_or_unrelated_files(self):
        other = self.project / "unrelated.txt"
        other.write_bytes(b"keep")
        before = {p.relative_to(self.project): p.read_bytes() for p in self.project.rglob("*") if p.is_file()}
        result = self.observe()
        self.assertEqual(result, {"path": "src/example.py", "sha256": hashlib.sha256(b"value = 1\n").hexdigest(), "size": 10})
        self.assertEqual(before, {p.relative_to(self.project): p.read_bytes() for p in self.project.rglob("*") if p.is_file()})

    def test_empty_binary_and_large_files_have_content_hashes(self):
        for data in (b"", bytes(range(256)), b"a" * (files._CHUNK_SIZE * 2 + 19)):
            with self.subTest(size=len(data)):
                self.target.write_bytes(data)
                result = self.observe()
                self.assertEqual(result["size"], len(data))
                self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())

    def test_changed_content_with_same_size_and_mtime_is_detectable(self):
        before, metadata = self.observe(), self.target.stat()
        self.target.write_bytes(b"value = 2\n")
        os.utime(self.target, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
        after = self.observe()
        self.assertEqual(before["size"], after["size"])
        self.assertEqual(self.target.stat().st_mtime_ns, metadata.st_mtime_ns)
        self.assertNotEqual(before["sha256"], after["sha256"])

    def test_metadata_only_change_does_not_create_a_different_content_version(self):
        before, metadata = self.observe(), self.target.stat()
        os.utime(self.target, ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 1000000000))
        self.assertEqual(self.observe(), before)

    def test_missing_parent_and_deleted_file_are_explicit(self):
        self.failure("FILE_MISSING", lambda: self.observe("absent/file.py"))
        self.target.unlink()
        self.failure("FILE_MISSING", self.observe)

    def test_traversal_absolute_glob_and_ambiguous_paths_are_rejected_before_reading(self):
        for path in (None, "", "../outside", "src/../example.py", "/tmp/example.py", "src//example.py",
                     "./src/example.py", "src/", "C:/example.py", "src\\example.py", "src/*.py",
                     "src/file\n.py", "src/a\x00b", "src/CON.py", "src/file.", "src/file ", "src/\ud800.py"):
            with self.subTest(path=path), patch.object(files.os, "read") as read:
                self.failure("INVALID_FILE_PATH", lambda: self.observe(path))
                read.assert_not_called()

    def test_management_and_git_data_are_not_artifacts(self):
        for path in (".inspan/config.json", "other/.inspan/node.json", ".inspan.lock", ".git/config"):
            with self.subTest(path=path):
                self.failure("INVALID_FILE_PATH", lambda: self.observe(path))

    def test_spaces_unicode_and_hidden_application_files_are_explicit_paths(self):
        for name in ("사용자 화면.py", ".env.example", "my test.py"):
            with self.subTest(name=name):
                (self.project / "src" / name).write_bytes(b"example")
                self.assertEqual(self.observe("src/" + name)["sha256"], hashlib.sha256(b"example").hexdigest())

    def test_directory_is_not_read_as_a_file(self):
        self.failure("UNSAFE_FILE", lambda: self.observe("src"))

    def test_file_and_directory_symlinks_including_broken_links_are_rejected(self):
        if not hasattr(os, "symlink"):
            self.skipTest("symlinks unavailable")
        for name, target in (("linked.py", self.target), ("linked-dir", self.project / "src"),
                             ("broken.py", self.project / "missing")):
            symlink_or_skip(self, self.project / name, target, target_is_directory=target.is_dir())
        for path in ("linked.py", "linked-dir/example.py", "broken.py"):
            with self.subTest(path=path):
                self.failure("UNSAFE_FILE", lambda: self.observe(path))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO requires POSIX")
    def test_fifo_is_rejected_without_blocking_on_open(self):
        os.mkfifo(self.project / "pipe")
        self.failure("UNSAFE_FILE", lambda: self.observe("pipe"))

    def test_read_permission_error_remains_unknown_not_a_missing_or_empty_file(self):
        with patch.object(files.os, "read", side_effect=PermissionError(errno.EACCES, "denied")):
            self.failure("FILE_UNREADABLE", self.observe)

    def test_growing_file_read_is_bounded_to_the_size_at_open(self):
        original = files.os.read

        def reading(fd, size):
            data = original(fd, size)
            with self.target.open("ab") as writer:
                writer.write(b"more")
            return data

        with patch.object(files.os, "read", side_effect=reading) as read:
            result = self.observe()
            self.assertEqual(read.call_count, 1)
        self.assertEqual(result, {"path": "src/example.py", "sha256": hashlib.sha256(b"value = 1\n").hexdigest(), "size": 10})

    def test_reparse_point_metadata_is_rejected(self):
        class ReparseInfo:
            st_mode = stat.S_IFREG
            st_file_attributes = 0x400
        with patch.object(files.stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400, create=True):
            self.failure("UNSAFE_FILE", lambda: files._check_type(ReparseInfo(), False))


if __name__ == "__main__":
    unittest.main()
