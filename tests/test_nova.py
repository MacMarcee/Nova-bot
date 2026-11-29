import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import CLAIM, Agent  # noqa: E402
from tools import Memory, Tools, best_app, calculate, subnet  # noqa: E402
from voice import SentenceSplitter, clean_for_speech  # noqa: E402

CFG = {"name": "Nova", "history_messages": 20}


class FakeLLM:
    """Replays scripted (text, tool_calls) replies."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def chat(self, messages, tools=None, on_token=None, cancel=None, think=False):
        self.seen.append([dict(m) for m in messages])
        self.tool_names = [t["function"]["name"] for t in tools or []]
        self.think = think
        text, calls = self.replies.pop(0)
        if on_token and text:
            on_token(text)
        return text, calls


def run(agent, text, allow=False):
    events = []
    out = agent.run(text, events.append, lambda n, a: allow, threading.Event())
    return out, events


class ToolTests(unittest.TestCase):
    def test_calculate(self):
        self.assertEqual(calculate("2^10 + 3*4"), "2^10 + 3*4 = 1036")
        self.assertIn("= 1.5", calculate("3/2"))
        self.assertTrue(calculate("__import__('os')").startswith("ERROR"))
        self.assertTrue(calculate("9**99999").startswith("ERROR"))

    def test_subnet(self):
        r = subnet("192.168.10.77/26")
        self.assertIn("Network: 192.168.10.64/26", r)
        self.assertIn("Broadcast: 192.168.10.127", r)
        self.assertIn("62 hosts", r)
        self.assertIn("255.255.255.192", subnet("10.0.0.5 255.255.255.192"))
        split = subnet("192.168.1.0/24", 26)
        self.assertIn("4 subnets", split)
        self.assertIn("192.168.1.192/26", split)
        self.assertTrue(subnet("999.1.1.1/24").startswith("ERROR"))

    def test_best_app(self):
        apps = [("Spotify", "s"), ("Google Chrome", "c"), ("Discord", "d"), ("Spotify Helper", "h")]
        self.assertEqual(best_app("spotify", apps)[1], "s")
        self.assertEqual(best_app("chrome", apps)[1], "c")
        self.assertIsNone(best_app("photoshop", apps))

    def test_allow_required(self):
        t = Tools(None, Memory(os.path.join(tempfile.mkdtemp(), "m.json")))
        self.assertIn("did NOT allow", t.call("run_powershell", {"command": "echo hi"}, lambda n, a: False))
        self.assertIn("hi", t.call("run_powershell", {"command": "echo hi"}, lambda n, a: True))
        self.assertTrue(t.call("nope", {}).startswith("ERROR"))
        self.assertTrue(t.call("calculate", {}).startswith("ERROR: missing"))

    def test_memory(self):
        m = Memory(os.path.join(tempfile.mkdtemp(), "sub", "m.json"))
        m.add("likes Roblox")
        m.add("likes Roblox")
        self.assertEqual(m.facts(), ["likes Roblox"])
        self.assertEqual(m.remove("roblox"), 1)
        self.assertEqual(m.facts(), [])

    def test_schemas_valid(self):
        t = Tools(None, Memory(os.path.join(tempfile.mkdtemp(), "m.json")))
        for s in t.schemas():
            fn = s["function"]
            for r in fn["parameters"]["required"]:
                self.assertIn(r, fn["parameters"]["properties"])


class AgentTests(unittest.TestCase):
    def make(self, replies):
        mem = Memory(os.path.join(tempfile.mkdtemp(), "m.json"))
        llm = FakeLLM(replies)
        return Agent(CFG, llm, Tools(llm, mem), mem), llm

    def test_plain_answer(self):
        a, _ = self.make([("Hello!", [])])
        out, ev = run(a, "hi")
        self.assertEqual(out, "Hello!")
        self.assertEqual(ev[-1]["type"], "done")

    def test_tool_round(self):
        call = [{"function": {"name": "calculate", "arguments": {"expression": "6*7"}}}]
        a, llm = self.make([("", call), ("It is 42.", [])])
        out, ev = run(a, "6*7?")
        self.assertEqual(out, "It is 42.")
        tool_msg = llm.seen[1][-1]
        self.assertEqual(tool_msg["role"], "tool")
        self.assertIn("= 42", tool_msg["content"])
        self.assertTrue(any(e["type"] == "tool_result" and e["ok"] for e in ev))

    def test_string_arguments(self):
        call = [{"function": {"name": "calculate", "arguments": '{"expression": "1+1"}'}}]
        a, llm = self.make([("", call), ("2", [])])
        run(a, "1+1")
        self.assertIn("= 2", llm.seen[1][-1]["content"])

    def test_fake_claim_gets_nudged(self):
        call = [{"function": {"name": "remember", "arguments": {"fact": "birthday is May 3"}}}]
        a, llm = self.make([("I've saved that for you.", []), ("", call), ("Saved!", [])])
        out, ev = run(a, "remember my birthday is May 3")
        self.assertEqual(out, "Saved!")
        self.assertIn("automatic check", llm.seen[1][-1]["content"])
        self.assertEqual(a.memory.facts(), ["birthday is May 3"])
        self.assertTrue(any(e["type"] == "reset" for e in ev))
        # the nudge is not kept in the long-term history
        self.assertEqual([m["role"] for m in a.history], ["user", "assistant"])

    def test_denied_tool_reported(self):
        call = [{"function": {"name": "run_powershell", "arguments": {"command": "dir"}}}]
        a, llm = self.make([("", call), ("You denied it.", [])])
        run(a, "list files", allow=False)
        self.assertIn("did NOT allow", llm.seen[1][-1]["content"])

    def test_empty_reply_is_retried(self):
        call = [{"function": {"name": "calculate", "arguments": {"expression": "2+2"}}}]
        a, llm = self.make([("", []), ("", call), ("4", [])])
        out, _ = run(a, "2+2")
        self.assertEqual(out, "4")
        self.assertIn("could not be read", llm.seen[1][-1]["content"])

    def test_no_false_success_after_failed_tool(self):
        bad = [{"function": {"name": "subnet", "arguments": {"address": "nope"}}}]
        a, llm = self.make([("", bad), ("I've fixed it, all done!", []), ("Sorry, it failed.", [])])
        out, _ = run(a, "subnet nope")
        self.assertEqual(out, "Sorry, it failed.")
        self.assertIn("returned ERROR", llm.seen[2][-1]["content"])

    def test_no_now_active_after_denied_change(self):
        bad = [{"function": {"name": "run_powershell", "arguments": {"command": "dir"}}}]
        a, llm = self.make([("", bad), ("Nothing was created, but this behaviour is now active.", []),
                            ("You said no, so nothing changed.", [])])
        out, _ = run(a, "do it", allow=False)
        self.assertEqual(out, "You said no, so nothing changed.")

    def test_repeated_failures_stop(self):
        bad = [{"function": {"name": "subnet", "arguments": {"address": "nope"}}}]
        a, llm = self.make([("", bad), ("", bad), ("", bad), ("It keeps failing.", [])])
        run(a, "subnet nope")
        self.assertIn("STOP retrying", llm.seen[3][-1]["content"])

    def test_improve_yourself_must_change_something(self):
        call = [{"function": {"name": "add_rule", "arguments": {"rule": "Explain like I'm 10 first"}}}]
        a, llm = self.make([("I'll adopt simpler explanations from now on.", []), ("", call), ("Added it.", [])])
        added = []
        a.tools.add_tool("add_rule", "x", {"rule": {"type": "string"}}, ["rule"], True,
                         lambda rule: added.append(rule) or "Added rule.", group="self")
        out, _ = run(a, "learn from this and make yourself better", allow=True)
        self.assertIn("only described or promised", llm.seen[1][-1]["content"])
        self.assertEqual(added, ["Explain like I'm 10 first"])
        a2, llm2 = self.make([("Nothing was worth learning: it was just a joke video.", [])])
        a2.tools.add_tool("add_rule", "x", {"rule": {"type": "string"}}, ["rule"], True, lambda rule: "", group="self")
        run(a2, "learn from this and make yourself better")
        self.assertEqual(len(llm2.seen), 1)  # an honest "nothing to learn" is fine

    def test_claim_regex(self):
        for s in ("I've opened Spotify.", "I opened it", "Megnyitottam a Chrome-ot.", "I have saved the file"):
            self.assertTrue(CLAIM.search(s), s)
        for s in ("I can open Spotify for you.", "Should I save it?", "Opening apps is easy"):
            self.assertFalse(CLAIM.search(s), s)


class VoiceTextTests(unittest.TestCase):
    def test_splitter(self):
        sp = SentenceSplitter()
        out = []
        for tok in "A subnet mask splits an address. It has two parts! Ok".split(" "):
            out += sp.feed(tok + " ")
        out += sp.flush()
        self.assertEqual([s.strip() for s in out],
                         ["A subnet mask splits an address.", "It has two parts! Ok"])

    def test_splitter_keeps_code_whole(self):
        sp = SentenceSplitter()
        out = sp.feed("Here is the code:\n```\nprint(1)\nprint(2)\n```\nThat prints two numbers. ")
        self.assertTrue(any("```\nprint(1)\nprint(2)\n```" in s for s in out), out)

    def test_clean(self):
        self.assertEqual(clean_for_speech("**Hi** `x` [doc](http://a)"), "Hi x doc")
        self.assertIn("code shown on screen", clean_for_speech("see ```\ncode\n``` ok"))


if __name__ == "__main__":
    unittest.main()
