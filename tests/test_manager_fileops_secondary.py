"""Secondary: duplicates, verify, filename conflicts, auto-organize, filename template, templates and the operation log."""
import asyncio
import hashlib
import json
import os
import re
import sys
import threading
import unittest
from pathlib import Path

from fileops_support import FileopsCase, fileops, matches, snapshot
from wait_support import until

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import templates

SECONDARY = fileops("secondary.json")
LOG = fileops("trash_oplog.json")
Z1000 = hashlib.sha256(bytes(1000)).hexdigest()


def drop_messages(value):
    if isinstance(value, list):
        return [drop_messages(item) for item in value]
    if isinstance(value, dict):
        return {key: drop_messages(item) for key, item in value.items() if not (key == "message" and "status" in value)}
    return value


class StepCase(FileopsCase):
    def sub(self, value):
        text = json.dumps(value)
        for key, replacement in {"{T}": self.T, "{L}": self.L, "{S}": self.T + "/loras2", "{O}": self.T + "/outside", "{A64}": "a" * 64, "{C64}": "c" * 64, "{Z1000}": Z1000}.items():
            text = text.replace(key, replacement)
        for name, number in (("<A>", 0), ("<B>", 1)):
            text = text.replace(name, self.ids[number] if len(self.ids) > number else "<text>")
        text = text.replace("<id>", "<text>")
        return json.loads(text)

    ids: list = []

    async def run_steps(self, steps, snapshots=None):
        snapshots = snapshots if snapshots is not None else {"fresh": self.fresh}
        for step in steps:
            label = (step["step"], step.get("request"))
            if "settings" in step:
                await self.settings(**self.sub(step["settings"]))
            if "by_hand" in step:
                found = re.match(r"create (\S+) with the (\d+) bytes `(.*)`", step["by_hand"])
                if found:
                    Path(self.sub(found.group(1))).write_bytes(found.group(3).encode())
                removal = re.match(r"remove (\S+) \(the 3-byte file\) and (\S+)", step["by_hand"])
                if removal:
                    for text in removal.groups():
                        Path(self.sub(text)).unlink()
            if "snapshot" in step:
                snapshots[step["snapshot"]] = snapshot(self.tmp)
            if "clock" in step:
                self.now += float(step["clock"])
                await self.ops.purge_expired()
            if "request" in step and "then" not in step["request"]:
                method, path = step["request"].split(" ", 1)
                kwargs = {"json": self.sub(step["body"])} if "body" in step else {}
                response, body = await self.call(method, path, headers=step.get("headers", {}), **kwargs)
                wanted = json.dumps(step)
                if isinstance(body, dict) and isinstance(body.get("batch_id"), str) and body["batch_id"] not in self.ids:
                    if (len(self.ids) == 0 and "<A>" in wanted) or (len(self.ids) == 1 and "<B>" in wanted):
                        self.ids.append(body["batch_id"])
                if "status" in step:
                    self.assertEqual(response.status, step["status"], (label, body))
                if "status_in" in step:
                    self.assertIn(response.status, step["status_in"], label)
                for key in ("response", "response_subset"):
                    if key in step:
                        self.assertIsNone(matches(self.sub(step[key]), drop_messages(body), exact=False), (label, body))
                if "groups" in step:
                    groups = body.get("duplicates") or body.get("conflicts")
                    key = "hash" if "duplicates" in body else "filename"
                    got = [(group[key], [model["file_path"] for model in group["models"]]) for group in groups]
                    self.assertEqual(got, [(group.get(key), group["file_paths"]) for group in self.sub(step["groups"])], label)
            if "sidecar" in step:
                data = json.loads(Path(self.sub(step["sidecar"]["path"])).read_text(encoding="utf-8"))
                for key, value in self.sub(step["sidecar"]["subset"]).items():
                    self.assertEqual(data[key], value, (label, key))
            if "disk" in step:
                disk = self.sub(step["disk"])
                for path in disk.get("present", []):
                    self.assertTrue(os.path.lexists(path), (label, path))
                for path in disk.get("absent", []):
                    self.assertFalse(os.path.lexists(path), (label, path))
                for path in disk.get("unchanged", []):
                    relative = os.path.relpath(path, self.T).replace("\\", "/")
                    self.assertEqual(snapshot(self.tmp)[relative], self.fresh[relative], (label, path))
            if "equals_snapshot" in step:
                self.assertEqual(snapshot(self.tmp), snapshots[step["equals_snapshot"]], label)


