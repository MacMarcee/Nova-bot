import os
import shutil
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import CODE_WORK, Agent  # noqa: E402
from codework import Code  # noqa: E402
from tools import Memory, Tools  # noqa: E402
from test_nova import FakeLLM  # noqa: E402

PY = "Here you go:\n```python\n# file: hello.py\nname = input()\nprint(f'Hello {name}!')\n```\nRun it."


class CodeTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.code = Code(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def read(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return f.read()

    def test_save_python_block(self):
        saved = self.code.save_blocks(PY)
        self.assertEqual([s["name"] for s in saved], ["hello.py"])
        self.assertEqual(self.read("hello.py"), "name = input()\nprint(f'Hello {name}!')\n")

    def test_save_other_header_styles(self):
        text = ("```html\n<!-- file: site/index.html -->\n<h1>Hi</h1>\n```\n"
                "```javascript\n// file: site/app.js\nconsole.log(1)\n```\n"
                "```lua\n-- file: Jump.luau\nprint('jump')\n```")
        names = [s["name"] for s in self.code.save_blocks(text)]
        self.assertEqual(names, ["site/index.html", "site/app.js", "Jump.luau"])
        self.assertEqual(self.read("site/index.html"), "<h1>Hi</h1>\n")

    def test_info_string_fallback_and_plain_blocks(self):
        self.assertEqual(self.code.save_blocks("```python calc.py\nprint(2)\n```")[0]["name"], "calc.py")
        self.assertEqual(self.code.save_blocks("```python\nprint('just an example')\n```"), [])

    def test_cannot_escape_folder(self):
        self.assertEqual(self.code.save_blocks("```python\n# file: ../../evil.py\nx=1\n```"), [])
        self.assertTrue(self.code.run_code("../x.py").startswith("ERROR"))

    def test_run_python(self):
        self.code.save_blocks(PY)
        r = self.code.run_code("hello.py", stdin="Marci")
        self.assertIn("Hello Marci!", r)
        self.assertFalse(r.startswith("ERROR"))

    def test_run_reports_errors(self):
        self.code.save_blocks("```python\n# file: bad.py\nprint(1/0)\n```")
        r = self.code.run_code("bad.py")
        self.assertTrue(r.startswith("ERROR: program failed"))
        self.assertIn("ZeroDivisionError", r)
        self.assertIn("does not exist", self.code.run_code("missing.py"))
        self.assertIn("Roblox Studio", self.code.run_code("x.luau") if os.path.exists(
            os.path.join(self.dir, "x.luau")) else self._luau())

    def _luau(self):
        self.code.save_blocks("```lua\n-- file: x.luau\nprint(1)\n```")
        return self.code.run_code("x.luau")

    def test_list_and_read(self):
        self.code.save_blocks(PY)
        self.assertIn("hello.py", self.code.list_code())
        self.assertIn("   2 print(f'Hello {name}!')", self.code.read_code("hello.py"))


class AgentCodeTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def make(self, replies):
        mem = Memory(os.path.join(self.dir, "m.json"))
        llm = FakeLLM(replies)
        tools = Tools(llm, mem)
        code = Code(os.path.join(self.dir, "code"))
        code.register(tools)
        return Agent({"name": "Nova", "history_messages": 20}, llm, tools, mem, code=code), llm, code

    def test_code_is_saved_and_claim_is_true(self):
        a, llm, code = self.make([("I've created hello.py for you:\n" + PY[13:], [])])
        events = []
        a.run("write a hello program in python", events.append, lambda n, x: True, threading.Event())
        self.assertTrue(os.path.exists(os.path.join(code.dir, "hello.py")))
        saved = [e for e in events if e["type"] == "saved"]
        self.assertEqual(saved[0]["files"][0]["name"], "hello.py")
        self.assertEqual(len(llm.seen), 1)  # no "you called no tool" nudge

    def test_write_run_fix_loop(self):
        bad = "```python\n# file: t.py\nprint(1/0)\n```"
        good = "Fixed:\n```python\n# file: t.py\nprint(42)\n```"
        run = [{"function": {"name": "run_code", "arguments": {"file": "t.py"}}}]
        a, llm, code = self.make([(bad, run), (good, run), ("It prints 42 now.", [])])
        events = []
        a.run("write t.py", events.append, lambda n, x: True, threading.Event())
        results = [e for e in events if e["type"] == "tool_result"]
        self.assertFalse(results[0]["ok"])
        self.assertTrue(results[1]["ok"])
        self.assertIn("42", results[1]["result"])
        # all visible parts are kept in history, with both versions of the code
        self.assertIn("print(42)", a.history[-1]["content"])

    def test_asked_to_test_means_it_runs(self):
        block = "```python\n# file: t.py\nprint(7)\n```"
        run = [{"function": {"name": "run_code", "arguments": {"file": "t.py"}}}]
        a, llm, _c = self.make([(block, []), ("", run), ("It printed 7.", [])])
        events = []
        out = a.run("write t.py that prints 7 and test it", events.append, lambda n, x: True, threading.Event())
        self.assertEqual(out, "It printed 7.")
        self.assertIn("didn't", llm.seen[1][-1]["content"])
        self.assertTrue(any(e["type"] == "tool_result" and "7" in e["result"] for e in events))
        a2, llm2, _c2 = self.make([(block, [])])  # not asked to test: no extra round
        a2.run("write t.py that prints 7", lambda e: None, lambda n, x: True, threading.Event())
        self.assertEqual(len(llm2.seen), 1)

    def test_old_code_is_compacted(self):
        a, _llm, _code = self.make([])
        a.history = [{"role": "user", "content": "q1"},
                     {"role": "assistant", "content": "```python\n# file: a.py\n" + "x=1\n" * 200 + "```"},
                     {"role": "user", "content": "q2"}, {"role": "assistant", "content": "ok"},
                     {"role": "user", "content": "q3"}, {"role": "assistant", "content": "fine"}]
        ctx = a._context()
        self.assertIn("[code of a.py was here", ctx[1]["content"])
        self.assertLess(len(ctx[1]["content"]), 100)

    def test_coding_hides_write_file_and_think_is_optional(self):
        a, llm, _code = self.make([("ok", []), ("ok", []), ("ok", [])])
        a.run("write a snake game in python", lambda e: None, lambda n, x: True, threading.Event())
        self.assertNotIn("write_file", llm.tool_names)
        self.assertIn("run_code", llm.tool_names)
        self.assertFalse(llm.think)  # off by default: speed first
        a.cfg["think_for_code"] = True
        a.run("write a snake game in python", lambda e: None, lambda n, x: True, threading.Event())
        self.assertTrue(llm.think)
        a.run("what is OSPF", lambda e: None, lambda n, x: True, threading.Event())
        self.assertIn("write_file", llm.tool_names)
        self.assertFalse(llm.think)

    def test_code_requests_think(self):
        for s in ("write a snake game in python", "make me a website", "írj egy programot ami összead",
                  "create a discord bot", "fix my code"):
            self.assertTrue(CODE_WORK.search(s), s)
        for s in ("what is OSPF", "open spotify", "how much RAM do I have"):
            self.assertFalse(CODE_WORK.search(s), s)


if __name__ == "__main__":
    unittest.main()
