import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


class LauncherBrowserTests(unittest.TestCase):
    def test_browser_is_suppressed_only_for_background_startup(self):
        source = Path(__file__).resolve().parent.parent / "launcher.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "open_dashboard"
        )
        browser = Mock()
        namespace = {
            "sys": SimpleNamespace(argv=["launcher.py", "--no-browser"]),
            "webbrowser": browser,
            "dashboard_url": lambda: "http://localhost:8000",
        }
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
        namespace["open_dashboard"]()
        browser.open.assert_not_called()
        namespace["sys"].argv = ["launcher.py"]
        namespace["open_dashboard"]()
        browser.open.assert_called_once_with("http://localhost:8000")


if __name__ == "__main__":
    unittest.main()
