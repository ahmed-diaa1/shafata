"""محرك مشاعر شفاطة — مزاج بيتغير مع الوقت والأحداث + علاقة مع كل واحد من الجمهور.

من غير أي مكتبات خارجية. الفكرة:
  • Mood     : ستة مقاييس (فرحة، طاقة، ضيق، كسوف، حزن، زهق) بتتأثر بالأحداث وبترجع لطبيعتها مع الوقت.
  • Bonds    : درجة قرب لكل يوزر (بتنزل لما حد يرخم، وبترجع لما يعتذر، ومبتتحولش لعداوة أبداً).
  • classify : فهم سريع لنوع الكومنت (سلام/مدح/رخامة/اعتذار/سؤال/ضحك/نداء).
  • prosody  : نبرة الصوت حسب الشعور (أسرع وأعلى لما متحمس، أبطأ وأوطى لما حزين).
"""
from __future__ import annotations

import math
import random
import re
import time
from datetime import datetime
from typing import Any

EMOTIONS = (
    "neutral", "happy", "excited", "laughing", "love", "shy", "surprised",
    "smug", "thinking", "annoyed", "sad", "sleepy", "bored",
)

# ───────────────────────── تطبيع النص العربي ─────────────────────────
_TASHKEEL = re.compile(r"[\u064B-\u065F\u0670\u0640]")


def norm(text: str) -> str:
    text = _TASHKEEL.sub("", str(text).lower())
    text = re.sub("[أإآٱ]", "ا", text)
    text = text.replace("ى", "ي").replace("ة", "ه")
    text = re.sub(r"(.)\1{2,}", r"\1\1", text)  # هههههه → هه ، تحفففة → تحففة
    return text


def _any(words: str, text: str) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text) for w in words.split())


# ───────────────────────── فهم الكومنتات ─────────────────────────
GREET = "هاي ازيك اهلا اهلين مرحبا صباح مساء هلا سلام السلام hi hello hey yo morning evening"
PRAISE = ("جميل حلو جامد تحفه عسل جدع روعه ممتاز برنس نجم ظريف لطيف عظيم خطير يجنن "
          "ضحكتني بحبك بحبه love awesome cool funny best great amazing nice cute genius legend goat lovely")
INSULT = ("رخم بايخ غبي ممل سخيف فاشل زهقتني زهقت اسكت تافه مقرف boring stupid trash cringe "
          "annoying dumb lame useless ugly")
SORRY = "سوري اسف اسفه معلش اعتذر عذرا sorry apologies my bad"
SADUSER = "زعلان حزين تعبان مخنوق مكتئب وحيد depressed sad lonely"
QUESTION_WORDS = "ازاي ليه ايه مين فين امتي كام هل what why how who where when which"
NAME = "شفاطه الشفاطه شفاطة shafata"
_NEG_PRAISE = re.compile(r"(?<!\w)(?:مش|مو|ما|not|isn't|aint)\s+\w*\s*(?:حلو|جميل|جامد|تحفه|ظريف|لطيف|good|nice|funny|cool)")


def classify(text: str) -> set[str]:
    """رجّع مجموعة وسوم: greet praise insult sorry question laugh name sad_user love"""
    raw = str(text)
    t = norm(raw)
    tags: set[str] = set()
    if not t.strip():
        return tags
    if _any(NAME, t) or "شفاط" in t:
        tags.add("name")
    if _any(GREET, t):
        tags.add("greet")
    neg = bool(_NEG_PRAISE.search(t))
    if _any(INSULT, t) or neg:
        tags.add("insult")
    if _any(PRAISE, t) and not neg:
        tags.add("praise")
    if _any("بحبك بموت فيك love you", t) or "❤" in raw or "😍" in raw:
        tags.add("love")
    if _any(SORRY, t):
        tags.add("sorry")
    if re.search(r"(?<!\w)هه+(?!\w)", t) or _any("lol haha lmao", t) or any(e in raw for e in "😂🤣😹"):
        tags.add("laugh")
    if _any(SADUSER, t):
        tags.add("sad_user")
    if "?" in raw or "؟" in raw or _any(QUESTION_WORDS, t):
        tags.add("question")
    # لو اتقال اعتذار فمفيش رخامة (مثلاً "سوري كنت بهزر وبقول رخم")
    if "sorry" in tags and "insult" in tags:
        tags.discard("insult")
    return tags


def is_arabic(text: str) -> bool:
    letters = [c for c in str(text) if c.isalpha()]
    if not letters:
        return True
    return sum("\u0600" <= c <= "\u06ff" for c in letters) >= len(letters) / 2


