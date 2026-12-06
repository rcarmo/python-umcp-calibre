import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "calibre_umcp_plugin"
INSTALLER = ROOT / "plugins" / "install-from-gitea.sh"


class InstallManifestTests(unittest.TestCase):
    def test_no_checkout_installer_fetches_and_packages_every_plugin_module(self):
        source = INSTALLER.read_text(encoding="utf-8")
        modules = {path.name for path in PLUGIN.glob("*.py")}

        fetch = re.search(r"^for file in (.+); do\n  curl -fsSL \\\n    \"\$SOURCE_BASE/plugins/calibre_umcp_plugin/",
                          source, re.MULTILINE)
        self.assertIsNotNone(fetch)
        self.assertEqual(set(fetch.group(1).split()), modules)

        package = re.search(r"for name in \((.*?)\n    \):", source, re.DOTALL)
        self.assertIsNotNone(package)
        packaged = set(re.findall(r"'([^']+)'", package.group(1)))
        self.assertTrue(modules <= packaged)
        self.assertTrue({"umcp.py", "umcp_shared.py",
                         "plugin-import-name-calibre_umcp_plugin.txt"} <= packaged)


if __name__ == "__main__":
    unittest.main()
