"""Unit tests for ssh_cleaner_core."""

from __future__ import annotations

import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ssh_cleaner_core import (
    UnsafeTargetError,
    inspect_ssh_dir,
    is_standard_ssh_name,
    permanently_delete_directory,
    permanently_delete_entries,
    validate_target_dir,
)


class SshCleanerCoreTests(unittest.TestCase):
    def test_validate_blocks_protected_paths(self) -> None:
        for dangerous in ["/", str(Path.home()), "/etc", ""]:
            ok, _target, err = validate_target_dir(dangerous)
            self.assertFalse(ok, f"Expected {dangerous!r} to be blocked")
            self.assertTrue(err)

    def test_validate_blocks_symlink_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            real_dir = tmp_path / "real_ssh"
            real_dir.mkdir()
            link_dir = tmp_path / ".ssh"
            link_dir.symlink_to(real_dir)

            ok, _target, err = validate_target_dir(str(link_dir))
            self.assertFalse(ok)
            self.assertIn("symbolic link", err)

    def test_inspect_counts_entries_without_following_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            outside_dir = tmp_path / "outside"
            outside_dir.mkdir()
            (outside_dir / "secret.txt").write_text("keep-me", encoding="utf-8")

            ssh_dir = tmp_path / ".ssh"
            ssh_dir.mkdir()
            (ssh_dir / "id_ed25519").write_bytes(b"12345")
            (ssh_dir / "config").write_text("Host *\n", encoding="utf-8")
            sub = ssh_dir / "sockets"
            sub.mkdir()
            (sub / "mux").write_bytes(b"abc")
            (ssh_dir / "ext_link").symlink_to(outside_dir)

            summary = inspect_ssh_dir(ssh_dir)
            self.assertTrue(summary.exists)
            self.assertTrue(summary.is_dir)
            self.assertEqual(summary.file_count, 3)
            self.assertEqual(summary.dir_count, 1)
            self.assertEqual(summary.symlink_count, 1)
            self.assertEqual(summary.total_bytes, 5 + len("Host *\n") + 3)
            self.assertEqual([e.name for e in summary.entries], ["sockets", "config", "ext_link", "id_ed25519"])

    def test_permanently_delete_entire_ssh_directory_with_readonly_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            outside_file = tmp_path / "outside.txt"
            outside_file.write_text("must-survive", encoding="utf-8")

            ssh_dir = tmp_path / ".ssh"
            ssh_dir.mkdir()
            key_file = ssh_dir / "id_rsa"
            key_file.write_text("private-key-bytes", encoding="utf-8")
            os.chmod(key_file, stat.S_IRUSR)  # 0400 read-only

            sub = ssh_dir / "controlmasters"
            sub.mkdir()
            (sub / "sock").write_text("1", encoding="utf-8")
            (ssh_dir / "link_outside").symlink_to(outside_file)

            result = permanently_delete_directory(str(ssh_dir))
            self.assertTrue(result.success)
            self.assertFalse(ssh_dir.exists())
            self.assertTrue(outside_file.exists())
            self.assertEqual(outside_file.read_text(encoding="utf-8"), "must-survive")

    def test_non_ssh_folder_name_requires_confirmation_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            custom_dir = Path(tmp) / "custom_folder"
            custom_dir.mkdir()
            (custom_dir / "key").write_text("abc", encoding="utf-8")

            self.assertFalse(is_standard_ssh_name(custom_dir))
            with self.assertRaises(UnsafeTargetError):
                permanently_delete_directory(str(custom_dir), confirm_non_ssh=False)
            self.assertTrue(custom_dir.exists())

            result = permanently_delete_directory(str(custom_dir), confirm_non_ssh=True)
            self.assertTrue(result.success)
            self.assertFalse(custom_dir.exists())

    def test_permanently_delete_selected_entries_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ssh_dir = Path(tmp) / ".ssh"
            ssh_dir.mkdir()
            (ssh_dir / "id_ed25519").write_text("key1", encoding="utf-8")
            (ssh_dir / "known_hosts").write_text("host1", encoding="utf-8")
            sub = ssh_dir / "old_keys"
            sub.mkdir()
            (sub / "old").write_text("oldkey", encoding="utf-8")

            result = permanently_delete_entries(str(ssh_dir), ["id_ed25519", "old_keys"])
            self.assertTrue(result.success)
            self.assertTrue(ssh_dir.exists())
            self.assertFalse((ssh_dir / "id_ed25519").exists())
            self.assertFalse((ssh_dir / "old_keys").exists())
            self.assertTrue((ssh_dir / "known_hosts").exists())

    def test_permanently_delete_entries_blocks_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            victim = tmp_path / "victim.txt"
            victim.write_text("safe", encoding="utf-8")
            ssh_dir = tmp_path / ".ssh"
            ssh_dir.mkdir()

            result = permanently_delete_entries(str(ssh_dir), ["../victim.txt"])
            self.assertFalse(result.success)
            self.assertTrue(victim.exists())
            self.assertTrue(result.errors)


if __name__ == "__main__":
    unittest.main()
