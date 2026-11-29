"""Internet knowledge: web search (ddgs, safe search on; Wikipedia as fallback),
page reading (trafilatura), and a local knowledge base. Every page Nova reads
is cut into pieces, embedded (qwen3-embedding on the GPU) and kept, so it can
remember what it learned and recall it in later conversations."""
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import os
import re
import threading
import time

import numpy as np
import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/140.0 Safari/537.36")
WIKI_UA = "NovaLocalAssistant/1.0 (personal desktop assistant; python-requests)"
HU = re.compile(r"[őűáéíóöüú]", re.I)
BLOCKED = re.compile(r"you are a bot|are you a robot|verify you are human|captcha|access denied|"
                     r"enable javascript|unusual traffic|request blocked|cloudflare|"
                     r"we apologize for the inconvenience|just a moment\.\.\.", re.I)
QUERY_PREFIX = "Instruct: Given a question, retrieve web passages that answer it\nQuery: "
MAX_CHUNKS = 20000


def chunk_text(text, size=800):
    """Split on paragraphs into pieces of about `size` characters."""
    parts, cur = [], ""
    for para in re.split(r"\n\s*\n|\n", text):
        para = para.strip()
        if not para:
            continue
        if len(cur) + len(para) + 1 > size and cur:
            parts.append(cur)
            cur = ""
        while len(para) > size * 1.5:  # very long paragraph
            parts.append(para[:size])
            para = para[size:]
        cur = (cur + "\n" + para).strip()
    if cur:
        parts.append(cur)
    return [p for p in parts if len(p) > 60]


class Knowledge:
    def __init__(self, folder, ollama_url, model):
        self.folder, self.url, self.model = folder, ollama_url.rstrip("/"), model
        os.makedirs(folder, exist_ok=True)
        self.meta_path = os.path.join(folder, "chunks.jsonl")
        self.vec_path = os.path.join(folder, "vectors.npy")
        self.lock = threading.Lock()
        self.chunks, self.vecs = [], np.zeros((0, 0), np.float32)
        try:
            with open(self.meta_path, encoding="utf-8") as f:
                self.chunks = [json.loads(l) for l in f if l.strip()]
            self.vecs = np.load(self.vec_path)
            if len(self.vecs) != len(self.chunks):
                raise ValueError("knowledge files out of sync")
        except (OSError, ValueError):
            self.chunks, self.vecs = [], np.zeros((0, 0), np.float32)

    def embed(self, texts, query=False):
        out = []
        for i in range(0, len(texts), 32):
            batch = [QUERY_PREFIX + t if query else t for t in texts[i:i + 32]]
            r = requests.post(self.url + "/api/embed", json={
                "model": self.model, "input": batch, "keep_alive": -1,
                # num_gpu 0: on the CPU. Measured faster than on the GPU (35 vs 231 ms a query) and frees 1 GB VRAM.
                "options": {"use_mmap": True, "num_gpu": 0}}, timeout=120)  # same load options every time
            r.raise_for_status()
            out.extend(r.json()["embeddings"])
        v = np.asarray(out, np.float32)
        return v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)

    def warm(self):
        self.embed(["warm up"])

    def add(self, url, title, pieces, vecs=None):
        if not pieces:
            return 0
        if vecs is None:
            vecs = self.embed(pieces)
        today = dt.date.today().isoformat()
        with self.lock:
            keep = [i for i, c in enumerate(self.chunks) if c["url"] != url]  # replace old copy
            self.chunks = [self.chunks[i] for i in keep]
            self.vecs = self.vecs[keep] if len(self.vecs) else np.zeros((0, vecs.shape[1]), np.float32)
            self.chunks += [{"url": url, "title": title, "text": p, "date": today} for p in pieces]
            self.vecs = np.vstack([self.vecs, vecs]) if len(self.vecs) else vecs
            if len(self.chunks) > MAX_CHUNKS:  # forget the oldest
                cut = len(self.chunks) - MAX_CHUNKS
                self.chunks, self.vecs = self.chunks[cut:], self.vecs[cut:]
            self._save()
        return len(pieces)

    @staticmethod
    def _replace(src, dst):
        # Windows: antivirus/indexer can hold a just-written file for a moment
        for attempt in range(20):
            try:
                os.replace(src, dst)
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.05)

    def _save(self):
        tmp = self.meta_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for c in self.chunks:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")
        self._replace(tmp, self.meta_path)
        with open(self.vec_path + ".tmp", "wb") as f:
            np.save(f, self.vecs)
        self._replace(self.vec_path + ".tmp", self.vec_path)

    def search(self, query, k=5, min_score=0.0, qvec=None):
        if not self.chunks:
            return []
        q = qvec if qvec is not None else self.embed([query], query=True)[0]
        with self.lock:
            if not self.chunks:
                return []
            scores = self.vecs @ q
            order = np.argsort(-scores)[:k * 3]
            out, seen = [], set()
            for i in order:
                c = self.chunks[i]
                key = (c["url"], c["text"][:80])
                if scores[i] < min_score or key in seen:
                    continue
                seen.add(key)
                out.append((float(scores[i]), c))
                if len(out) >= k:
                    break
            return out

    def stats(self):
        with self.lock:
            return {"pages": len({c["url"] for c in self.chunks}), "pieces": len(self.chunks),
                    "recent": list(dict.fromkeys(c["title"] or c["url"] for c in reversed(self.chunks)))[:8]}

    def clear(self):
        with self.lock:
            self.chunks, self.vecs = [], np.zeros((0, 0), np.float32)
            for p in (self.meta_path, self.vec_path):
                if os.path.exists(p):
                    os.remove(p)


