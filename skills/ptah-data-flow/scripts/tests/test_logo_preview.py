"""Offline viewer audit cases using synthetic response bytes."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from preview_served_logo import inspect_served_logo

FIXTURES = Path(__file__).parent / "fixtures" / "logos"


@unittest.skipUnless(shutil.which("magick"), "ImageMagick is required for preview integration tests")
class ServedLogoTests(unittest.TestCase):
    def test_artwork_on_both_thumbnail_surfaces(self):
        for name, white_panel_has_ink, black_panel_has_ink in (
            ("white-mark", False, True),
            ("dark-mark", True, False),
            ("opaque-card", True, True),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                preview = Path(tmp) / "preview.png"
                report = inspect_served_logo(FIXTURES / f"{name}.png", preview, 36)
                self.assertEqual(report["status"], "visual-review")
                self.assertEqual((report["width"], report["height"]), (72, 72))
                self.assertTrue(report["hasVisiblePixels"])
                # At thumbnail height, count distinct colors in each panel. A mark
                # with zero contrast leaves a uniform panel of the background color.
                for x, expected in ((0, white_panel_has_ink), (200, black_panel_has_ink)):
                    colors = subprocess.check_output(
                        ["magick", str(preview), "-crop", f"200x36+{x}+184", "+repage",
                         "-format", "%k", "info:"], text=True,
                    )
                    self.assertEqual(int(colors) > 1, expected)

    def test_no_artwork_and_unavailable_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            empty, invalid = directory / "empty", directory / "bad"
            empty.write_bytes(b"")
            invalid.write_bytes(b"invalid image bytes")
            for source, status in (
                (FIXTURES / "transparent.png", "fully-transparent"),
                (FIXTURES / "one-pixel.png", "one-pixel-placeholder"),
                (empty, "empty-response"), (invalid, "decode-failure"),
                (directory / "missing", "unverified"),
            ):
                with self.subTest(status=status):
                    report = inspect_served_logo(source, directory / "preview.png", 36)
                    self.assertEqual(report["status"], status)
                    self.assertIsNone(report["qaOutput"])
