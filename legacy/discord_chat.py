"""Talk to Nova from anywhere through Discord direct messages (two-way, unlike the one-way webhook).

How it works: you make a private Discord bot (Developer Portal), give Nova its token and your own Discord user ID.
Nova connects out to Discord (nothing is opened on your PC) and answers ONLY direct messages from that one user ID;
everyone else is ignored silently. The bot token is stored encrypted (secretstore, DPAPI).

It also answers in a server, but only when you @mention it (the replies are visible to everyone in that channel,
so use a private server). Messages count as coming from the phone: "Full control" is treated as "Trusted", and anything that would change
or send something asks you first in the same chat ("YES" / "NO"; the can't-undo ones need the word CONFIRM)."""
import asyncio
import logging
import queue
import re
import threading

import secretstore

log = logging.getLogger("nova")
LIMIT = 1900  # Discord allows 2000 characters per message
YES = {"yes", "y", "ok", "okay", "igen", "allow", "go"}
NO = {"no", "n", "nope", "nem", "deny", "stop", "cancel"}


def split_message(text, limit=LIMIT):
    text = (text or "").strip() or "(no answer)"
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    return parts + [text]


class Relay:
    """Runs one DM through Nova and talks back. `api` is the app's Api, `send` posts a message to the user.
    Kept free of the Discord library so it can be tested offline."""

    def __init__(self, api, send):
        self.api, self.send = api, send
        self.pending = None  # {"id", "level"} of an Allow question waiting for the user's reply
        self.lock = threading.Lock()

    def handle(self, text):
        """Called for each DM from the allowed user (in a worker thread)."""
        text = (text or "").strip()
        if not text:
            return
        if self.pending:
            return self._answer(text)
        if not self.lock.acquire(blocking=False):
            return self.send("Still working on your last message. Wait for the answer first.")
        try:
            self._run(text)
        finally:
            self.lock.release()

    def _answer(self, text):
        p, word = self.pending, text.strip().lower()
        if p["level"] == "catastrophic":  # can't be undone: needs the word CONFIRM, not just yes
            ok = text.strip() == "CONFIRM"
            if not ok and word in YES:
                return self.send("This can't be undone. Type CONFIRM (capitals) to do it, or NO.")
        else:
            ok = word in YES
        if not ok and word not in NO and p["level"] != "catastrophic":
            return self.send("Reply YES to allow or NO to deny.")
        self.pending = None
        self.api.allow_reply(p["id"], ok)
        self.send("Allowed." if ok else "Denied.")

    def _run(self, text):
        q = queue.Queue()
        self.api._emit.listeners.add(q)
        answer = []
        try:
            if not self.api.send(text, False, origin="phone"):
                return self.send("I'm busy or still loading. Try again in a moment.")
            while True:
                try:
                    ev = q.get(timeout=900)
                except queue.Empty:
                    return self.send("That took too long, I gave up waiting.")
                t = ev.get("type")
                if t == "token":
                    answer.append(ev["text"])
                elif t == "reset":
                    answer = []
                elif t == "allow":
                    self.pending = {"id": ev["id"], "level": ev.get("level")}
                    ask = "I need your OK.\n" + str(ev.get("preview") or ev.get("name"))[:1200]
                    ask += ("\n\nThis can't be undone. Type CONFIRM to do it, or NO."
                            if ev.get("level") == "catastrophic" else "\n\nReply YES to allow or NO to deny.")
                    self.send(ask)
                elif t == "error":
                    self.send("Something went wrong: " + str(ev.get("text"))[:300])
                elif t == "done":
                    final = "".join(answer).strip() or str(ev.get("text") or "").strip()
                    return self.send(final)
        finally:
            self.pending = None
            self.api._emit.listeners.discard(q)


def status():
    d = secretstore.load("discord_bot") or {}
    return {"connected": bool(d.get("token")), "user_id": d.get("user_id", "")}


def save(token, user_id):
    token, user_id = (token or "").strip(), str(user_id or "").strip()
    if not token or not user_id.isdigit():
        raise ValueError("Paste the bot token and your Discord user ID (a long number).")
    secretstore.save("discord_bot", {"token": token, "user_id": user_id})


def forget():
    secretstore.delete("discord_bot")


class Bot:
    """The Discord connection (discord.py in its own thread)."""

    def __init__(self, api):
        self.api, self.loop, self.client, self.thread, self.error = api, None, None, None, ""
        self.ignored = ""  # ID of the last DM that was ignored because it wasn't from your saved ID

    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self):
        cfg = secretstore.load("discord_bot") or {}
        if not cfg.get("token") or self.running():
            return
        self.error = ""
        self.thread = threading.Thread(target=self._run, args=(cfg["token"], int(cfg["user_id"])), daemon=True,
                                       name="discord-chat")
        self.thread.start()

    def stop(self):
        if self.loop and self.client:
            try:
                asyncio.run_coroutine_threadsafe(self.client.close(), self.loop).result(10)
            except Exception:  # noqa: BLE001
                pass
        if self.thread and self.thread.is_alive():
            self.thread.join(10)  # a new start() must not find the old connection still running

    def _run(self, token, user_id):
        import discord
        intents = discord.Intents.default()
        intents.message_content = True  # must also be switched on in the Developer Portal
        client = discord.Client(intents=intents)
        loop = asyncio.new_event_loop()
        self.loop, self.client = loop, client
        relay_for = {}

        @client.event
        async def on_ready():
            log.info("discord chat ready as %s", client.user)

        @client.event
        async def on_message(m):
            if m.author.bot:
                return
            in_server = m.guild is not None
            if m.author.id != user_id:
                if not in_server:  # a DM from someone else (or from a different account than the saved ID)
                    self.ignored = str(m.author.id)
                    log.info("discord DM ignored: from ID %s, but the saved ID is %s", m.author.id, user_id)
                return  # server chatter from other people is none of Nova's business
            text = m.content or ""
            if in_server:
                # In a server Nova only listens when you @mention it (or while it waits for your YES/NO).
                relay = relay_for.get("r")
                waiting = bool(relay and relay.pending)
                if client.user not in m.mentions and not waiting:
                    return
                text = re.sub(rf"<@!?{client.user.id}>", "", text).strip()
                if not text:
                    return
            self.ignored = ""
            log.info("discord %s received (%d characters)", "server message" if in_server else "DM", len(text))
            ch = m.channel
            send = lambda text: [asyncio.run_coroutine_threadsafe(ch.send(p), loop) for p in split_message(text)]  # noqa: E731
            relay = relay_for.setdefault("r", Relay(self.api, send))
            relay.send = send

            def work():
                try:
                    relay.handle(text)
                except Exception as e:  # noqa: BLE001 - never fail silently: say it in the chat and in the log
                    log.exception("discord relay failed")
                    send(f"Something broke on my side: {type(e).__name__}: {e}"[:400])
            await loop.run_in_executor(None, work)

        @client.event
        async def on_error(event, *a, **k):
            log.exception("discord event %s failed", event)

        try:
            loop.run_until_complete(client.start(token))
        except Exception as e:  # noqa: BLE001 - bad token, no internet, intents off
            self.error = str(e)[:200]
            log.warning("discord chat stopped: %s", e)
        finally:
            try:
                loop.run_until_complete(client.close())
            except Exception:  # noqa: BLE001
                pass