class Web:
    def __init__(self, knowledge, log=None):
        self.kb, self.log = knowledge, log
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9,hu;q=0.8"})

    # ----- search -----
    def search(self, query, n=6):
        region = "hu-hu" if HU.search(query) else "wt-wt"
        try:
            from ddgs import DDGS
            res = DDGS(timeout=8).text(query, region=region, safesearch="on", max_results=n)
            out = [{"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")}
                   for r in res if r.get("href")]
            if out:
                return out
        except Exception as e:  # noqa: BLE001 - fall back to Wikipedia
            if self.log:
                self.log.warning("ddgs failed: %s", e)
        return self.wikipedia(query, n)

    def wikipedia(self, query, n=5):
        lang = "hu" if HU.search(query) else "en"
        try:
            r = requests.get(f"https://{lang}.wikipedia.org/w/api.php", headers={"User-Agent": WIKI_UA},
                             params={"action": "query", "list": "search", "srsearch": query,
                                     "format": "json", "srlimit": n}, timeout=8)
            items = r.json().get("query", {}).get("search", [])
        except (requests.RequestException, ValueError):
            return []
        return [{"title": i["title"], "url": f"https://{lang}.wikipedia.org/wiki/" + i["title"].replace(" ", "_"),
                 "snippet": re.sub("<[^>]+>", "", i.get("snippet", ""))} for i in items]

    # ----- reading -----
    def fetch(self, url):
        """Returns (title, text) or raises ValueError."""
        import trafilatura
        if not re.match(r"^https?://", url):
            url = "https://" + url
        headers = {"User-Agent": WIKI_UA} if "wikipedia.org" in url else None
        r = self.s.get(url, timeout=8, headers=headers, stream=True)
        r.raise_for_status()
        ctype = r.headers.get("content-type", "")
        if "html" not in ctype and "text" not in ctype:
            raise ValueError(f"not a web page ({ctype or 'unknown type'})")
        raw = r.raw.read(3_000_000, decode_content=True)
        html = raw.decode(r.encoding or "utf-8", errors="replace")
        text = trafilatura.extract(html, include_tables=True, include_comments=False, favor_precision=True) or ""
        meta = trafilatura.extract_metadata(html)
        title = (meta.title if meta and meta.title else url)[:150]
        if len(text) < 2000 and (BLOCKED.search(title + "\n" + text) or
                                 (len(text) < 300 and BLOCKED.search(html[:5000]))):
            raise ValueError("the site blocked automatic reading")
        if len(text) < 150:
            raise ValueError("no readable text on the page")
        return title, text

    def _fetch_many(self, results, limit):
        pages = []
        with cf.ThreadPoolExecutor(max_workers=limit) as ex:
            futs = {ex.submit(self.fetch, r["url"]): r for r in results[:limit]}
            try:
                for fut in cf.as_completed(futs, timeout=12):
                    r = futs[fut]
                    try:
                        title, text = fut.result()
                        pages.append({"url": r["url"], "title": title or r["title"], "text": text})
                    except Exception as e:  # noqa: BLE001 - skip pages that fail
                        if self.log:
                            self.log.info("skip %s: %s", r["url"], e)
            except cf.TimeoutError:
                pass
        order = {r["url"]: i for i, r in enumerate(results)}
        return sorted(pages, key=lambda p: order.get(p["url"], 99))

    def _learn(self, pages):
        """Chunk + embed + store pages. Returns {url: (pieces, vectors)}."""
        out = {}
        for p in pages:
            pieces = chunk_text(p["text"])[:60]
            if not pieces:
                continue
            vecs = self.kb.embed(pieces)
            self.kb.add(p["url"], p["title"], pieces, vecs)
            out[p["url"]] = (pieces, vecs)
        return out

    def _learn_quietly(self, pages):
        try:
            self._learn(pages)
        except Exception as e:  # noqa: BLE001 - background saving must never crash anything
            if self.log:
                self.log.warning("could not save page to knowledge: %s", e)

    # ----- tools -----
    def web_search(self, query):
        res = self.search(query)
        if not res:
            return "ERROR: the search returned nothing (maybe no internet connection)."
        return "\n".join(f"[{i + 1}] {r['title']}\n{r['url']}\n{r['snippet']}" for i, r in enumerate(res))

    def read_webpage(self, url):
        try:
            title, text = self.fetch(url.strip())
        except Exception as e:  # noqa: BLE001
            return f"ERROR: could not read {url}: {e}"
        threading.Thread(target=self._learn_quietly, args=([{"url": url, "title": title, "text": text}],),
                         daemon=True).start()
        more = f"\n[... {len(text) - 6000} more characters]" if len(text) > 6000 else ""
        return f"{title}\n{url}\n\n{text[:6000]}{more}"

    def _excerpts(self, question, results, learned, k):
        """Best pieces for the question across the pages just read."""
        qv = self.kb.embed([question], query=True)[0]
        scored = []
        for url, (pieces, vecs) in learned.items():
            for s, p in zip(vecs @ qv, pieces):
                scored.append((float(s), url, p))
        scored.sort(key=lambda x: -x[0])
        nums = {r["url"]: i + 1 for i, r in enumerate(results)}
        lines, total = [], 0
        for s, url, p in scored[:k]:
            lines.append(f"[{nums.get(url, '?')}] {p}")
            total += len(p)
            if total > 5000:
                break
        return lines

    def research(self, question):
        results = self.search(question)
        if not results:
            return "ERROR: the search returned nothing (maybe no internet connection)."
        pages = self._fetch_many(results, 4)
        learned = self._learn(pages)
        sources = "\n".join(f"[{i + 1}] {r['title']} - {r['url']}" for i, r in enumerate(results))
        snippets = "\n".join(f"[{i + 1}] {r['snippet']}" for i, r in enumerate(results) if r["snippet"])
        ex = self._excerpts(question, results, learned, 7) if learned else []
        return (f"Sources:\n{sources}\n\nSearch snippets:\n{snippets}\n\n"
                + ("Best passages from the pages:\n" + "\n\n".join(ex) if ex else
                   "(no page could be read; use the snippets)")
                + f"\n\n(Read {len(learned)} page(s); they are saved in your knowledge base.)")

    def learn_topic(self, topic):
        results = self.search(topic, n=8)
        if "wikipedia.org" not in " ".join(r["url"] for r in results):
            results += self.wikipedia(topic, 1)
        if not results:
            return "ERROR: the search returned nothing (maybe no internet connection)."
        pages = self._fetch_many(results, 6)
        learned = self._learn(pages)
        if not learned:
            return "ERROR: none of the pages could be read."
        ex = self._excerpts(topic, results, learned, 8)
        saved = "\n".join(f"- {p['title']} ({p['url']}): {len(learned.get(p['url'], ([],))[0])} pieces"
                          for p in pages if p["url"] in learned)
        return f"Learned from {len(learned)} pages and saved them:\n{saved}\n\nKey passages:\n" + "\n\n".join(ex)

    def search_knowledge(self, query):
        hits = self.kb.search(query, k=5, min_score=0.3)
        if not hits:
            return "Nothing about that in my knowledge base yet. Use research to look it up online."
        return "\n\n".join(f"[{c['title']} - {c['url']}, saved {c['date']}, match {s:.2f}]\n{c['text']}"
                           for s, c in hits)

    def recall(self, text, min_score=0.55, k=3):
        """Knowledge pieces relevant to a user message, for the system prompt. Fast (one embed)."""
        if not self.kb.chunks or len(text) < 8:
            return ""
        try:
            hits = self.kb.search(text, k=k, min_score=min_score)
        except requests.RequestException:
            return ""
        return "\n".join(f"- ({c['title']}, {c['url']}, saved {c['date']}): {c['text'][:500]}"
                         for _s, c in hits)

    def register(self, tools):
        _add = lambda tools, *a, **k: tools.add_tool(*a, group="web", **k)  # noqa: E731
        s = {"type": "string"}
        _add(tools, "research", "Look something up on the internet in ONE step: searches, reads the best "
                       "pages and returns sources + the most relevant passages. Use for news, current events, "
                       "prices, versions, recent facts, or anything you are not sure about.",
                       {"question": s}, ["question"], False, self.research)
        _add(tools, "learn_topic", "Learn about a topic in depth: reads up to 6 pages and saves them in your "
                       "knowledge base for later. Use when the user says 'learn about ...'.",
                       {"topic": s}, ["topic"], False, self.learn_topic)
        _add(tools, "web_search", "Plain web search: titles, links and snippets only.",
                       {"query": s}, ["query"], False, self.web_search)
        _add(tools, "read_webpage", "Read the text of one web page (a link the user gave or from search).",
                       {"url": s}, ["url"], False, self.read_webpage)
        _add(tools, "search_knowledge", "Search what you learned from the internet before (your knowledge "
                       "base).", {"query": s}, ["query"], False, self.search_knowledge)
