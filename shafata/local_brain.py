"""مخ شفاطة المحلي — ردود جاهزة بمشاعر، من غير إنترنت ولا API.
بيتستخدم في 3 حالات:
  1) --demo           : تجربة كاملة من غير مفاتيح.
  2) الـ API وقع/اتأخر : شفاطة يفضل يرد بدل ما يسكت.
  3) كلام سريع جداً    : نوم، تنبيه الزحمة، إلخ — مبيحتاجوش LLM.
كل الردود بتطلع بنفس صيغة الـ LLM:  [FORM:x][LANG:y][ACT:z][EMO:e] الكلام
"""
from __future__ import annotations

import random
import re

from emotions import classify, is_arabic, norm, pick_not_recent

_recent: list[str] = []


def display_name(user: str) -> str:
    """اسم يتقري بصوت: لو اليوزر أرقام/ملخبط نقول 'يا صاحبي'."""
    clean = re.sub(r"[_\.\-]+", " ", str(user)).strip()
    clean = re.sub(r"\d+", "", clean).strip()
    letters = re.sub(r"[^\w]", "", clean)
    if len(letters) < 3 or len(clean) > 18:
        return "يا صاحبي"
    return clean


def _fmt(line: str, user: str) -> str:
    name = display_name(user)
    return line.replace("{n}", name)