# ───────────────────────── المزاج ─────────────────────────
BASE_JOY = 0.25


def _lerp_to(value: float, target: float, dt: float, tau: float) -> float:
    return value + (target - value) * (1 - math.exp(-dt / max(tau, 1e-6)))


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def energy_target(hour: int) -> float:
    if 2 <= hour < 6:
        return 0.35
    if 6 <= hour < 10:
        return 0.6
    if 10 <= hour < 22:
        return 0.78
    return 0.58


class Mood:
    """حالة شفاطة النفسية. tick() بيتنادى كل ثانية."""

    def __init__(self, sleep_after: float = 240.0, allow_sleep: bool = True):
        now = time.monotonic()
        self.joy = BASE_JOY
        self.energy = 0.75
        self.annoyed = 0.0
        self.shy = 0.0
        self.sad = 0.0
        self.bored = 0.0
        self.asleep = False
        self.sleep_after = sleep_after
        self.allow_sleep = allow_sleep
        self.last_event = now
        self.last_tick = now
        self.sleep_announced = False
        self.just_woke = False

    # ---- تأثير الأحداث ----
    def poke(self, joy=0.0, energy=0.0, annoyed=0.0, shy=0.0, sad=0.0, bored=0.0):
        self.joy = _clip(self.joy + joy, -1, 1)
        self.energy = _clip(self.energy + energy)
        self.annoyed = _clip(self.annoyed + annoyed)
        self.shy = _clip(self.shy + shy)
        self.sad = _clip(self.sad + sad)
        self.bored = _clip(self.bored + bored)

    def activity(self):
        """أي نشاط حقيقي من الجمهور: بيصحّيه ويقلل الزهق."""
        self.last_event = time.monotonic()
        self.sleep_announced = False
        woke = self.asleep
        if woke:
            self.asleep = False
            self.just_woke = True
            self.energy = max(self.energy, 0.5)
        self.bored = _clip(self.bored - 0.3)
        return woke

    def apply(self, event: str, tags: set[str] | None = None, count: int = 1) -> bool:
        """طبّق تأثير حدث. بيرجّع True لو ده صحّاه من النوم."""
        tags = tags or set()
        woke = False
        if event != "Idle":
            woke = self.activity()
        if event == "Gift":
            self.poke(joy=0.3 + min(count, 10) * 0.03, energy=0.2, shy=0.25, sad=-0.5, annoyed=-0.3)
        elif event == "Follow":
            self.poke(joy=0.25, energy=0.1, shy=0.25, sad=-0.2)
        elif event == "Share":
            self.poke(joy=0.2, shy=0.15)
        elif event == "Join":
            self.poke(joy=0.05, energy=0.05)
        elif event == "Like":
            self.poke(joy=0.05)
        elif event == "Heard":
            self.poke(joy=0.05, bored=-0.2)
        elif event in {"Chat", "Guest"}:
            if "insult" in tags:
                self.poke(annoyed=0.4, sad=0.12, joy=-0.12)
            if "sorry" in tags:
                self.poke(annoyed=-0.5, sad=-0.2, joy=0.1)
            if "praise" in tags:
                self.poke(joy=0.15, shy=0.3)
            if "love" in tags:
                self.poke(joy=0.2, shy=0.4)
            if "laugh" in tags:
                self.poke(joy=0.1, energy=0.05)
            if "greet" in tags:
                self.poke(joy=0.06)
            if "sad_user" in tags:
                self.poke(joy=-0.05, sad=0.15)  # بيتأثر بحنية
            if not tags:
                self.poke(joy=0.02)
        elif event == "Idle":
            self.poke(bored=0.05)
        return woke

    # ---- الزمن ----
    def tick(self, now: float | None = None, hour: int | None = None) -> str | None:
        """بيرجّع "sleep" لو وصل لحد النعاس الكامل ولسه مأعلنش، وإلا None."""
        now = now if now is not None else time.monotonic()
        dt = max(0.0, min(now - self.last_tick, 5.0))
        self.last_tick = now
        hour = datetime.now().hour if hour is None else hour

        self.joy = _lerp_to(self.joy, BASE_JOY, dt, 90)
        self.annoyed = _lerp_to(self.annoyed, 0.0, dt, 45)
        self.shy = _lerp_to(self.shy, 0.0, dt, 18)
        self.sad = _lerp_to(self.sad, 0.0, dt, 120)

        idle = now - self.last_event
        if self.asleep:
            self.energy = _clip(self.energy + dt * 0.002)
            self.bored = _lerp_to(self.bored, 0.6, dt, 60)
            return None
        if idle > 30:
            self.bored = _clip(self.bored + dt / 170)
        else:
            self.bored = _lerp_to(self.bored, 0.0, dt, 40)
        self.energy = _lerp_to(self.energy, energy_target(hour), dt, 300)
        self.energy = _clip(self.energy - dt * 0.0012 * self.bored)

        if (self.allow_sleep and not self.sleep_announced and idle > self.sleep_after
                and self.bored > 0.9 and self.energy < 0.55):
            self.sleep_announced = True
            return "sleep"
        return None

    def fall_asleep(self):
        self.asleep = True
        self.sleep_announced = True

    # ---- الشعور الظاهر ----
    def dominant(self) -> str:
        if self.asleep:
            return "sleepy"
        if self.annoyed > 0.5:
            return "annoyed"
        if self.sad > 0.45:
            return "sad"
        if self.shy > 0.5:
            return "shy"
        if self.bored > 0.85 and self.energy < 0.5:
            return "sleepy"
        if self.joy > 0.75 and self.energy > 0.6:
            return "excited"
        if self.joy > 0.5:
            return "happy"
        if self.bored > 0.7:
            return "bored"
        return "neutral"

    def snapshot(self) -> dict[str, Any]:
        return {
            "joy": round(self.joy, 2), "energy": round(self.energy, 2),
            "annoyed": round(self.annoyed, 2), "shy": round(self.shy, 2),
            "sad": round(self.sad, 2), "bored": round(self.bored, 2),
            "asleep": self.asleep, "emotion": self.dominant(),
        }

    def describe(self, hour: int | None = None) -> str:
        hour = datetime.now().hour if hour is None else hour
        parts = []
        if self.asleep:
            parts.append("لسه صاحي من النوم حالاً ومش متظبط")
        if self.joy > 0.65:
            parts.append("مبسوط جداً")
        elif self.joy > 0.4:
            parts.append("مبسوط")
        elif self.joy < -0.1:
            parts.append("مضايق شوية")
        if self.energy > 0.85:
            parts.append("طاقتك عالية")
        elif self.energy < 0.4:
            parts.append("نعسان وطاقتك واطية")
        if self.annoyed > 0.3:
            parts.append("متضايق من كلام حد (على سبيل الهزار، وبتسامح بسرعة لو اعتذر)")
        if self.shy > 0.3:
            parts.append("متكسف ومتلخبط")
        if self.sad > 0.3:
            parts.append("زعلان شوية")
        if self.bored > 0.55:
            parts.append("زهقان من الهدوء")
        if not parts:
            parts.append("رايق وعادي")
        when = ("بعد منتصف الليل" if hour < 5 else "الصبح" if hour < 12
                else "العصر" if hour < 17 else "المغرب" if hour < 20 else "الليل")
        return (f"مزاجك دلوقتي: {'، '.join(parts)}. الوقت عندك {when}. "
                f"الشعور الغالب: {self.dominant()}.")

    def preview(self, event: str, tags: set[str]) -> str:
        """رد الفعل الفوري على الوش قبل ما الرد يجهز."""
        if event == "Gift":
            return "excited"
        if event == "Follow":
            return "love"
        if event == "Heard":
            return "thinking"
        if "insult" in tags:
            return "annoyed"
        if "love" in tags or "praise" in tags:
            return "shy"
        if "sorry" in tags:
            return "happy"
        if "laugh" in tags:
            return "laughing"
        if "sad_user" in tags:
            return "sad"
        if "question" in tags:
            return "thinking"
        if event == "Join" and self.asleep:
            return "surprised"
        return self.dominant() if self.dominant() != "neutral" else "thinking"


