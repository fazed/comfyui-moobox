"""The --changed selector of run_parallel.py: changed paths in, test plan out. Small made-up test and manager sources, no git."""
import unittest

from run_parallel import EVERY_CHANGE, SHARED, Plan, select, sources

TESTS = {
    "library_support": "import json\n",
    "test_manager_sync": "from library_support import fixture\nfrom manager.core.sync import SyncService\n",
}
CODE = {
    "manager/core/sync.py": "import os\n",
}


# Every non-empty plan also runs the text scan of the tracked files.
ONLY = {EVERY_CHANGE}


def plan(*paths):
    return select(list(paths), TESTS, CODE)


class Select(unittest.TestCase):
    def assertFull(self, result: Plan):
        self.assertIsNone(result.python)
        self.assertTrue(result.js and result.typecheck and result.dist_check)
        self.assertEqual(result.vitest, ["*"])
        self.assertIn("full suite", result.reasons[0])

    def test_no_changes_run_nothing(self):
        result = plan()
        self.assertEqual((result.python, result.js, result.vitest, result.typecheck, result.dist_check, result.reasons), (set(), False, [], False, False, []))

    def test_every_shared_file_runs_everything(self):
        for path in sorted(SHARED) + ["tests/manager/fixtures/library/tree.json", "ui/scripts/source-hash.cjs"]:
            with self.subTest(path):
                self.assertFull(plan(path))

    def test_unknown_files_run_everything(self):
        for path in ("assets/basic.json", "tests/format_cases.json", "new_node.py", ".gitignore", "manager/core/nested/deep.py"):
            with self.subTest(path):
                self.assertFull(plan(path))

    def test_ui_components(self):
        result = plan("ui/src/components/Grid.vue")
        self.assertEqual((result.python, result.vitest, result.typecheck, result.dist_check), (ONLY, ["src/components/Grid.vue"], True, True))
        self.assertTrue(result.reasons[0].startswith("ui code:"))

    def test_plan_for_the_real_pack(self):
        # Every manager module reaches at least one test or falls back to the full suite; none raises.
        tests, code = sources()
        for path in code:
            with self.subTest(path):
                result = select([path], tests, code)
                self.assertTrue(result.python is None or result.python, result.reasons)
        self.assertIn("test_manager_sync", select(["manager/core/sync.py"], tests, code).python)


if __name__ == "__main__":
    unittest.main()
