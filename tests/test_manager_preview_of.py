"""`manager.preview_of` and `manager.sidecar_of`: the preview a node thumbnail shows and the sidecar the trigger words come from, found where the manager keeps them."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manager  # noqa: E402
from manager.core.sidecar import Layout  # noqa: E402


def installed(layout: Layout):
    library = SimpleNamespace(layout=lambda settings: layout, settings=SimpleNamespace(current=lambda: {}))
    return mock.patch.object(manager, "_installed", SimpleNamespace(library=library))


class PreviewOfTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name, "models", "checkpoints")
        self.central = Path(folder.name, "sidecars")
        self.mirror = self.central / "checkpoints" / manager.core.sidecar.root_key(self.root.as_posix(), False)
        self.root.mkdir(parents=True)
        self.mirror.mkdir(parents=True)
        self.model = (self.root / "a.safetensors").as_posix()
        self.layout = Layout("centralized", self.central.as_posix(), (("checkpoints", self.root.as_posix()),), False)

    def test_centralized_preview_in_the_mirror(self):
        (self.mirror / "a.preview.png").write_bytes(b"x")
        with installed(self.layout):
            self.assertEqual(Path(manager.preview_of(self.model)), self.mirror / "a.preview.png")

    def test_centralized_preview_still_next_to_the_model(self):
        (self.root / "a.jpg").write_bytes(b"x")
        with installed(self.layout):
            self.assertEqual(Path(manager.preview_of(self.model)), self.root / "a.jpg")

    def test_mirror_wins_over_next_to_the_model(self):
        (self.root / "a.preview.png").write_bytes(b"x")
        (self.mirror / "a.preview.webp").write_bytes(b"x")
        with installed(self.layout):
            self.assertEqual(Path(manager.preview_of(self.model)), self.mirror / "a.preview.webp")

    def test_video_previews_are_skipped_for_the_img_of_a_node(self):
        (self.mirror / "a.preview.mp4").write_bytes(b"x")
        (self.root / "a.webm").write_bytes(b"x")
        with installed(self.layout):
            self.assertIsNone(manager.preview_of(self.model))
            (self.root / "a.jpg").write_bytes(b"x")
            self.assertEqual(Path(manager.preview_of(self.model)), self.root / "a.jpg")

    def test_the_poster_of_a_video_preview(self):
        (self.mirror / "a.preview.mp4").write_bytes(b"x")
        (self.mirror / "a.poster.jpeg").write_bytes(b"x")
        with installed(self.layout):
            self.assertEqual(Path(manager.preview_of(self.model)), self.mirror / "a.poster.jpeg")

    def test_none_without_a_preview(self):
        with installed(self.layout):
            self.assertIsNone(manager.preview_of(self.model))

    def test_none_without_the_manager(self):
        with mock.patch.object(manager, "_installed", None):
            self.assertIsNone(manager.preview_of(self.model))
            self.assertIsNone(manager.sidecar_of(self.model))

    def test_centralized_sidecar_in_the_mirror_else_next_to_the_model(self):
        with installed(self.layout):
            self.assertEqual(Path(manager.sidecar_of(self.model)), self.mirror / "a.metadata.json")
            (self.root / "a.metadata.json").write_text("{}")
            self.assertEqual(Path(manager.sidecar_of(self.model)), self.root / "a.metadata.json")
            (self.mirror / "a.metadata.json").write_text("{}")
            self.assertEqual(Path(manager.sidecar_of(self.model)), self.mirror / "a.metadata.json")


if __name__ == "__main__":
    unittest.main()
