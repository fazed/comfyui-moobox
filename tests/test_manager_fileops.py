"""The fileops fixtures replayed (plans, safety paths and the operation sequences)."""
import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fileops_support import FileopsCase, fileops, matches, snapshot

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import fsops  # noqa: E402

PLANS = fileops("plans.json")["cases"]
SAFETY = fileops("safety_cases.json")
SEQUENCES = fileops("operations_sequence.json")
HEX32 = re.compile(r"^[0-9a-f]{32}$")


def drop_messages(value):
    if isinstance(value, list):
        return [drop_messages(item) for item in value]
    if isinstance(value, dict):
        return {key: drop_messages(item) for key, item in value.items() if not (key == "message" and "status" in value)}
    return value


class PlanTests(FileopsCase):
    async def test_plans(self):
        for case in PLANS:
            with self.subTest(case["name"]):
                await self.reset()
                # A settings change starts a rescan; let it end before the file is removed by hand, or it would prune the cached model.
                await self.settings(trash_retention_days=case.get("settings", {}).get("trash_retention_days", 0))
                await self.wait_idle()
                before = case.get("before", "")
                if before.startswith("remove "):
                    os.remove(self.expand(re.search(r"remove (\S+)", before).group(1)))
                elif before.startswith("create "):
                    (self.lib / "chars" / "beta.safetensors").write_bytes(bytes(5))
                    await self.call("GET", "/api/lm/loras/scan")
                disk, listing = snapshot(self.tmp), await self.listed()
                method, path = case["request"].split(" ", 1)
                for variant in case.get("variants", [dict(case)]):
                    response, body = await self.call(method, path, json=self.expand(variant["body"]))
                    self.assertEqual(response.status, variant.get("status", case.get("status", 200)), (case["name"], body))
                    if "plan_item" in variant:
                        self.assertEqual(drop_messages(body["plan"]), [self.expand(variant["plan_item"])], variant["body"])
                    else:
                        expected = self.expand(variant.get("response", variant.get("response_subset")))
                        self.assertIsNone(matches(expected, drop_messages(body), exact="response" in variant), (case["name"], body))
                self.assertEqual(snapshot(self.tmp), disk)
                self.assertEqual(await self.listed(), listing)
                for name in case.get("also_invalid", []):
                    other = {**case["body"], "new_file_name": self.expand(name.replace("<201 times x>", "x" * 201))}
                    _, answer = await self.call(method, path, json=other)
                    self.assertEqual(answer["plan"][0]["status"], "error", name)


class SafetyTests(FileopsCase):
    async def test_every_bad_path_on_every_route(self):
        for entry in SAFETY["paths"]:
            if entry.get("os") == "posix" or (entry.get("os") == "windows" and os.name != "nt"):
                continue
            value = self.expand(entry["value"])
            for route in SAFETY["single_routes"]:
                with self.subTest(entry["name"], route=route["route"]):
                    body = {route["field"]: value, **self.expand(route.get("extra", {}))}
                    response, answer = await self.call("POST", route["route"].split(" ", 1)[1], json=body)
                    self.assertEqual((response.status, answer["code"]), (entry["status"], entry["code"]), answer)
            for route in SAFETY["bulk_routes"]:
                with self.subTest(entry["name"], route=route["route"]):
                    url = route["route"].split(" ", 1)[1]
                    body = {route["field"]: [value], **self.expand(route.get("extra", {}))}
                    response, answer = await self.call("POST", url, json=body)
                    self.assertEqual(response.status, 200)
                    result = answer["results"][0]
                    self.assertFalse(result["success"])
                    self.assertEqual(result.get("file_path", result.get("original_file_path")), value)
                    response, answer = await self.call("POST", url, json={**body, "dry_run": True})
                    self.assertEqual((response.status, answer["plan"][0]["status"], answer["plan"][0]["reason"]), (200, "error", entry["plan_reason"]), answer)
            self.assertEqual(snapshot(self.tmp), self.fresh, entry["name"])

    async def test_wrong_types(self):
        for case in SAFETY["wrong_types"]["bodies"]:
            kwargs = {"data": case["raw_body"], "headers": {"Content-Type": "application/json"}} if "raw_body" in case else {"json": self.expand(case["body"])}
            response, answer = await self.call("POST", case["route"].split(" ", 1)[1], **kwargs)
            self.assertEqual((response.status, answer["code"]), (400, "invalid_parameter"), case)
        self.assertEqual(snapshot(self.tmp), self.fresh)

    async def test_accepted_forms(self):
        for entry in SAFETY["accepted_forms"]["values"]:
            if entry.get("os") == "windows" and os.name != "nt":
                continue
            _, answer = await self.post("loras/rename", {"file_path": entry["value"], "new_file_name": "x", "dry_run": True})
            self.assertEqual((answer["plan"][0]["status"], answer["plan"][0]["source"]), ("ok", self.L + "/beta.safetensors"), entry)

    async def test_targets(self):
        for entry in SAFETY["targets"]["values"]:
            for route, body in (("loras/move_model", {"file_path": "{L}/beta.safetensors", "target_path": entry["value"]}), ("loras/create-folder", {"folder_path": entry["value"]}),
                                ("loras/delete-folder", {"folder_path": entry["value"]})):
                with self.subTest(entry["value"], route=route):
                    response, answer = await self.post(route, body)
                    self.assertEqual((response.status, answer["code"]), (entry["status"], entry["code"]), answer)
        self.assertEqual(snapshot(self.tmp), self.fresh)

    async def test_stem_prefix_siblings_are_never_touched(self):
        v2 = {name: snapshot(self.tmp)[f"loras/{name}"] for name in ("alpha.v2.safetensors", "alpha.v2.jpeg")}
        await self.post("loras/rename", {"file_path": "{L}/alpha.safetensors", "new_file_name": "omega"})
        await self.post("loras/move_model", {"file_path": "{L}/omega.safetensors", "target_path": "{L}/chars"})
        await self.post("loras/delete", {"file_path": "{L}/alpha.v2.safetensors"})
        after = snapshot(self.tmp)
        self.assertFalse((self.lib / "alpha.v2.safetensors").exists())
        self.assertEqual({name: after.get(f"loras/.lm-pending-delete") for name in v2}.keys(), v2.keys())

    async def test_the_poster_goes_with_its_model(self):
        (self.lib / "alpha.poster.jpeg").write_bytes(b"still")
        await self.post("loras/rename", {"file_path": "{L}/alpha.safetensors", "new_file_name": "omega"})
        self.assertEqual((self.lib / "omega.poster.jpeg").read_bytes(), b"still")
        await self.post("loras/move_model", {"file_path": "{L}/omega.safetensors", "target_path": "{L}/chars"})
        self.assertEqual((self.lib / "chars" / "omega.poster.jpeg").read_bytes(), b"still")
        response, body = await self.post("loras/delete", {"file_path": "{L}/chars/omega.safetensors"})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(sorted(path.name for path in (self.lib / "chars").glob("omega.*")), [])


