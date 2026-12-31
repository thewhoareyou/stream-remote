import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "agent"))
import common  # noqa: E402


class FakeDriver:
    SYS = "test sys"
    ollama = "http://127.0.0.1:11434"
    model = "fake"

    def __init__(self, key="k1"):
        self.key = key
        self.shots = 0
        self.acts = []
        self.logs = []
        self.progress_lines = []

    def shot(self):
        self.shots += 1
        return f"shot{self.shots}"

    def guard_key(self):
        return self.key

    def context(self, key):
        return ""

    def act(self, act):
        self.acts.append(act.get("action"))
        return act.get("action") in ("click", "key", "type", "scroll",
                                     "navigate")

    def progress(self, line):
        self.progress_lines.append(line)

    def log(self, rec):
        self.logs.append(rec)


def chat_seq(replies):
    it = iter(replies)

    def chat(messages, ollama, model):
        return next(it)
    return chat


class TestVlmLoop(unittest.TestCase):
    def test_done_on_first_action(self):
        d = FakeDriver()
        with patch.object(common, "ollama_chat",
                          chat_seq(['{"action":"done","message":"ok"}'])):
            r, spend = common.vlm_task(d, "g")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["code"], "task_done")
        self.assertIn("elapsed", spend)

    def test_click_then_verify_done(self):
        d = FakeDriver()
        replies = [
            '{"action":"click","x":1,"y":2,"why":"button"}',   # step act
            '{"done":true,"message":"verified"}',             # verify
        ]
        with patch.object(common, "ollama_chat", chat_seq(replies)):
            r, _ = common.vlm_task(d, "g")
        self.assertEqual(r["code"], "task_done")
        self.assertEqual(r["message"], "verified")
        self.assertEqual(d.acts, ["click"])
        # shot #1 for the step + shot #2 for verify
        self.assertEqual(d.shots, 2)

    def test_verify_rejected_continues(self):
        d = FakeDriver()
        replies = [
            '{"action":"click","x":1,"y":2}', '{"done":false}',
            '{"action":"done","message":"finished"}',
        ]
        with patch.object(common, "ollama_chat", chat_seq(replies)):
            r, _ = common.vlm_task(d, "g")
        self.assertEqual(r["status"], "ok")
        # verify shot reused as step-2 frame → still only 2 captures
        self.assertEqual(d.shots, 2)

    def test_stuck_detection(self):
        d = FakeDriver()
        replies = (
            ['{"action":"click","x":1,"y":2}', '{"done":false}'] * 3
        )
        with patch.object(common, "ollama_chat", chat_seq(replies)):
            r, _ = common.vlm_task(d, "g")
        self.assertEqual(r["code"], "stuck")
        self.assertEqual(r["status"], "unknown")

    def test_model_failure_is_honest(self):
        d = FakeDriver()
        with patch.object(common, "ollama_chat",
                          side_effect=RuntimeError("down")):
            r, _ = common.vlm_task(d, "g")
        self.assertEqual(r["code"], "model_failed")

    def test_unknown_action_recorded(self):
        d = FakeDriver()
        replies = [
            '{"action":"teleport","to":"mars"}',
            '{"action":"done","message":"done"}',
        ]
        with patch.object(common, "ollama_chat", chat_seq(replies)):
            r, _ = common.vlm_task(d, "g")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(d.acts, ["teleport"])

    def test_guard_key_change_forces_fresh_shot(self):
        d = FakeDriver(key="u1")
        replies = [
            '{"action":"click","x":1,"y":2}', '{"done":false}',
            '{"action":"done","message":"done"}',
        ]
        # Navigation lands DURING the verify capture: key read before
        # the shot stays 'u1', so the next step sees u2 != u1 and must
        # not reuse the verify frame.
        with patch.object(common, "ollama_chat", chat_seq(replies)):
            orig_shot = d.shot
            calls = [0]
            def shot():
                calls[0] += 1
                s = orig_shot()
                if calls[0] == 2:  # the verify capture
                    d.key = "u2"
                return s
            d.shot = shot
            r, _ = common.vlm_task(d, "g")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(d.shots, 3)  # step + verify + fresh step shot


if __name__ == "__main__":
    unittest.main()
