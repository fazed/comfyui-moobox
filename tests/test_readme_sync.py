"""README.md's generated parts match the code: scripts/update_readme.py --check passes, and its hand-written cells survive a run."""
import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

PACK = Path(__file__).resolve().parent.parent
SCRIPT = PACK / "scripts" / "update_readme.py"
spec = importlib.util.spec_from_file_location("update_readme", SCRIPT)
update_readme = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update_readme)


def readme() -> str:
    with open(PACK / "README.md", encoding="utf-8", newline="") as file:
        return file.read().replace("\r\n", "\n")


class ReadmeSync(unittest.TestCase):
    def test_check_passes(self):
        done = subprocess.run([sys.executable, str(SCRIPT), "--check"], cwd=PACK, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, f"README.md is stale, run python scripts/update_readme.py\n{done.stdout}{done.stderr}")

    def test_every_registered_node_has_a_row(self):
        text = readme()
        for name, path in update_readme.registered():
            with self.subTest(name):
                self.assertIn(f"`{update_readme.schema(name, path)['node_id']}`", text)

    def test_hand_written_cells_are_kept_and_generated_cells_restored(self):
        text = readme().replace("| `MooBoxSeeds` | Up to 16 seeds", "| `MooBoxSeeds` | Edited. Up to 16 seeds")
        result, changed, problems = update_readme.render(text)
        self.assertIn("| `MooBoxSeeds` | Edited. Up to 16 seeds", result)
        self.assertEqual((changed, problems), ([], []))

    def test_missing_description_and_part_are_reported(self):
        text = readme().replace("| `MooBoxSeeds` | Up to 16 seeds: fixed, counting up, counting down or random. |", "| `MooBoxSeeds` |  |")
        text = text.replace("<!-- generated:environment -->", "").replace("<!-- /generated:environment -->", "")
        problems = update_readme.render(text)[2]
        self.assertIn("README.md has no <!-- generated:environment --> ... <!-- /generated:environment --> part", problems)
        self.assertIn("node MooBoxSeeds: write its 'What it does' cell in README.md", problems)


if __name__ == "__main__":
    unittest.main()
