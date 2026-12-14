"""شفاطة v4 — شخصية AI حية في لايف تيك توك: بتسمع، بتتكلم، وليها مشاعر وأوضة.

python shafata.py --demo      تجربة كاملة من غير مفاتيح
python shafata.py --test      اكتب أحداث بإيدك في التيرمنال
python shafata.py             لايف حقيقي

الصفحات:  /  (Overlay لـ OBS)   /control  (لوحة التحكم)   /ears  (ودان شفاطة — الميكروفون)
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import logging
import os
import random
import re
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import local_brain
from emotions import EMOTIONS, Bonds, Mood, classify, humanize, norm, voice_params
from memory import ACTS, FORGET, FORMS, SUMMARY_PROMPT, Memory, parse_reply

ROOT = Path(__file__).resolve().parent
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("shafata")

VOICES = {
    "ar-EG": "ar-EG-ShakirNeural",
    "ar-SA": "ar-SA-HamedNeural",
    "en-US": "en-US-GuyNeural",
    "es-ES": "es-ES-AlvaroNeural",
    "hi-IN": "hi-IN-MadhurNeural",
}
MAX_QUEUE = 30
MAX_AGE = 40          # ثواني: كومنت أقدم من كده بيتسيب
HEARD_AGE = 20
JOIN_GAP = 11
FOLLOW_GAP = 18
CROWD_AT = 9          # لو الطابور وصل كده شفاطة بيعلّق إن الكومنتات كتير
CONVO_WINDOW = 25     # بعد ما يرد على المضيف، المضيف يكمل من غير ما ينادي

BASE_SCORE = {"Gift": 100, "Heard": 95, "Sleepy": 90, "Crowd": 85, "Follow": 80, "Share": 60,
              "Chat": 50, "Guest": 50, "Join": 30, "Like": 15, "Idle": 5}
PRIORITY_EVENTS = {"Gift", "Follow", "Heard", "Sleepy", "Crowd"}
CHAT_EVENTS = {"Chat", "Guest"}

DEFAULT_SETTINGS = {
    "voice_on": True, "auto_idle": True, "allow_sleep": True, "expressive_voice": True,
    "hear_mode": "wake", "echo_guard": True, "voice_rate": "+5%", "voice_pitch": "+0Hz",
}


# ───────────────────────── إعدادات ─────────────────────────
def load_config():
    path = ROOT / "config.json"
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    config["api_key"] = os.environ.get("SHAFATA_API_KEY") or config.get("api_key", "")
    config["host"] = os.environ.get("SHAFATA_HOST") or config.get("host", "127.0.0.1")
    config.setdefault("port", 8765)
    config.setdefault("idle_seconds", 50)
    config.setdefault("voice_rate", "+5%")
    config.setdefault("voice_pitch", "+0Hz")
    config.setdefault("reconnect_delay", 7)
    config.setdefault("hear_mode", "wake")
    config.setdefault("wake_words", ["شفاطة", "شفاطه", "shafata"])
    config.setdefault("host_name", "المضيف")
    config.setdefault("allow_sleep", True)
    config.setdefault("sleep_after", 240)
    config.setdefault("echo_guard", True)
    config.setdefault("expressive_voice", True)
    config.setdefault("room_time", "auto")
    return config


def load_blocked():
    path = ROOT / "blocked.txt"
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [w.strip().lower() for w in lines if w.strip() and not w.startswith("#")]


def is_blocked(text: str, words: list[str]) -> bool:
    text = text.lower()
    return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text) for w in words)


def make_llm(config: dict):
    url = config["base_url"].rstrip("/") + "/chat/completions"

    def ask(system: str, user: str) -> str:
        summary = system == SUMMARY_PROMPT
        body = {
            "model": config["model"],
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.7 if summary else 0.9,
            "max_tokens": 700 if summary else 200,
        }
        headers = {"Content-Type": "application/json"}
        if config["api_key"]:
            headers["Authorization"] = f"Bearer {config['api_key']}"
        req = urllib.request.Request(url, json.dumps(body).encode(), headers)
        with urllib.request.urlopen(req, timeout=95 if summary else 24) as resp:
            data = json.load(resp)
            return data["choices"][0]["message"]["content"].strip()

    return ask


# ───────────────────────── المسرح (HTTP + الحالة + الصوت) ─────────────────────────
class Stage:
    def __init__(self, config: dict):
        self.config = config
        self.settings = {**DEFAULT_SETTINGS}
        for key in DEFAULT_SETTINGS:
            if key in config:
                self.settings[key] = config[key]
        self.state = {
            "id": 0, "seq": 0, "phase": "idle", "form": "normal", "act": "idle", "emo": "neutral",
            "speech": "", "audio": "", "dur": 0, "user": "", "event": "", "comment": "",
            "listening": False, "asleep": False, "mood": {}, "heard": "", "room_time": config.get("room_time", "auto"),
        }
        self.done = threading.Event()
        self.ids = itertools.count(int(time.time()))
        self.audio_dir = ROOT / "audio"
        self.audio_dir.mkdir(exist_ok=True)
        self.bot: Bot | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.lock: asyncio.Lock | None = None
        self.overlay_seen = 0.0
        self.speaking_until = 0.0
        self.last_spoken = ""
        self.override_emo_until = 0.0
        self.listening_until = 0.0

    # ---- الحالة ----
    def set(self, **kw):
        self.state = {**self.state, **kw, "seq": self.state["seq"] + 1}

    def ambient(self, mood: Mood):
        """لما شفاطة ساكت: الوش بيتبع المزاج."""
        now = time.monotonic()
        changes = {"mood": mood.snapshot(), "asleep": mood.asleep}
        if self.state["phase"] == "idle":
            if now >= self.override_emo_until:
                changes["emo"] = mood.dominant()
            if self.listening_until and now > self.listening_until:
                changes["listening"] = False
                self.listening_until = 0.0
        if any(self.state.get(k) != v for k, v in changes.items()):
            self.set(**changes)

    def call(self, fn, *args):
        """نادي دالة على لوب الـ asyncio من ثريد الـ HTTP بأمان."""
        if self.loop and self.bot:
            self.loop.call_soon_threadsafe(fn, *args)

    # ---- HTTP ----
    def serve(self, host: str, port: int):
        stage = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                url = urlparse(self.path)
                path, query = url.path, parse_qs(url.query)
                if path == "/":
                    return self.send_file(ROOT / "overlay.html", "text/html; charset=utf-8")
                if path in {"/control", "/control/"}:
                    return self.send_file(ROOT / "control.html", "text/html; charset=utf-8")
                if path in {"/ears", "/ears/"}:
                    return self.send_file(ROOT / "ears.html", "text/html; charset=utf-8")
                if path == "/state":
                    if query.get("o"):
                        stage.overlay_seen = time.monotonic()
                    return self.json(stage.state)
                if path == "/api/status":
                    return self.status()
                if path == "/api/settings":
                    return self.json({**stage.settings, "wake_words": stage.config["wake_words"]})
                if m := re.fullmatch(r"/audio/(\d+\.mp3)", path):
                    return self.send_file(stage.audio_dir / m[1], "audio/mpeg")
                if m := re.fullmatch(r"/assets/([a-z0-9_]+\.(png|jpg|webp|jpeg))", path):
                    kind = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}[m[2]]
                    return self.send_file(ROOT / "assets" / m[1], kind)
                if path == "/done":
                    if query.get("id", [""])[0] == str(stage.state["id"]):
                        stage.done.set()
                    return self.reply(b"ok", "text/plain")
                self.send_error(404)

            def origin_ok(self) -> bool:
                origin = self.headers.get("Origin")
                if not origin:
                    return True
                return urlparse(origin).netloc in {f"127.0.0.1:{port}", f"localhost:{port}", self.headers.get("Host", "")}

            def do_POST(self):
                if not self.origin_ok():
                    return self.send_error(403)
                try:
                    length = min(int(self.headers.get("Content-Length", 0)), 20000)
                    data = json.loads((self.rfile.read(length) if length else b"{}").decode() or "{}")
                    if not isinstance(data, dict):
                        data = {}
                except Exception:
                    data = {}
                bot, path = stage.bot, self.path

                if path == "/api/push":
                    if bot:
                        stage.call(bot.push, str(data.get("event", "Chat")), str(data.get("user", "")), str(data.get("text", "")))
                    return self.json({"ok": True})
                if path == "/api/hear":
                    result = bot.hear(str(data.get("text", "")), threading_safe=True) if bot else "no-bot"
                    return self.json({"ok": True, "result": result})
                if path == "/api/listening":
                    on = bool(data.get("on"))
                    stage.listening_until = time.monotonic() + 6 if on else 0.0
                    stage.set(listening=on)
                    return self.json({"ok": True})
                if path == "/api/force_form":
                    form = data.get("form", "normal")
                    if form in FORMS:
                        stage.set(form=form, act="idle", speech="", audio="")
                    return self.json({"ok": True})
                if path == "/api/force_emotion":
                    emo = data.get("emotion", "neutral")
                    if emo in EMOTIONS:
                        stage.override_emo_until = time.monotonic() + float(data.get("seconds", 8))
                        stage.set(emo=emo)
                    return self.json({"ok": True})
                if path == "/api/speak":
                    if bot and stage.loop:
                        asyncio.run_coroutine_threadsafe(bot.say_manual(data), stage.loop)
                    return self.json({"ok": True})
                if path == "/api/sleep" and bot:
                    stage.call(bot.go_sleep)
                    return self.json({"ok": True})
                if path == "/api/wake" and bot:
                    stage.call(bot.wake_up)
                    return self.json({"ok": True})
                if path == "/api/settings":
                    stage.update_settings(data)
                    return self.json({"ok": True, **stage.settings})
                if path == "/api/forget_all":
                    if bot:
                        bot.memory.log = []
                        bot.memory._save(bot.memory.log_file, [])
                        bot.overheard.clear()
                    return self.json({"ok": True})
                self.send_error(404)

            def status(self):
                bot = stage.bot
                mem = bot.memory if bot else None
                bonds = mem.data["bonds"] if mem else {}
                top_bonds = sorted(bonds.items(), key=lambda kv: -kv[1].get("aff", 0))[:6]
                return self.json({
                    "stats": mem.session_stats if mem else {},
                    "queue": bot.queue.qsize() if bot else 0,
                    "recent": mem.recent_log(40) if mem else [],
                    "top_users": mem.top_users(8) if mem else [],
                    "bonds": [{"user": u, **b} for u, b in top_bonds],
                    "lives": mem.data.get("lives", [])[-5:] if mem else [],
                    "state": stage.state,
                    "mood": bot.engine.mood.snapshot() if bot else {},
                    "settings": stage.settings,
                    "overheard": list(bot.overheard) if bot else [],
                    "overlay_online": time.monotonic() - stage.overlay_seen < 5,
                })

            def send_file(self, file: Path, kind: str):
                if not file.is_file():
                    return self.send_error(404)
                self.reply(file.read_bytes(), kind)

            def json(self, obj):
                self.reply(json.dumps(obj, ensure_ascii=False).encode(), "application/json")

            def reply(self, data: bytes, kind: str):
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer((host, port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def update_settings(self, data: dict):
        for key, default in DEFAULT_SETTINGS.items():
            if key not in data:
                continue
            value = data[key]
            if isinstance(default, bool):
                self.settings[key] = bool(value)
            elif key == "hear_mode" and value in {"wake", "always", "off"}:
                self.settings[key] = value
            elif key == "voice_rate" and re.fullmatch(r"[-+]\d{1,2}%", str(value)):
                self.settings[key] = str(value)
            elif key == "voice_pitch" and re.fullmatch(r"[-+]\d{1,2}Hz", str(value)):
                self.settings[key] = str(value)
        if self.bot:
            self.bot.engine.mood.allow_sleep = self.settings["allow_sleep"]

    # ---- الكلام ----
    async def synth(self, speech: str, lang: str, emo: str, form: str) -> tuple[str, float]:
        """بيرجّع (مسار الصوت، المدة التقريبية بالثواني). لو فشل بيرجع ("", 0)."""
        try:
            import edge_tts

            number = next(self.ids)
            file = self.audio_dir / f"{number}.mp3"
            params = voice_params(emo, form, self.settings["voice_rate"], self.settings["voice_pitch"],
                                  self.settings["expressive_voice"])
            communicate = edge_tts.Communicate(humanize(speech, emo), VOICES.get(lang, "ar-EG-ShakirNeural"), **params)
            await asyncio.wait_for(communicate.save(str(file)), 20)
            return f"/audio/{number}.mp3", max(1.2, file.stat().st_size / 6000)
        except Exception as e:
            log.warning("صوت فشل: %s", e)
            return "", 0.0

    async def say(self, form, lang, act, speech, emo="neutral", user="", event="", comment="", voice_on=None):
        if self.lock is None:
            self.lock = asyncio.Lock()
        async with self.lock:
            voice_on = self.settings["voice_on"] if voice_on is None else voice_on
            audio, dur = ("", 0.0)
            if voice_on and speech:
                audio, dur = await self.synth(speech, lang, emo, form)
            if not dur:
                dur = min(1.6 + len(speech) * 0.07, 12)
            number = next(self.ids)
            self.last_spoken = speech
            self.done.clear()
            self.speaking_until = time.monotonic() + dur + 6
            self.set(id=number, phase="speaking", form=form, act=act, emo=emo, speech=speech, audio=audio,
                     dur=round(dur, 2), user=user, event=event, comment=comment, listening=False)

            overlay_online = time.monotonic() - self.overlay_seen < 5
            await asyncio.to_thread(self.done.wait, dur + 6 if overlay_online else dur)
            self.speaking_until = time.monotonic()
            self.set(phase="idle", form="normal", act="idle", speech="", audio="", dur=0, user="", event="", comment="")
            for old in sorted(self.audio_dir.glob("*.mp3"))[:-7]:
                old.unlink(missing_ok=True)


# ───────────────────────── طابور ذكي ─────────────────────────
@dataclass
class Item:
    event: str
    user: str
    text: str
    born: float
    order: int
    forget: bool = False
    tags: set = field(default_factory=set)
    count: int = 1
    woke: bool = False


class Pending:
    """بديل asyncio.Queue: بنختار الأنسب مش الأقدم."""

    def __init__(self):
        self.items: list[Item] = []
        self.unfinished = 0
        self._wake = asyncio.Event()
        self._idle = asyncio.Event()
        self._idle.set()

    def put(self, item: Item):
        self.items.append(item)
        self.unfinished += 1
        self._idle.clear()
        self._wake.set()

    def drop(self, item: Item):
        if item in self.items:
            self.items.remove(item)
            self.task_done()

    def qsize(self) -> int:
        return len(self.items)

    def empty(self) -> bool:
        return not self.items

    async def get(self, chooser) -> Item:
        while not self.items:
            self._wake.clear()
            await self._wake.wait()
        item = chooser(self.items)
        self.items.remove(item)
        return item

    def task_done(self):
        self.unfinished = max(0, self.unfinished - 1)
        if self.unfinished == 0:
            self._idle.set()

    async def join(self):
        await self._idle.wait()


class Engine:
    """المزاج + العلاقات."""

    def __init__(self, memory: Memory, config: dict):
        self.mood = Mood(float(config.get("sleep_after", 240)), bool(config.get("allow_sleep", True)))
        self.bonds = Bonds(memory.data["bonds"])


# ───────────────────────── البوت ─────────────────────────
class Bot:
    def __init__(self, ask, memory: Memory, stage: Stage, blocked: list, config: dict, engine: Engine | None = None):
        self.ask = ask
        self.memory = memory
        self.stage = stage
        self.blocked = blocked
        self.config = config
        self.engine = engine or Engine(memory, config)
        self.prompt = (ROOT / "prompt.txt").read_text(encoding="utf-8-sig")
        self.queue = Pending()
        self.order = itertools.count()
        self.last_join = float("-inf")
        self.last_follow = float("-inf")
        self.last_activity = time.monotonic()
        self.last_crowd = float("-inf")
        self.last_replied_user = ""
        self.convo_until = 0.0
        self.overheard: deque[str] = deque(maxlen=5)
        self.running = True
        self.wakes = [norm(w).split()[-1] for w in config.get("wake_words", []) if w.strip()]
        stage.bot = self

    # ---- استقبال الأحداث ----
    @property
    def mood(self) -> Mood:
        return self.engine.mood

    def push(self, event: str, user: str = "", text: str = ""):
        now = time.monotonic()
        forget = event == "Chat" and bool(FORGET.search(text))
        if not forget:
            if is_blocked(f"{user} {text}", self.blocked):
                return
            if event == "Join":
                if not self.mood.asleep and (now - self.last_join < JOIN_GAP or not self.queue.empty()):
                    return
                self.last_join = now
            if event == "Follow":
                if now - self.last_follow < FOLLOW_GAP:
                    return
                self.last_follow = now

        tags = classify(text) if event in CHAT_EVENTS else set()
        count = 1
        if event == "Gift" and (m := re.search(r"x\s*(\d+)", text)):
            count = int(m.group(1))
        item = Item(event, user, text, now, next(self.order), forget, tags, count)

        if event != "Idle":
            self.last_activity = now
        if not forget and event != "Idle":
            item.woke = self.mood.apply(event, tags, count)
            self.engine.bonds.react(user, event, tags, count)
            if item.woke:
                self.stage.set(asleep=False, emo="surprised")

        if self.queue.qsize() >= MAX_QUEUE and event not in PRIORITY_EVENTS:
            victim = min([*self.queue.items, item], key=self.score)
            if victim is item:
                return
            self.queue.drop(victim)
        self.queue.put(item)

    def push_internal(self, event: str):
        self.queue.put(Item(event, "", "", time.monotonic(), next(self.order)))

    def score(self, it: Item) -> float:
        if it.forget:
            return 1000
        s = BASE_SCORE.get(it.event, 40) - min(time.monotonic() - it.born, 60) * 0.6
        if "question" in it.tags:
            s += 18
        if "name" in it.tags:
            s += 22
        if "insult" in it.tags or "sorry" in it.tags:
            s += 10
        if "sad_user" in it.tags:
            s += 40
        if it.user:
            s += min(self.engine.bonds.affinity(it.user), 4) * 4
            if it.user not in self.engine.bonds.replied_now:
                s += 12
            if it.user == self.last_replied_user:
                s -= 15
        return s

    def choose(self, items: list[Item]) -> Item:
        return max(items, key=self.score)

    # ---- السمع ----
    def addressed(self, text: str) -> bool:
        for tok in norm(text).split():
            tok = tok.strip("،,.!؟?يا")
            if any(SequenceMatcher(None, tok, w).ratio() >= 0.72 for w in self.wakes if w):
                return True
        return False

    def is_echo(self, text: str) -> bool:
        spoken = norm(self.stage.last_spoken)
        heard = norm(text)
        if not spoken or not heard:
            return False
        if len(heard) > 6 and heard in spoken:
            return True
        return SequenceMatcher(None, heard, spoken).ratio() > 0.62

    def hear(self, text: str, threading_safe: bool = False) -> str:
        """كلام المضيف من الميكروفون. بيرجّع حالة نصية للمراقبة."""
        mode = self.stage.settings["hear_mode"]
        text = " ".join(str(text).split())[:300]
        if mode == "off" or not text:
            return "off" if mode == "off" else "empty"
        now = time.monotonic()
        if self.stage.settings["echo_guard"]:
            if self.stage.state["phase"] == "speaking" or now < self.stage.speaking_until + 1.2:
                return "echo-gate"
            if self.is_echo(text):
                return "echo-similar"
        if is_blocked(text, self.blocked):
            return "blocked"
        self.stage.set(heard=text)
        addressed = self.addressed(text) or now < self.convo_until
        if mode == "wake" and not addressed:
            self.overheard.append(text)
            return "overheard"
        if threading_safe:
            self.stage.call(self.push, "Heard", self.config["host_name"], text)
        else:
            self.push("Heard", self.config["host_name"], text)
        return "accepted"

    # ---- نوم وصحيان ----
    def go_sleep(self):
        if not self.mood.asleep:
            self.push_internal("Sleepy")

    def wake_up(self):
        if self.mood.asleep:
            self.mood.activity()
            self.mood.just_woke = False
            self.stage.set(asleep=False, emo="surprised")

    # ---- الرد ----
    def make_reply(self, item: Item):
        """بيشتغل في ثريد. بيرجّع Reply أو None (تخطي). لو الـ API وقع بنكمل بالمخ المحلي."""
        event, text = item.event, item.text
        user = item.user or (self.config["host_name"] if event == "Heard" else "")
        if event in {"Sleepy", "Crowd"}:
            return parse_reply(local_brain.reply(event, user, text, self.mood))

        extra = []
        if self.mood.just_woke:
            extra.append("(لسه صاحي من النوم حالاً: اتفاجئ بخفة وارتبك قبل ما ترد)")
        if event == "Heard" and self.overheard:
            extra.append("كلام المضيف حواليك قبل كده (مش موجه ليك، للعلم بس): " + " / ".join(self.overheard))
        try:
            return self.memory.handle(
                self.ask, self.prompt, event, user, text,
                mood_text=self.mood.describe(),
                bond_text=self.engine.bonds.label(user) if event != "Idle" else "",
                extra="\n".join(extra),
            )
        except Exception as e:
            log.warning("LLM وقع (%s: %s) — بكمل بالمخ المحلي", type(e).__name__, e)
            reply = parse_reply(local_brain.reply(event, user, text, self.mood))
            self.memory.record(event, user, text, reply, item.forget)
            return reply

    async def step(self):
        item = await self.queue.get(self.choose)
        try:
            await self.handle(item)
        except Exception as e:
            log.error("%s: %s", type(e).__name__, e)
            self.stage.set(phase="idle", comment="", speech="", audio="")
        finally:
            self.queue.task_done()

    async def handle(self, item: Item):
        now = time.monotonic()
        age = now - item.born
        if item.event == "Heard" and age > HEARD_AGE:
            return
        if item.event not in PRIORITY_EVENTS and item.event != "Share" and age > MAX_AGE:
            return
        if item.event == "Idle" and (self.mood.asleep or not self.stage.settings["auto_idle"]):
            return

        if (self.queue.qsize() >= CROWD_AT and now - self.last_crowd > 90
                and item.event in CHAT_EVENTS | {"Join", "Like"}):
            self.last_crowd = now
            await self.speak(Item("Crowd", "", "", now, 0))
        await self.speak(item)

    async def speak(self, item: Item):
        mood = self.mood
        preview = mood.preview(item.event, item.tags)
        comment = ""
        if item.event in CHAT_EVENTS | {"Heard"}:
            comment = item.text
        elif item.event == "Gift":
            comment = item.text
        self.stage.set(phase="reading", user=item.user or "", event=item.event, comment=comment,
                       emo=preview, act="think" if item.event in CHAT_EVENTS else "idle",
                       speech="", audio="", listening=False)

        reply = await asyncio.to_thread(self.make_reply, item)
        if not reply or is_blocked(reply.speech, self.blocked):
            log.info("[تخطي] %s %s", item.event, item.user)
            self.stage.set(phase="idle", comment="", user="", event="", emo=mood.dominant())
            return
        emo = reply.emo or (preview if preview != "thinking" else mood.dominant())
        log.info("[%s] %s → %s/%s | %s", item.event, item.user, reply.form, emo, reply.speech[:60])
        await self.stage.say(reply.form, reply.lang, reply.act, reply.speech, emo=emo,
                             user=item.user, event=item.event, comment=comment)

        mood.just_woke = False
        if item.user:
            self.engine.bonds.replied_now.add(item.user)
            self.last_replied_user = item.user
        if item.event == "Heard":
            self.convo_until = time.monotonic() + CONVO_WINDOW
        if item.event == "Sleepy":
            mood.fall_asleep()
            self.stage.set(asleep=True, emo="sleepy")

    async def say_manual(self, data: dict):
        speech = str(data.get("speech", "")).strip()[:300]
        if not speech or is_blocked(speech, self.blocked):
            return
        form = data.get("form") if data.get("form") in FORMS else "normal"
        act = data.get("act") if data.get("act") in ACTS else "idle"
        emo = data.get("emotion") if data.get("emotion") in EMOTIONS else self.mood.dominant()
        await self.stage.say(form, data.get("lang", "ar-EG"), act, speech, emo=emo, user="control", event="Manual")

    # ---- حلقات الخلفية ----
    async def worker(self):
        while self.running:
            await self.step()

    async def life(self):
        """نبض الحياة: المزاج بيتغير والنعاس بييجي حتى لو محدش بيكلمه."""
        while self.running:
            await asyncio.sleep(1)
            signal = self.mood.tick()
            if signal == "sleep" and self.stage.settings["allow_sleep"] and self.queue.empty():
                self.push_internal("Sleepy")
            self.stage.ambient(self.mood)

    async def idle(self, seconds: float):
        target = seconds * random.uniform(0.75, 1.4)
        while self.running:
            await asyncio.sleep(4)
            if self.mood.asleep or not self.stage.settings["auto_idle"]:
                continue
            if self.queue.empty() and time.monotonic() - self.last_activity > target:
                self.last_activity = time.monotonic()
                target = seconds * random.uniform(0.75, 1.4)
                self.push("Idle")


# ───────────────────────── وضع الاختبار بالكيبورد ─────────────────────────
HELP = """
صيغة: Chat | user | text   أو Join | user |   أو Gift | user | Rose x2   أو Share | user |
أوامر: heard: كلام المضيف | sleep | wake | emo:happy | form:pizza | mood | idle | exit
"""


async def keyboard(bot: Bot):
    print(HELP)
    loop = asyncio.get_running_loop()
    while True:
        fut = loop.create_future()

        def read():
            try:
                line = input("> ")
            except EOFError:
                line = "exit"
            loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(line))

        threading.Thread(target=read, daemon=True).start()
        line = await fut
        low = line.strip().lower()
        if low in {"exit", "quit", "خروج"}:
            return
        if low == "idle":
            bot.push("Idle")
        elif low == "sleep":
            bot.go_sleep()
            await bot.queue.join()
        elif low == "wake":
            bot.wake_up()
        elif low == "mood":
            print(json.dumps(bot.mood.snapshot(), ensure_ascii=False))
        elif low.startswith("heard:"):
            print("→", bot.hear(line.split(":", 1)[1]))
            await bot.queue.join()
        elif low.startswith("form:"):
            bot.stage.set(form=low.split(":", 1)[1].strip(), act="idle")
        elif low.startswith("emo:"):
            bot.stage.override_emo_until = time.monotonic() + 8
            bot.stage.set(emo=low.split(":", 1)[1].strip())
        else:
            parts = [p.strip() for p in line.split("|", 2)] + ["", ""]
            evt = parts[0].title()
            if evt in {"Join", "Chat", "Gift", "Guest", "Idle", "Follow", "Like", "Share"}:
                bot.push(evt, parts[1], parts[2])
                await bot.queue.join()
            else:
                print("صيغة غلط")


# ───────────────────────── تيك توك ─────────────────────────
def field_of(obj, *names):
    for name in names:
        try:
            value = getattr(obj, name, None)
        except Exception:
            continue
        if value is not None:
            return value
    return None


def sender(event) -> str:
    user = field_of(event, "user_info", "from_user", "user")
    return str(field_of(user, "unique_id", "username", "display_id", "nickname", "nick_name") or "")


def make_tiktok(bot: Bot, username: str):
    from TikTokLive import TikTokLiveClient
    from TikTokLive.events import (
        CommentEvent, ConnectEvent, DisconnectEvent, FollowEvent, GiftEvent, JoinEvent, LikeEvent,
    )

    client = TikTokLiveClient(unique_id=username.lstrip("@"))

    @client.on(ConnectEvent)
    async def on_connect(_):
        log.info("✅ متصل: %s", username)

    @client.on(DisconnectEvent)
    async def on_disconnect(_):
        log.warning("انقطع — إعادة محاولة...")

    @client.on(JoinEvent)
    async def on_join(event):
        if name := sender(event):
            bot.push("Join", name)

    @client.on(CommentEvent)
    async def on_comment(event):
        if name := sender(event):
            bot.push("Chat", name, str(field_of(event, "comment", "content") or ""))

    @client.on(GiftEvent)
    async def on_gift(event):
        if getattr(event, "streaking", False):
            return
        if name := sender(event):
            gift = field_of(field_of(event, "gift", "m_gift"), "name") or "هدية"
            count = getattr(event, "repeat_count", 1) or 1
            bot.push("Gift", name, f"{gift} x{count}")

    @client.on(FollowEvent)
    async def on_follow(event):
        if name := sender(event):
            bot.push("Follow", name)

    @client.on(LikeEvent)
    async def on_like(event):
        if name := sender(event):
            total = getattr(event, "total_likes", 0) or 0
            if total and total % 40 == 0:
                bot.push("Like", name, f"{total} likes")

    try:  # مش موجود في كل إصدارات المكتبة
        from TikTokLive.events import ShareEvent

        @client.on(ShareEvent)
        async def on_share(event):
            if name := sender(event):
                bot.push("Share", name)
    except ImportError:
        pass

    return client


# ───────────────────────── التشغيل ─────────────────────────
DEMO_SCRIPT = [
    ("Join", "ahmed_99", ""),
    ("Chat", "sara", "ازيك يا شفاطة"),
    ("Chat", "omar", "انت رخم"),
    ("Chat", "omar", "سوري كنت بهزر"),
    ("Chat", "lina", "انت جميل أوي"),
    ("Gift", "karim", "Rose x5"),
    ("Follow", "mido", ""),
    ("Chat", "john", "what's your name?"),
    ("Like", "nour", "80 likes"),
]


async def run(args, config, ask, memory: Memory, engine: Engine):
    stage = Stage(config)
    stage.loop = asyncio.get_running_loop()
    stage.lock = asyncio.Lock()
    stage.serve(config["host"], config["port"])
    log.info("Overlay  → http://127.0.0.1:%s", config["port"])
    log.info("Control  → http://127.0.0.1:%s/control", config["port"])
    log.info("Ears     → http://127.0.0.1:%s/ears   (افتحها في Chrome عشان شفاطة يسمعك)", config["port"])

    bot = Bot(ask, memory, stage, load_blocked(), config, engine)
    if args.demo:
        stage.settings["voice_on"] = False
    tasks = [asyncio.create_task(bot.worker()), asyncio.create_task(bot.life())]

    try:
        if args.demo:
            await asyncio.sleep(args.wait)
            for item in DEMO_SCRIPT:
                bot.push(*item)
                await bot.queue.join()
            await asyncio.sleep(2)
        elif args.test:
            await keyboard(bot)
        else:
            tasks.append(asyncio.create_task(bot.idle(config["idle_seconds"])))
            client = make_tiktok(bot, config["tiktok_username"])
            while True:
                try:
                    await client.connect()
                    await bot.queue.join()
                except Exception as e:
                    log.error("اتصال: %s — انتظار %ss", e, config["reconnect_delay"])
                    await asyncio.sleep(config["reconnect_delay"])
    finally:
        bot.running = False
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass


def main():
    parser = argparse.ArgumentParser(description="شفاطة v4")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true")
    mode.add_argument("--test", action="store_true")
    parser.add_argument("--wait", type=float, default=5)
    args = parser.parse_args()

    config = load_config()
    folder = ROOT / ("data_demo" if args.demo else "data_test" if args.test else "data")
    folder.mkdir(exist_ok=True)
    memory = Memory(folder)
    engine = Engine(memory, config)
    ask = local_brain.make_demo_llm(engine) if args.demo else make_llm(config)

    log.info("شفاطة v4 | %s", "demo" if args.demo else config.get("model"))
    try:
        asyncio.run(run(args, config, ask, memory, engine))
    except KeyboardInterrupt:
        log.info("إيقاف...")
    finally:
        log.info("تلخيص الذاكرة...")
        try:
            memory.end_live(ask)
            engine.bonds.end_live()
            memory.save_bonds()
            log.info("تم ✓")
        except Exception as e:
            log.warning("تلخيص فشل: %s", e)


if __name__ == "__main__":
    main()
