import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build_pages


class PagesBuildTests(unittest.TestCase):
    def test_build_only_stages_public_assets_under_a_new_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "site"
            with patch.object(build_pages, "download_runtime"):
                build_pages.build(output)
            self.assertEqual(
                {path.name for path in output.iterdir()},
                {".nojekyll", "app.js", "backend.js", "dashboard.py", "index.html",
                 "pyodide", "settings.json", "style.css"},
            )
            self.assertEqual(
                (output / "backend.js").read_bytes(),
                (build_pages.ROOT / "browser_backend.js").read_bytes(),
            )
            with self.assertRaises(FileExistsError):
                build_pages.build(output)