class TrashFixtureTests(StepCase):
    async def test_trash_sequences(self):
        for name in ("trash", "purge", "purge_all_spares_undo_batches", "retention_expiry"):
            with self.subTest(name):
                await self.reset()
                self.ids = []
                await self.settings(trash_retention_days=0)
                block = LOG[name]
                steps = block["steps"] if isinstance(block, dict) else block
                if isinstance(block, dict) and "settings" in block:
                    await self.settings(**block["settings"])
                await self.run_steps(steps)


class DuplicateTests(StepCase):
    async def test_duplicates_and_verify(self):
        await self.run_steps(SECONDARY["duplicates"])

    async def test_filename_conflicts(self):
        await self.run_steps(SECONDARY["filename_conflicts"])


class OrganizeTests(StepCase):
    async def test_auto_organize_sequence(self):
        block = SECONDARY["auto_organize"]
        await self.settings(**self.sub(block["settings"]))
        steps = block["steps"]
        for step in steps[:9]:
            await self.run_steps([step])
            if step["step"] == 8:
                self.now += 61
                self.assertEqual((await self.call("GET", "/api/lm/loras/auto-organize-progress"))[0].status, 404)
        await self.run_steps(steps[8:])

    async def test_flat_and_exclusions(self):
        for name in ("flat", "exclusions"):
            await self.reset()
            block = SECONDARY["auto_organize"][name]
            await self.settings(**self.sub(block["settings"]))
            await self.run_steps([{"step": 1, "request": block["request"], "status": block["status"], "response_subset": block["response_subset"]}])

    async def test_a_second_run_while_one_is_active_is_busy(self):
        await self.settings(**self.sub(SECONDARY["auto_organize"]["settings"]))
        gate, entered = threading.Event(), threading.Event()
        self.ops.organize_hook = lambda: (entered.set(), gate.wait(10))
        run = asyncio.create_task(self.call("POST", "/api/lm/loras/auto-organize", json={}))
        await until(entered.is_set)
        try:
            for check in SECONDARY["auto_organize"]["while_running"]["checks"]:
                method, path = check["request"].split(" ", 1)
                response, body = await self.call(method, path, **({"json": self.sub(check["body"])} if "body" in check else {}))
                self.assertEqual(response.status, check["status"], (check["request"], body))
                if "response_subset" in check:
                    self.assertIsNone(matches(check["response_subset"], body), (check["request"], body))
        finally:
            gate.set()
        response, _ = await run
        self.assertEqual(response.status, 200)

    async def test_filename_template_sequence(self):
        block = SECONDARY["filename_template"]
        await self.settings(**self.sub(block["settings"]))
        await self.run_steps(block["steps"])

    async def test_other_libraries_have_no_templates(self):
        response, body = await self.call("GET", "/api/lm/other/auto-organize?dry_run=true")
        self.assertEqual((response.status, body["code"]), (400, "unsupported"))


class TemplateValueTests(FileopsCase):
    async def test_template_values(self):
        for case in SECONDARY["template_values"]["cases"]:
            if case["model"].startswith("a model whose"):
                continue
            with self.subTest(case["template"], model=case["model"]):
                await self.settings(unsorted_fallback_enabled=False, unsorted_fallback_folder="unsorted", priority_tags={"lora": "", "checkpoint": "", "embedding": ""}, base_model_path_mappings={})
                settings = {"download_path_templates": {"lora": case["template"], "checkpoint": "", "embedding": "", "workflow": ""}}
                settings.update(case["settings"])
                await self.settings(**settings)
                full = await self.ops.settings()
                path = self.expand(case["model"])
                row = self.ops.find_sync("loras", path, self.ops.roots_of(full, "loras"), self.ops.library.layout(full))
                data = json.loads((self.lib / (os.path.relpath(path, self.L).replace("\\", "/").rsplit(".", 1)[0] + ".metadata.json")).read_text(encoding="utf-8"))
                self.assertEqual(templates.folder_for(row, data, full, "loras"), case["folder"])

    def test_values_are_made_safe(self):
        self.assertEqual(templates.clean("A/B: C?"), "A_B_ C_")


