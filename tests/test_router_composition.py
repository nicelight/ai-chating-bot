import ast
import unittest
from pathlib import Path

from src.handlers import common, conversation
from src.infrastructure.telegram.routes import build_application_router


class RouterCompositionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = build_application_router()

    def test_application_router_includes_public_feature_routers(self):
        self.assertIn(common.router, self.router.sub_routers)
        self.assertIn(conversation.router, self.router.sub_routers)

    def test_start_route_is_available_from_application_router(self):
        callbacks = [
            handler.callback
            for sub_router in self.router.sub_routers
            for handler in sub_router.message.handlers
        ]

        self.assertIn(common.cmd_start, callbacks)

    def test_main_uses_central_router_composition(self):
        main_path = Path(__file__).resolve().parents[1] / "src" / "main.py"
        imports = [
            node
            for node in ast.walk(ast.parse(main_path.read_text(encoding="utf-8")))
            if isinstance(node, ast.ImportFrom)
        ]

        self.assertFalse(
            any(
                node.module
                and (
                    node.module == "src.handlers"
                    or node.module.startswith("src.handlers.")
                )
                for node in imports
            ),
            "main.py should use infrastructure.telegram facades instead of importing handler packages",
        )


if __name__ == "__main__":
    unittest.main()
