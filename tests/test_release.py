"""The registry version in pyproject.toml is the version MooBox LM reports."""
import sys
import tomllib
import unittest
from pathlib import Path

PACK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACK))
from manager.core.version import VERSION


class ReleaseVersion(unittest.TestCase):
    def test_pyproject_version_matches_manager_version(self):
        project = tomllib.loads((PACK / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["version"], VERSION)


if __name__ == "__main__":
    unittest.main()