# ───────────────────────── العلاقات ─────────────────────────
class Bonds:
    """درجة القرب مع كل يوزر. بتتخزن في memory.data["bonds"].
    القاعدة: شفاطة مبيشيلش جميلة ولا حقد — السالب بيتصفّر مع نهاية اللايف."""

    def __init__(self, store: dict):
        self.store = store
        self.seen_now: set[str] = set()
        self.replied_now: set[str] = set()

    def get(self, user: str) -> dict:
        return self.store.get(user, {"aff": 0.0, "visits": 0})

    def touch(self, user: str):
        if not user or user in self.seen_now:
            return
        self.seen_now.add(user)
        b = self.store.setdefault(user, {"aff": 0.0, "visits": 0})
        b["visits"] = b.get("visits", 0) + 1

    def adjust(self, user: str, delta: float):
        if not user:
            return
        b = self.store.setdefault(user, {"aff": 0.0, "visits": 0})
        b["aff"] = round(max(-3.0, min(10.0, b.get("aff", 0.0) + delta)), 2)

    def affinity(self, user: str) -> float:
        return self.get(user).get("aff", 0.0)

    def label(self, user: str) -> str:
        b = self.get(user)
        aff, visits = b.get("aff", 0.0), b.get("visits", 0)
        if aff <= -1:
            return "متضايق منه شوية دلوقتي (هزار بس، وبيسامح لو اعتذر)"
        if visits <= 1 and aff < 2:
            return "وش جديد أو لسه معرفوش كويس"
        if aff >= 6:
            return f"صاحبك الغالي، شفته في {visits} لايف"
        if aff >= 3:
            return f"صاحبك، بيزورك كتير ({visits} لايفات)"
        return f"شفته قبل كده ({visits} لايفات)"

    def end_live(self):
        """نهاية اللايف: التسامح الكامل + نسيان اللي مالوش لازمة."""
        for user, b in list(self.store.items()):
            if b.get("aff", 0) < 0:
                b["aff"] = 0.0
            else:
                b["aff"] = round(b["aff"] * 0.9, 2)
        if len(self.store) > 300:
            keep = sorted(self.store.items(), key=lambda kv: (kv[1].get("aff", 0), kv[1].get("visits", 0)), reverse=True)[:300]
            self.store.clear()
            self.store.update(dict(keep))
        self.seen_now.clear()
        self.replied_now.clear()

    def react(self, user: str, event: str, tags: set[str], count: int = 1):
        self.touch(user)
        if event == "Gift":
            self.adjust(user, 2 + min(count, 5) * 0.2)
        elif event == "Follow":
            self.adjust(user, 1.0)
        elif event == "Share":
            self.adjust(user, 0.6)
        elif event in {"Chat", "Guest"}:
            if "insult" in tags:
                self.adjust(user, -1.0)
            if "sorry" in tags:
                self.adjust(user, 1.2)
            if "praise" in tags or "love" in tags:
                self.adjust(user, 0.5)
            self.adjust(user, 0.05)


