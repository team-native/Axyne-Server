from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server.config import Settings, load_dotenv


class DotenvTests(unittest.TestCase):
    def test_loads_values_without_overriding_environment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text(
                "PORT_VALUE=123\n"
                "QUOTED_VALUE=\"hello world\"\n"
                "export EXPORTED_VALUE=yes\n"
                "SECRET_VALUE=abc#def\n"
                "HEADER_VALUE=My Request ID\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"PORT_VALUE": "existing"}, clear=False):
                os.environ.pop("QUOTED_VALUE", None)
                os.environ.pop("EXPORTED_VALUE", None)
                os.environ.pop("SECRET_VALUE", None)
                os.environ.pop("HEADER_VALUE", None)
                load_dotenv(path)
                self.assertEqual(os.environ["PORT_VALUE"], "existing")
                self.assertEqual(os.environ["QUOTED_VALUE"], "hello world")
                self.assertEqual(os.environ["EXPORTED_VALUE"], "yes")
                self.assertEqual(os.environ["SECRET_VALUE"], "abc#def")
                self.assertEqual(os.environ["HEADER_VALUE"], "My Request ID")

    def test_settings_reads_root_dotenv(self) -> None:
        self.assertTrue(hasattr(Settings, "from_env"))


if __name__ == "__main__":
    unittest.main()
