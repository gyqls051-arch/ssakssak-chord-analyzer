"""최근 분석 비우기는 먼저 물어보고, 그대로 두기가 기본인지 확인한다. 창은 띄우지 않는다."""
import pathlib
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_persistence_and_updates import gui  # noqa: E402


class ClearRecentConfirmTest(unittest.TestCase):
    def ask(self, **state):
        app = types.SimpleNamespace(**{"busy": False, "_recent": [{}, {}], "dialog": mock.Mock(),
                                       "clear_recent_analyses": mock.Mock(), **state})
        gui.App.confirm_clear_recent(app)
        return app

    def test_button_asks_before_clearing(self):
        app = self.ask()
        app.clear_recent_analyses.assert_not_called()
        buttons = app.dialog.call_args.args[3]
        self.assertEqual(buttons, [("그대로 두기", None), ("비우기", app.clear_recent_analyses)])
        self.assertIn("2개", app.dialog.call_args.args[1])

    def test_nothing_to_ask_when_busy_or_empty(self):
        for state in ({"busy": True}, {"_recent": []}):
            self.ask(**state).dialog.assert_not_called()


if __name__ == "__main__":
    unittest.main()