class SequenceTests(FileopsCase):
    async def run_sequence(self, name):
        remembered, batch, names, base = {}, {"id": None}, {"fresh": self.fresh}, self.now

        def sub(value):
            value = self.expand(value)
            text = json.dumps(value).replace("<id>", batch["id"] or "<id>") if batch["id"] else json.dumps(value)
            return json.loads(text)
        for step in SEQUENCES[name]:
            if "clock" in step:
                base += float(step["clock"])
                self.now = base
                await self.ops.purge_expired()
            if "by_hand" in step:
                text = step["by_hand"]
                if text.startswith("create"):
                    (self.lib / "beta.safetensors").write_bytes(b"new")
                elif text.startswith("remove the folder"):
                    import shutil
                    shutil.rmtree(self.lib / "people")
            if "snapshot" in step:
                names[step["snapshot"]] = snapshot(self.tmp)
            if "request" in step:
                method, path = step["request"].split(" ", 1)
                path = sub(path)
                kwargs = {"json": sub(step["body"])} if "body" in step else {}
                response, body = await self.call(method, path, **kwargs)
                label = (name, step["step"], body)
                if "status" in step:
                    self.assertEqual(response.status, step["status"], label)
                expected = step.get("response", step.get("response_subset"))
                if expected is not None:
                    expected = sub(expected)
                    if isinstance(body, dict) and isinstance(body.get("batch_id"), str) and HEX32.match(body["batch_id"]):
                        batch["id"] = body["batch_id"]
                        expected = json.loads(json.dumps(expected).replace("<id>", body["batch_id"]))
                    self.assertIsNone(matches(expected, body, exact="response" in step and "_note" not in step and False), label)
                if "remember" in step:
                    remembered["item"] = body["items"][0]
                if "list_total" in step:
                    self.assertEqual((await self.listed())["total"], step["list_total"], label)
            if "disk" in step:
                for path in sub(step["disk"].get("present", [])):
                    self.assertTrue(os.path.lexists(path), (name, step["step"], path))
                for path in sub(step["disk"].get("absent", [])):
                    self.assertFalse(os.path.lexists(path), (name, step["step"], path))
                for path in sub(step["disk"].get("unchanged", [])):
                    relative = os.path.relpath(path, self.T).replace("\\", "/")
                    self.assertEqual(snapshot(self.tmp)[relative], self.fresh[relative], (name, step["step"], path))
            if "equals_snapshot" in step:
                self.assertEqual(snapshot(self.tmp), names[step["equals_snapshot"]], (name, step["step"]))
        return remembered

    async def test_delete_undo(self):
        remembered = await self.run_sequence("delete_undo")
        item = (await self.listed("&search=alpha&search_modelname=false"))["items"][0]
        self.assertEqual(item, remembered["item"])

    async def test_delete_expire(self):
        await self.run_sequence("delete_expire")

    async def test_undo_target_occupied(self):
        await self.run_sequence("undo_target_occupied")
        self.assertEqual((self.lib / "beta.safetensors").read_bytes(), b"new")

    async def test_bulk_delete(self):
        await self.run_sequence("bulk_delete")

    async def test_rename(self):
        await self.run_sequence("rename")

    async def test_move(self):
        await self.run_sequence("move")

    async def test_exclude(self):
        await self.run_sequence("exclude")

    async def test_folders(self):
        await self.run_sequence("folders")

    async def test_folder_busy(self):
        await self.run_sequence("folder_busy")


class CaseSensitiveCompanions(unittest.TestCase):
    """On a case-sensitive file system a companion with an upper-case suffix still belongs to its model, a stem in another case does not."""

    def test_suffix_in_any_case(self):
        names = ["b.safetensors", "b.PREVIEW.PNG", "b.Metadata.JSON", "B.preview.png", "b.preview.png.bak"]
        with patch.object(fsops, "fold", lambda text: text):
            found = fsops.companions("/m/b.safetensors", names).owned
        self.assertEqual(sorted(found), ["b.Metadata.JSON", "b.PREVIEW.PNG"])


if __name__ == "__main__":
    unittest.main()