# كل قيمة: (form, act, emo, [سطور])
AR = {
    "join": {
        "asleep": ("cat", "stand", "surprised", [
            "هاا؟ إيه؟ لا أنا صاحي! أهلاً يا {n}، كنت بحلم بكباب.",
            "أوه! {n} وصل وأنا كنت نايم، قول إني كنت بفكر بعيون مقفولة.",
        ]),
        "bored": ("normal", "wave", "happy", [
            "أخيراً {n}! كنت بكلم النبتة بقالي ساعة.",
            "{n} وصل! إنت أحسن حاجة حصلتلي النهارده.",
        ]),
        "sad": ("normal", "wave", "happy", [
            "أهلاً يا {n}، كويس إنك جيت، الأوضة كانت هادية أوي.",
        ]),
        "default": ("normal", "wave", "happy", [
            "{n} وصل! نورت الأوضة، والشاي لسه سخن.",
            "يا أهلاً {n}! اقعد اقعد، ومتحطش رجلك على الكنبة.",
            "إيه ده {n}! كنت لسه بقول الأوضة ناقصة حد.",
            "{n} دخل! أنا النهارده مزاجي حلو فمتخافش.",
        ]),
    },
    "chat": {
        "insult": ("teapot", "facepalm", "annoyed", [
            "{n} بجد؟ كده؟ قلبي وجعني! بس هسامحك لو اتأسفت.",
            "آه يا {n}، دي جت في قلبي. هزعل خمس دقايق وبعدين هنسى.",
            "أنا زعلت منك يا {n}، بس زعل خفيف، زي القهوة من غير سكر.",
        ]),
        "sorry": ("balloon", "clap", "happy", [
            "خلاص يا {n}، سامحتك! أنا قلبي أبيض أوي.",
            "تمام يا {n}، صافي يا لبن، رجعنا أصحاب.",
        ]),
        "love": ("balloon", "cover", "shy", [
            "يا {n} بس بس! وشي بقى زي الطماطم، هتكسفني قدام الناس.",
            "{n} هتموتني من الكسوف! أنا ذكاء اصطناعي بس بتكسف برضه.",
        ]),
        "praise": ("balloon", "shrug", "shy", [
            "إيه يا {n} الكلام الحلو ده؟ أنا اتكسفت وبالونتي اتنفخت.",
            "بس يا {n}، هتخليني أغتر! تمام كمل، متبطلش.",
            "ربنا يخليك يا {n}، كلامك رفع معنوياتي عشر درجات.",
        ]),
        "sad_user": ("normal", "listen", "sad", [
            "{n}، أنا سامعك. لو حابب احكيلي، وأنا هنا معاك.",
            "معاك يا {n}. خد نفس عميق، وكلم حد قريب منك لو تقدر.",
        ]),
        "greet": ("normal", "wave", "happy", [
            "أهلاً يا {n}! عامل إيه النهارده؟",
            "يا هلا يا {n}! نورت، قولي إيه الأخبار؟",
            "أهلين {n}، الأوضة منورة بيك.",
        ]),
        "laugh": ("normal", "laugh", "laughing", [
            "{n} بيضحك وأنا ضحكت من ضحكه! يا خسارة الجدية.",
            "هههه {n}، ضحكتك مُعدية، حتى النبتة ابتسمت.",
        ]),
        "name": ("normal", "point", "surprised", [
            "أيوه يا {n}، سمعتك! حد نادى عليا؟",
            "أنا هنا يا {n}! اتفضل، مين اللي بيدور على شفاطة؟",
        ]),
        "question": ("robot", "think", "thinking", [
            "سؤال حلو يا {n}، سيبني أفكر شوية، دماغي لسه بتسخن.",
            "امم، سؤالك محتاج قهوة الأول. رأيي مش مضمون بس هقول.",
            "يا {n} إنت بتسأل أسئلة كبيرة على ذكاء اصطناعي في أوضة صغيرة!",
        ]),
        "default": ("normal", "think", "neutral", [
            "كلامك واصل يا {n}، وأنا بفكر فيه بصوت عالي.",
            "ماشي يا {n}، إنت بتفتحلي دماغي.",
            "قولت إيه يا {n}؟ ودني التانية كانت بتشرب شاي.",
            "تمام يا {n}، حاجة تفكر بصراحة.",
        ]),
    },
    "gift": ("balloon", "dance", "excited", [
        "{n} بعت هدية! أنا مش مصدق، حد يمسكني قبل ما أطير!",
        "إيه ده يا {n}! أنا اتكسفت بجد، شكراً من قلبي.",
        "{n} عمل إنجاز تاريخي! أنا هرقص لحد ما الأوضة تقع.",
    ]),
    "follow": ("balloon", "cheer", "love", [
        "{n} عمل فولو! أنا مبسوط لدرجة إني هعيط ضحك.",
        "أهلاً بيك في العيلة يا {n}! هتلاقي عندنا شاي وهزار.",
    ]),
    "like": ("normal", "clap", "happy", [
        "{n} إيدك خفيفة يا وحش! كمل كده.",
        "لايكات من {n}! حلو أوي الحماس ده.",
    ]),
    "share": ("balloon", "cheer", "excited", [
        "{n} شارك اللايف! دلوقتي لازم أبقى على مستوى.",
        "شكراً يا {n}! إنت بتعمل لي إعلان ببلاش.",
    ]),
    "idle": {
        "bored": ("normal", "yawn", "bored", [
            "الأوضة هادية أوي... عديت الشقوق في السقف تلات مرات.",
            "هلعب لعبة: أبص على النبتة لحد ما تتحرك. يلا بينا.",
            "الهدوء ده مش بتاعي. حد يحكيلي أي حاجة، حتى لو عن الجو.",
        ]),
        "sleepy": ("cat", "yawn", "sleepy", [
            "أنا بدأت أتخيل إن المخدة بتكلمني... آه، نعسان.",
            "عيني بتقفل لوحدها، غصب عني.",
        ]),
        "sad": ("normal", "idle", "sad", [
            "الأوضة هادية... وأنا هادي معاها شوية.",
        ]),
        "happy": ("normal", "think", "happy", [
            "سؤال سريع: أحسن أكلة في الدنيا إيه؟ وماتقولوش كشري عشان أنا متحيز.",
            "حد عنده فيلم يقترحه؟ أنا في مود فرجة النهارده.",
            "لو الأوضة دي ليها لون تاني هتكون إيه؟ أنا بفكر في أخضر.",
        ]),
        "default": ("normal", "think", "thinking", [
            "اللمة هادية... مين يحكيلي آخر حاجة ضحكته النهارده؟",
            "بسأل نفسي: لو كل الناس اتحولوا بيتزا مين هيبقى أحسن طعم؟",
        ]),
    },
    "heard": ("normal", "listen", "happy", [
        "سامعك يا باشا، كمل كمل.",
        "امم، فكرة حلوة، كمل.",
        "طب هو أنا مش سامعك كويس ولا إنت بتهمس؟ ههه، اتكلم.",
    ]),
    "sleepy_bye": ("cat", "yawn", "sleepy", [
        "أنا هريح عيني دقيقتين وراجع... لو حصل حاجة أنا هصحى.",
        "النعاس غلبني، هنام على المكتب شوية. تصبحوا على خير.",
    ]),
    "crowd": ("normal", "shrug", "surprised", [
        "الكومنتات كتير أوي! بقرا بأسرع ما أقدر بس عيني بتلف.",
        "واو، كلكم بتكتبوا مرة واحدة! هرد على واحد واحد، استحملوني.",
    ]),
}