class TemplatePreviewTests(FileopsCase):
    async def preview(self, body, library="loras"):
        return await self.call("POST", f"/api/lm/{library}/template-preview", json=self.expand(body))

    async def test_a_draft_template_previews_without_saving_or_touching_files(self):
        await self.settings(download_path_templates={"lora": "{base_model}/{first_tag}", "checkpoint": "", "embedding": "", "workflow": ""})
        response, body = await self.preview({"path_template": "{base_model}/{author}", "filename_template": "{model_name}-{version_name}",
                                             "file_paths": ["{L}/alpha.safetensors", "{L}/chars/gamma.safetensors"]})
        self.assertEqual(response.status, 200)
        alpha, gamma = body["models"]
        self.assertEqual((alpha["folder"], alpha["folder_unfilled"], alpha["filename"], alpha["filename_unfilled"]), (None, ["author"], None, ["version_name"]))
        self.assertEqual((gamma["folder"], gamma["filename"], gamma["extension"], gamma["values"]["author"]), ("Pony/maker_two", "Gamma-v2", ".safetensors", "maker_two"))
        saved = (await self.call("GET", "/api/lm/settings"))[1]["settings"]["download_path_templates"]["lora"]
        self.assertEqual(saved, "{base_model}/{first_tag}")
        self.assertEqual(snapshot(self.tmp), self.fresh)

    async def test_draft_naming_rules_unknown_placeholders_and_cleaned_values(self):
        response, body = await self.preview({"path_template": "{base_model}/{first_tag}/{nope}", "priority_tags": "people(character)", "base_model_path_mappings": {"Pony": "Po:ny"},
                                             "file_paths": ["{L}/chars/gamma.safetensors"]})
        entry = body["models"][0]
        self.assertEqual((entry["values"]["first_tag"], entry["values"]["base_model"], entry["folder"], entry["folder_unfilled"]), ("people", "Po_ny", None, ["nope"]))
        self.assertEqual(entry["cleaned"], [{"placeholder": "base_model", "from": "Po:ny", "to": "Po_ny"}])
        _, body = await self.preview({"path_template": "", "file_paths": ["{L}/chars/gamma.safetensors"]})
        self.assertEqual((body["models"][0]["folder"], body["models"][0]["filename"]), ("", None))

    async def test_without_file_paths_the_last_place_goes_to_a_model_the_template_cannot_fill(self):
        _, body = await self.preview({"path_template": "{author}", "limit": 2})
        self.assertEqual(len(body["models"]), 2)
        self.assertIsNone(body["models"][1]["folder"])
        _, body = await self.preview({"path_template": "", "limit": 1})
        self.assertEqual(len(body["models"]), 1)

    async def test_bad_requests(self):
        for library, payload, code in [("other", {}, "unsupported"), ("loras", {"limit": 0}, "invalid_parameter"), ("loras", {"limit": True}, "invalid_parameter"),
                                       ("loras", {"path_template": 3}, "invalid_parameter"), ("loras", {"base_model_path_mappings": ["x"]}, "invalid_parameter"),
                                       ("loras", {"file_paths": "x"}, "invalid_parameter"), ("loras", {"unsorted_fallback_enabled": "yes"}, "invalid_parameter")]:
            with self.subTest(library=library, payload=payload):
                response, body = await self.preview(payload, library)
                self.assertEqual((response.status, body["code"]), (400, code))


