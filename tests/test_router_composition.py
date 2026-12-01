import unittest

from src.handlers import common, conversation, debate
from src.infrastructure.telegram.routes import build_application_router


class RouterCompositionTests(unittest.TestCase):
    def test_commands_are_registered_before_the_group_message_handler(self):
        routers = build_application_router().sub_routers
        for handler, router in (
            (common.cmd_start, common.router),
            (debate.cmd_debate_summary, debate.router),
        ):
            with self.subTest(command=handler.__name__):
                self.assertLess(routers.index(router), routers.index(conversation.router))
                self.assertIn(handler, [entry.callback for entry in router.message.handlers])