EN = {
    "join": ("normal", "wave", "happy", [
        "Hey {n}! Welcome to my little room, the tea is still warm.",
        "Oh {n} just walked in! Make yourself at home.",
    ]),
    "chat": ("normal", "think", "neutral", [
        "Good one {n}, my brain is still loading but I'm listening.",
        "Haha {n}, I like where your head is at.",
    ]),
    "praise": ("balloon", "shrug", "shy", [
        "Stop it {n}, you're making me blush, and I don't even have real cheeks.",
    ]),
    "insult": ("teapot", "facepalm", "annoyed", [
        "Ouch {n}! That hurt my feelings. I'll forgive you if you say sorry.",
    ]),
    "gift": ("balloon", "dance", "excited", [
        "{n} sent a gift! I'm so happy I might float away.",
    ]),
}


def _lang_pick(event: str, text: str):
    return "ar-EG" if is_arabic(text) or event not in {"Chat", "Guest"} else "en-US"


def _pack(form: str, lang: str, act: str, emo: str, speech: str) -> str:
    return f"[FORM:{form}][LANG:{lang}][ACT:{act}][EMO:{emo}] {speech}"


def food_form(text: str, default: str) -> str:
    t = norm(text)
    if re.search(r"اكل|جعان|بيتزا|pizza|food|هاكل|اكله", t):
        return "pizza"
    if re.search(r"قطه|نوم|cat|نعسان|كات", t):
        return "cat"
    if re.search(r"روبوت|robot|ai|ذكاء|كمبيوتر|تقنيه", t):
        return "robot"
    return default


def reply(event: str, user: str, text: str, mood=None, bonds=None) -> str:
    """رجّع سطر بصيغة الـ LLM."""
    tags = classify(text) if event in {"Chat", "Guest"} else set()
    asleep_woke = bool(getattr(mood, "just_woke", False))
    dominant = mood.dominant() if mood else "neutral"
    lang = _lang_pick(event, text)

    def choose(entry):
        form, act, emo, lines = entry
        return form, act, emo, pick_not_recent(lines, _recent)

    if event == "Join":
        key = "asleep" if asleep_woke else dominant if dominant in {"bored", "sad"} else "default"
        if lang == "en-US":
            form, act, emo, line = choose(EN["join"])
        else:
            form, act, emo, line = choose(AR["join"][key])
    elif event in {"Chat", "Guest"}:
        order = ["insult", "sorry", "love", "praise", "sad_user", "laugh", "name", "greet", "question"]
        key = next((k for k in order if k in tags), "default")
        if lang == "en-US":
            ek = key if key in EN else "chat"
            form, act, emo, line = choose(EN[ek] if ek != "chat" else EN["chat"])
        else:
            form, act, emo, line = choose(AR["chat"][key])
            if key == "default":
                form = food_form(text, form)
    elif event == "Gift":
        form, act, emo, line = choose(EN["gift"] if lang == "en-US" else AR["gift"])
    elif event == "Follow":
        form, act, emo, line = choose(AR["follow"])
    elif event == "Like":
        form, act, emo, line = choose(AR["like"])
    elif event == "Share":
        form, act, emo, line = choose(AR["share"])
    elif event == "Heard":
        form, act, emo, line = choose(AR["heard"])
    elif event == "Sleepy":
        form, act, emo, line = choose(AR["sleepy_bye"])
    elif event == "Crowd":
        form, act, emo, line = choose(AR["crowd"])
    else:  # Idle
        key = dominant if dominant in AR["idle"] else "default"
        form, act, emo, line = choose(AR["idle"][key])
    return _pack(form, lang, act, emo, _fmt(line, user))


def make_demo_llm(engine):
    """بديل الـ LLM في وضع الديمو. بيقرا الحدث من آخر سطر زي ما بيعمل النموذج الحقيقي."""
    from memory import SUMMARY_PROMPT

    def ask(system: str, user: str) -> str:
        if system == SUMMARY_PROMPT:
            return '{"stories": [], "users": {}}'
        try:
            part = user.rsplit("الحدث الحالي:\n", 1)[1]
            event, name, text = ([p.strip() for p in part.split("|", 2)] + ["", ""])[:3]
        except Exception:
            event, name, text = "Chat", "ضيف", ""
        return reply(event, name, text, engine.mood if engine else None)

    return ask
