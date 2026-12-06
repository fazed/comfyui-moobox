"""The registry version in pyproject.toml is the version MooBox LM reports. It reads the file: the publish job has no aiohttp, which importing `manager` needs."""
import re
import tomllib
import unittest
from pathlib import Path

PACK = Path(__file__).resolve().parents[1]


class ReleaseVersion(unittest.TestCase):
    def test_pyproject_version_matches_manager_version(self):
        project = tomllib.loads((PACK / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        version = re.search(r'^VERSION = "(.+)"', (PACK / "manager" / "core" / "version.py").read_text(encoding="utf-8"), re.M).group(1)
        self.assertEqual(project["version"], version)


if __name__ == "__main__":
    unittest.main()