# ───────────────────────── نبرة الصوت ─────────────────────────
# (rate %, pitch Hz, volume %)
PROSODY = {
    "neutral": (0, 0, 0),
    "happy": (6, 6, 0),
    "excited": (16, 10, 8),
    "laughing": (10, 8, 4),
    "love": (-6, 4, -2),
    "shy": (-8, 6, -8),
    "surprised": (8, 14, 6),
    "smug": (-6, -2, 0),
    "thinking": (-10, -2, -6),
    "annoyed": (8, -6, 6),
    "sad": (-16, -8, -10),
    "sleepy": (-22, -10, -14),
    "bored": (-14, -6, -8),
}
# كل شكل ليه صوت: القطة أرفع، الروبوت أتخن، البالون زي الهيليوم
FORM_VOICE = {
    "normal": (0, 0), "pizza": (-2, -4), "cat": (4, 24), "robot": (-6, -12),
    "balloon": (6, 16), "teapot": (4, 4),
}


def _num(s: str) -> int:
    m = re.search(r"[-+]?\d+", str(s))
    return int(m.group()) if m else 0


def voice_params(emotion: str, form: str, rate: str, pitch: str, expressive: bool = True) -> dict[str, str]:
    r, p, v = PROSODY.get(emotion, (0, 0, 0)) if expressive else (0, 0, 0)
    fr, fp = FORM_VOICE.get(form, (0, 0)) if expressive else (0, 0)
    rate_v = max(-50, min(50, _num(rate) + r + fr))
    pitch_v = max(-50, min(50, _num(pitch) + p + fp))
    vol_v = max(-50, min(50, v))
    return {"rate": f"{rate_v:+d}%", "pitch": f"{pitch_v:+d}Hz", "volume": f"{vol_v:+d}%"}


def humanize(speech: str, emotion: str) -> str:
    """لمسات صغيرة على النص عشان الـ TTS يوقف ويتنفس زي البني آدم."""
    s = " ".join(speech.split())
    s = s.replace("...", "، ،").replace("…", "، ،")
    if emotion in {"sad", "sleepy", "bored"}:
        s = re.sub(r"\s*[!]+", "،", s)
    if emotion == "thinking" and not s.startswith(("امم", "همم")):
        s = "امم، " + s
    return s


def pick_not_recent(options: list[str], recent: list[str], k: int = 6) -> str:
    fresh = [o for o in options if o not in recent[-k:]]
    choice = random.choice(fresh or options)
    recent.append(choice)
    del recent[:-30]
    return choice