class OperationLogTests(StepCase):
    async def test_log_sequence(self):
        steps = LOG["operation_log"]
        first = [step for step in steps if step["step"] <= 10 and "request" in step]
        await self.run_steps([s for s in steps if s["step"] <= 10])
        _, body = await self.call("GET", "/api/lm/operations")
        entries = body["entries"]
        self.assertEqual([(e["op"], e["summary"]) for e in entries],
                         [("delete_folder", {"total": 1, "ok": 1, "failed": 0, "skipped": 0}), ("rename_folder", {"total": 1, "ok": 1, "failed": 0, "skipped": 0}),
                          ("delete", {"total": 1, "ok": 1, "failed": 0, "skipped": 0}), ("rename", {"total": 1, "ok": 1, "failed": 0, "skipped": 0}), ("move", {"total": 2, "ok": 1, "failed": 1, "skipped": 0})][:len(entries)])
        self.assertEqual(len(entries), 5)
        self.assertEqual(entries[2]["undo"], {"batch_id": entries[2]["undo"]["batch_id"]})
        self.assertEqual(entries[4]["items"][1]["status"], "failed")
        two = (await self.call("GET", "/api/lm/operations?limit=2"))[1]
        self.assertEqual(([e["op"] for e in two["entries"]], two["has_more"]), (["delete_folder", "rename_folder"], True))
        older = (await self.call("GET", f"/api/lm/operations?limit=2&before={two['entries'][1]['id']}"))[1]
        self.assertEqual(([e["op"] for e in older["entries"]], older["has_more"]), (["delete", "rename"], True))
        only = (await self.call("GET", "/api/lm/operations?op=delete"))[1]
        self.assertEqual(([e["op"] for e in only["entries"]], only["has_more"]), (["delete"], False))
        self.assertEqual((await self.call("GET", "/api/lm/operations?before=unknown-id"))[1]["entries"], [])
        for query in ("op=nonsense", "limit=x"):
            self.assertEqual((await self.call("GET", f"/api/lm/operations?{query}"))[0].status, 400)
        self.assertEqual((await self.call("POST", "/api/lm/operations/clear", json={}))[1]["removed"], 5)
        await self.settings(operation_log_max_entries=2)
        for number in (1, 2, 3):
            await self.post("loras/create-folder", {"folder_path": "{L}/tmp%d" % number})
            await self.post("loras/delete-folder", {"folder_path": "{L}/tmp%d" % number})
        names = [e["items"][0]["source"].rsplit("/", 1)[-1] for e in (await self.call("GET", "/api/lm/operations"))[1]["entries"]]
        self.assertEqual(names, ["tmp3", "tmp2"])
        await self.settings(operation_log_max_entries=0)
        await self.post("loras/delete-folder", {"folder_path": "{L}/leftovers"})
        self.assertEqual((await self.call("GET", "/api/lm/operations"))[1], {"success": True, "enabled": False, "entries": [], "has_more": False})

    async def test_a_dry_run_and_exclude_are_not_logged_and_items_are_capped(self):
        await self.post("loras/bulk-delete", {"file_paths": ["{L}/beta.safetensors"], "dry_run": True})
        await self.post("loras/exclude", {"file_path": "{L}/beta.safetensors"})
        self.assertEqual((await self.call("GET", "/api/lm/operations"))[1]["entries"], [])
        (self.lib / "many").mkdir()
        for number in range(1, 502):
            (self.lib / "many" / f"m{number:03d}.safetensors").write_bytes(b"1")
        await self.call("GET", "/api/lm/loras/scan")
        paths = [f"{{L}}/many/m{number:03d}.safetensors" for number in range(1, 502)]
        await self.post("loras/move_models_bulk", {"file_paths": paths, "target_path": "{L}/moved"})
        entry = (await self.call("GET", "/api/lm/operations"))[1]["entries"][0]
        self.assertEqual((entry["summary"]["total"], len(entry["items"]), entry["items_truncated"]), (501, 500, True))


if __name__ == "__main__":
    unittest.main()
