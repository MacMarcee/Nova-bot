"""Internet/knowledge tests with a fake internet and fake embeddings (offline, fast)."""
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import webknow  # noqa: E402
from agent import Agent  # noqa: E402
from test_nova import FakeLLM  # noqa: E402
from tools import Memory, Tools  # noqa: E402

PAGES = {
    "https://a.example/ospf": ("OSPF timers", "OSPF sends hello packets every 10 seconds on broadcast links.\n\n"
                               "The dead interval is 40 seconds, four times the hello interval.\n\n" + "Filler text. " * 30),
    "https://b.example/cup": ("World Cup 2026", "Spain won the 2026 FIFA World Cup, beating Argentina 1-0 in the final "
                              "after extra time. It was Spain's second World Cup title."),
    "https://c.example/blocked": None,
}
RESULTS = [{"title": t, "url": u, "snippet": (txt or "")[:60]} for u, v in PAGES.items()
           for t, txt in [v or ("Blocked", "")]]


def fake_embed(self, texts, query=False):
    vecs = []
    for t in texts:
        v = np.zeros(256, np.float32)
        for w in re.findall(r"[a-z0-9]+", t.lower().replace("instruct", "")):
            v[hash(w) % 256] += 1
        vecs.append(v)
    v = np.asarray(vecs)
    return v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)


def fake_fetch(self, url):
    page = PAGES.get(url)
    if page is None:
        raise ValueError("the site blocked automatic reading")
    return page


class WebTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.patches = [mock.patch.object(webknow.Knowledge, "embed", fake_embed),
                        mock.patch.object(webknow.Web, "fetch", fake_fetch),
                        mock.patch.object(webknow.Web, "search", lambda self, q, n=6: list(RESULTS)),
                        mock.patch.object(webknow.Web, "wikipedia", lambda self, q, n=5: [])]
        for p in self.patches:
            p.start()
        self.kb = webknow.Knowledge(os.path.join(self.dir, "kb"), "http://x", "m")
        self.web = webknow.Web(self.kb)

    def tearDown(self):
        mock.patch.stopall()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_chunking(self):
        text = "\n\n".join(f"Paragraph {i} " + "word " * 40 for i in range(10))
        parts = webknow.chunk_text(text, size=500)
        self.assertGreater(len(parts), 3)
        self.assertTrue(all(len(p) <= 750 for p in parts))
        self.assertEqual(webknow.chunk_text("tiny"), [])

    def test_research_reads_learns_and_cites(self):
        r = self.web.research("what is the OSPF dead interval")
        self.assertIn("[1] OSPF timers - https://a.example/ospf", r)
        self.assertIn("dead interval is 40 seconds", r)
        self.assertIn("Read 2 page(s)", r)  # blocked page skipped, not fatal
        self.assertEqual(self.kb.stats()["pages"], 2)

    def test_knowledge_persists_and_recalls(self):
        self.web.research("world cup 2026 winner")
        kb2 = webknow.Knowledge(os.path.join(self.dir, "kb"), "http://x", "m")
        self.assertEqual(kb2.stats()["pages"], 2)
        web2 = webknow.Web(kb2)
        self.assertIn("Spain won", web2.search_knowledge("who won the 2026 FIFA World Cup final"))
        self.assertIn("Spain won", web2.recall("who won the FIFA World Cup 2026 final Spain Argentina", min_score=0.3))
        self.assertEqual(web2.recall("hi"), "")

    def test_same_page_replaced_not_duplicated(self):
        self.web.research("ospf")
        n = self.kb.stats()["pieces"]
        self.web.research("ospf again")
        self.assertEqual(self.kb.stats()["pieces"], n)

    def test_learn_topic_and_clear(self):
        r = self.web.learn_topic("OSPF")
        self.assertIn("Learned from 2 pages", r)
        self.kb.clear()
        self.assertEqual(self.kb.stats()["pages"], 0)
        self.assertIn("Nothing about that", self.web.search_knowledge("ospf"))

    def test_read_webpage_errors_are_reported(self):
        self.assertTrue(self.web.read_webpage("https://c.example/blocked").startswith("ERROR"))
        self.assertIn("hello packets", self.web.read_webpage("https://a.example/ospf"))

    def test_no_results(self):
        with mock.patch.object(webknow.Web, "search", lambda self, q, n=6: []):
            self.assertTrue(self.web.research("x").startswith("ERROR"))

    def test_agent_gets_recalled_knowledge(self):
        self.web.research("world cup 2026 winner")
        mem = Memory(os.path.join(self.dir, "m.json"))
        llm = FakeLLM([("Spain.", [])])
        agent = Agent({"name": "Nova", "history_messages": 20}, llm, Tools(llm, mem), mem,
                      recall=lambda t: self.web.recall(t, min_score=0.3))
        agent.run("who won the FIFA World Cup 2026 final Spain Argentina", lambda e: None,
                  lambda n, a: True, threading.Event())
        self.assertIn("Spain won", llm.seen[0][0]["content"])

    def test_agent_emits_sources(self):
        mem = Memory(os.path.join(self.dir, "m.json"))
        call = [{"function": {"name": "research", "arguments": {"question": "ospf dead interval"}}}]
        llm = FakeLLM([("", call), ("It is 40 seconds [1].", [])])
        tools = Tools(llm, mem)
        self.web.register(tools)
        events = []
        Agent({"name": "Nova", "history_messages": 20}, llm, tools, mem).run(
            "ospf dead interval?", events.append, lambda n, a: True, threading.Event())
        src = [e for e in events if e["type"] == "sources"][0]["items"]
        self.assertEqual(src[0], {"n": 1, "title": "OSPF timers", "url": "https://a.example/ospf"})

    def test_tools_registered(self):
        tools = Tools(None, Memory(os.path.join(self.dir, "m.json")))
        self.web.register(tools)
        for n in ("research", "learn_topic", "web_search", "read_webpage", "search_knowledge"):
            self.assertIn(n, tools.spec)
        self.assertIn("OSPF timers", tools.call("research", {"question": "ospf"}))


class BlockDetectTests(unittest.TestCase):
    def test_blocked_regex(self):
        self.assertTrue(webknow.BLOCKED.search("...your activity made us think that you are a bot."))
        self.assertFalse(webknow.BLOCKED.search("OSPF hello packets are sent every 10 seconds"))


if __name__ == "__main__":
    unittest.main()
