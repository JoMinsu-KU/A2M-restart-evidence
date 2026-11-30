"""Fast checks for rejecting expired selections and launching a separate Python runtime."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.operator_panel import Console, reviewer_command


class OperatorTests(unittest.TestCase):
    def test_new_selection_invalidates_prior_authorization_before_the_next_tick(self):
        console = object.__new__(Console)
        console.session = SimpleNamespace(case="normal", proc=None, status="",
                                          result={"decision": {"action": "RECOMMEND_RESTART"}})
        console.launch = console.pending = None
        console.select("missing")
        console.confirm()
        self.assertEqual(console.pending, "missing")
        self.assertIsNone(console.session.result)
        self.assertIsNone(console.launch)
        self.assertIn("inhibited", console.session.status)

    def test_external_reviewer_does_not_inherit_kit_dll_or_python_search_paths(self):
        root = Path.cwd()
        kit, external = root / "kit", root / "external"
        incoming = {"ISAAC_PATH": str(kit), "PYTHONPATH": str(kit / "site"),
                    "PYTHONHOME": str(kit), "PYTHONEXE": str(kit / "kit.exe"),
                    "A2M_PYTHON": str(external / "python.exe"), "A2M_CHECKOUT": str(root / "A2M"),
                    "PATH": os.pathsep.join([str(kit), str(kit / "bin"), str(root / "system")])}
        with patch.dict(os.environ, incoming, clear=True):
            cmd, env = reviewer_command(root / "evidence")
        self.assertEqual(cmd[:4], [str(external / "python.exe"), "-E", "-m", "control.evaluate"])
        self.assertIn("--upstream", cmd)
        self.assertEqual(set(incoming) - set(env), {"ISAAC_PATH", "PYTHONPATH", "PYTHONHOME", "PYTHONEXE"})
        self.assertEqual(env["PATH"].split(os.pathsep),
                         [str(external), str(external / "Library/bin"), str(external / "Scripts"), str(root / "system")])


if __name__ == "__main__":
    unittest.main()
