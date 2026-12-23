"""Tests for MenuStore and GitSync against the real Hiran menu repository."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BOT_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BOT_DIR.parent
sys.path.insert(0, str(BOT_DIR))

from git_sync import GitSync
from menu_store import MenuStore, update_frontmatter_over


class TestMenuStore(unittest.TestCase):
    def test_load_real_repository_menu(self) -> None:
        store = MenuStore(REPO_ROOT)
        categories, items = store.load_snapshot()

        # 15 real categories (excluding contact.md, index.md, tozihat.md)
        self.assertEqual(len(categories), 15)
        self.assertEqual(categories[0].category_id, "coffee")
        self.assertEqual(categories[-1].category_id, "boiling")

        # 150 item files minus 3 draft items = 147 active items
        self.assertEqual(len(items), 147)
        filenames = {item.filename for item in items}
        self.assertNotIn("boiling_17_grape.md", filenames)
        self.assertNotIn("boiling_21_2-apples-nectarines.md", filenames)
        self.assertNotIn("boiling_24_mint-orange.md", filenames)

        # Ensure every callback_data fits well inside Telegram's 64-byte limit
        for cat in categories:
            cb = f"c:{cat.category_id}:99".encode("utf-8")
            self.assertLessEqual(len(cb), 64)
        for item in items:
            cb = f"t:{item.item_id}:1:c:99".encode("utf-8")
            self.assertLessEqual(len(cb), 64)
            self.assertTrue(item.name_fa)

    def test_update_existing_over_line_surgically(self) -> None:
        sample = (
            "---\n"
            'name_fa: "سالاد سزار گریل"\n'
            "weight: 10\n"
            "price: 1420\n"
            "type: item\n"
            "category_id: appetizer\n"
            "ingredients_fa: [کاهو پیچ, مرغ گریل]\n"
            "vegan: false\n"
            "over: false\n"
            "---\n"
        )
        # Idempotent when already false
        unchanged, changed = update_frontmatter_over(sample, False)
        self.assertFalse(changed)
        self.assertEqual(unchanged, sample)

        # Flip false -> true
        updated, changed = update_frontmatter_over(sample, True)
        self.assertTrue(changed)
        self.assertEqual(updated, sample.replace("over: false", "over: true"))

        # Idempotent when already true
        unchanged2, changed2 = update_frontmatter_over(updated, True)
        self.assertFalse(changed2)
        self.assertEqual(unchanged2, updated)

        # Flip true -> false
        reverted, changed3 = update_frontmatter_over(updated, False)
        self.assertTrue(changed3)
        self.assertEqual(reverted, sample)

    def test_insert_over_line_when_missing(self) -> None:
        sample = (
            "---\n"
            'name_fa: "شهریار"\n'
            "weight: 11\n"
            "type: item\n"
            "category_id: boiling\n"
            "---\n"
        )
        # Missing `over` already means available (`false`)
        unchanged, changed = update_frontmatter_over(sample, False)
        self.assertFalse(changed)
        self.assertEqual(unchanged, sample)

        # Marking sold out inserts `over: true` right before closing ---
        updated, changed = update_frontmatter_over(sample, True)
        self.assertTrue(changed)
        expected = (
            "---\n"
            'name_fa: "شهریار"\n'
            "weight: 11\n"
            "type: item\n"
            "category_id: boiling\n"
            "over: true\n"
            "---\n"
        )
        self.assertEqual(updated, expected)

    def test_git_sync_end_to_end_with_local_bare_remote(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bare_remote = tmp_path / "remote.git"
            seed_repo = tmp_path / "seed"
            bot_repo = tmp_path / "bot_repo"

            subprocess.run(["git", "init", "--bare", "-b", "main", str(bare_remote)], check=True, capture_output=True)
            subprocess.run(["git", "init", "-b", "main", str(seed_repo)], check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=seed_repo, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=seed_repo, check=True)

            # Copy menu files into seed repo
            shutil.copytree(REPO_ROOT / "content" / "fa" / "menu", seed_repo / "content" / "fa" / "menu")
            subprocess.run(["git", "add", "."], cwd=seed_repo, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=seed_repo, check=True, capture_output=True)
            subprocess.run(["git", "remote", "add", "origin", str(bare_remote)], cwd=seed_repo, check=True)
            subprocess.run(["git", "push", "-u", "origin", "main"], cwd=seed_repo, check=True, capture_output=True)

            git_sync = GitSync(repo_dir=bot_repo, repo_url=str(bare_remote), branch="main")
            store = MenuStore(bot_repo)

            async def run_flow() -> None:
                await git_sync.ensure_ready()
                items = store.load_items()
                target = next(i for i in items if i.filename == "appetizer_10_salad-caesar-grilled.md")
                self.assertFalse(target.over)

                def mark_over():
                    changed = store.set_item_over(target.filename, True)
                    return changed, [target.rel_path], "menu: mark caesar salad over"

                pushed = await git_sync.apply_and_push(mark_over)
                self.assertTrue(pushed)

                # Repeating the same change should be a no-op
                pushed_again = await git_sync.apply_and_push(mark_over)
                self.assertFalse(pushed_again)

                # Verify remote has the commit
                log_out = subprocess.run(
                    ["git", "log", "-1", "--pretty=%s"],
                    cwd=bare_remote,
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                self.assertEqual(log_out, "menu: mark caesar salad over")

                # Verify updated state in store
                reloaded = store.find_item_by_id(target.item_id)
                self.assertIsNotNone(reloaded)
                assert reloaded is not None
                self.assertTrue(reloaded.over)

            asyncio.run(run_flow())


if __name__ == "__main__":
    unittest.main()
