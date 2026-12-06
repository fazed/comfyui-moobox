"""Reading and saving the text of a wildcard pack."""
import unittest
from pathlib import Path

from filelibs_support import FileLibraryCase


class Edit(FileLibraryCase):
    async def test_a_saved_pack_is_read_again_and_keeps_its_activation(self):
        await self.post("wildcards/activate", {"file_path": "{C}/colors.txt"})
        _, read = await self.get("wildcards/file?file_path={C}/colors.txt")
        self.assertEqual(read["content"], Path(self.C, "colors.txt").read_text(encoding="utf-8"))
        before = self.context.wildcards.revision_sync()
        response, body = await self.post("wildcards/file", {"file_path": "{C}/colors.txt", "content": "cyan\nmagenta\n", "base_sha256": read["sha256"]})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(Path(self.C, "colors.txt").read_text(encoding="utf-8"), "cyan\nmagenta\n")
        self.assertEqual((body["resource"]["active"], body["resource"]["value_count"]), (True, 2))
        self.assertGreater(self.context.wildcards.revision_sync(), before)
        _, values = await self.get("wildcards/entries?file_path={C}/colors.txt&key=colors")
        self.assertEqual(values["values"], ["cyan", "magenta"])

    async def test_a_pack_that_changed_on_disk_is_not_overwritten(self):
        _, read = await self.get("wildcards/file?file_path={C}/colors.txt")
        Path(self.C, "colors.txt").write_text("other\n", encoding="utf-8")
        response, body = await self.post("wildcards/file", {"file_path": "{C}/colors.txt", "content": "mine\n", "base_sha256": read["sha256"]})
        self.assertEqual((response.status, body["code"]), (409, "conflict"))
        self.assertEqual(Path(self.C, "colors.txt").read_text(encoding="utf-8"), "other\n")

    async def test_a_zip_and_an_unknown_pack_are_refused(self):
        response, body = await self.get("wildcards/file?file_path={C}/pack.zip")
        self.assertEqual((response.status, body["code"]), (400, "unsupported_format"))
        response, _ = await self.get("wildcards/file?file_path={C}/missing.txt")
        self.assertEqual(response.status, 404)
        response, _ = await self.post("wildcards/file", {"file_path": "{C}/colors.txt", "content": 5, "base_sha256": "x"})
        self.assertEqual(response.status, 400)

    async def test_a_new_pack_is_listed_inactive_and_never_replaces_a_file(self):
        response, body = await self.post("wildcards/create", {"name": "fruit", "content": "apple\npear\n"})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(Path(self.C, "fruit.txt").read_text(encoding="utf-8"), "apple\npear\n")
        self.assertEqual((body["resource"]["file_path"], body["resource"]["active"], body["resource"]["value_count"]), (f"{self.C}/fruit.txt", False, 2))
        response, body = await self.post("wildcards/create", {"name": "blank.yaml"})
        self.assertEqual((response.status, body["resource"]["file_path"]), (200, f"{self.C}/blank.yaml"), body)
        if Path(self.C, "FRUIT.txt").exists():
            response, body = await self.post("wildcards/create", {"name": "FRUIT.txt", "content": "other\n"})
            self.assertEqual((response.status, body["code"]), (409, "exists"))
        self.assertEqual(Path(self.C, "fruit.txt").read_text(encoding="utf-8"), "apple\npear\n")
        response, _ = await self.post("wildcards/create", {"name": "../escape"})
        self.assertEqual(response.status, 400)
        self.assertFalse(Path(self.C).parent.joinpath("escape.txt").exists())


if __name__ == "__main__":
    unittest.main()
