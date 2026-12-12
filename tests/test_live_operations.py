# SPDX-License-Identifier: GPL-3.0-or-later
"""Live query regression tests without a running Blender."""
import unittest
from unittest.mock import Mock, patch

from blmcp.tools import live_operations as live


class TestLiveOperations(unittest.TestCase):
    def setUp(self):
        server = Mock()
        server.tool.return_value = lambda fn: setattr(self, fn.__name__, fn)
        live.register(server)
        self.addCleanup(live._HISTORY.clear)

    @patch.object(live, "send_code")
    def test_delta(self, send):
        def snapshot(rows):
            return {"status": "ok", "result": {"scope": ["scene"], "rows": rows}}

        send.side_effect = [snapshot({"A": [1], "B": [2], "C": [3]}),
                            snapshot({"A": [2], "C": [3], "D": [4]})]
        token = self.get_scene_delta()["token"]
        result = self.get_scene_delta(previous=token)
        self.assertEqual(result["changes"], [("A", "changed"), ("B", "removed"), ("D", "added")])
        with self.assertRaises(ValueError):
            self.get_scene_delta(previous="expired")
        self.assertEqual(send.call_count, 2)

    @patch.object(live, "send_code")
    def test_batch(self, send):
        with self.assertRaises(SyntaxError):
            self.execute_blender_batch(["x=1", "x="])
        send.assert_not_called()
        self.execute_blender_batch(["x=1", "result=dict(n=x+1)"])
        send.assert_called_once()
        scope = {}
        exec(send.call_args.args[0], scope)
        self.assertEqual(scope["result"]["outputs"], [{}, {"n": 2}])

    @patch.object(live, "send_code")
    def test_limits(self, send):
        with self.assertRaises(ValueError):
            self.get_scene_brief(limit=101)
        with self.assertRaises(ValueError):
            self.get_scene_delta(offset=-1)
        with self.assertRaises(ValueError):
            self.execute_blender_batch([])
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
