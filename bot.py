#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""بوت «أحسن الهدي» — بحث أحاديث بالعربية لقناة أحسن الحديث.

المصدر الأساسي: قاعدة hadith-json المفتوحة (بيانات sunnah.com) تُنزَّل محليًا
عند أول تشغيل وتُحفظ في data/، فلا يتوقف البوت إذا تعذّر مصدر خارجي.
بحث الدرر السنية dorar.net محاولة اختيارية أولًا، وإن تعذّرت (حجب/انقطاع)
يكمل البوت من القاعدة المحلية دون تعطيل.
التوكن من متغير البيئة TELEGRAM_BOT_TOKEN.
البحث الصوتي اختياري عبر Gemini المجاني (gemini-transcribe-1): مفتاحه من
متغير البيئة GEMINI_API_KEY، وGroq Whisper احتياطي إن وُجد GROQ_API_KEY.
إن غاب المفتاحان يعمل البحث الكتابي وحده دون تعطيل.
"""
import base64
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
CACHE_FILE = BASE / "cache.json"
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = "gemini-transcribe-1"
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
GROQ_MODEL = "whisper-large-v3-turbo"
MAX_VOICE_SECONDS = 120  # دقيقتان كحد أقصى للرسالة الصوتية
MAX_VOICE_BYTES = 20 * 1024 * 1024  # حد تنزيل ملفات البوت في تيليغرام
VOICE_PROMPT = (
    "حديث نبوي شريف بالعربية الفصحى. مصطلحات: قال رسول الله صلى الله عليه وسلم، "
    "صحيح البخاري، صحيح مسلم، سنن أبي داود، جامع الترمذي، سنن النسائي، "
    "سنن ابن ماجه، موطأ مالك، مسند أحمد، سنن الدارمي، حدثنا، أخبرنا، عن أبي هريرة، "
    "عن عائشة رضي الله عنها، إنما الأعمال بالنيات، الطهور شطر الإيمان."
)

BOOKS = {
    "bukhari": "صحيح البخاري",
    "muslim": "صحيح مسلم",
    "abudawud": "سنن أبي داود",
    "tirmidhi": "جامع الترمذي",
    "nasai": "سنن النسائي",
    "ibnmajah": "سنن ابن ماجه",
    "malik": "موطأ مالك",
    "ahmed": "مسند أحمد",
    "darimi": "سنن الدارمي",
}
RAW = "https://raw.githubusercontent.com/AhmedBaset/hadith-json/main/db/by_book/the_9_books/{}.json"

DIACRITICS = re.compile(r"[\u064b-\u0652\u0670\u0640]")


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFC", s or "")
    s = DIACRITICS.sub("", s)
    s = re.sub(r"[إأآا]", "ا", s)
    s = s.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def ensure_data():
    DATA.mkdir(exist_ok=True)
    for slug in BOOKS:
        f = DATA / f"{slug}.json"
        if f.exists() and f.stat().st_size > 10000:
            continue
        print(f"تنزيل {BOOKS[slug]} ...", flush=True)
        req = urllib.request.Request(RAW.format(slug), headers={"User-Agent": "ahsan-alhadi-bot"})
        with urllib.request.urlopen(req, timeout=120) as r, open(f, "wb") as out:
            out.write(r.read())


HADITHS = []  # {book, slug, num, arabic, norm}


def load():
    ensure_data()
    for slug, name in BOOKS.items():
        d = json.loads((DATA / f"{slug}.json").read_text(encoding="utf-8"))
        for h in d.get("hadiths", []):
            ar = (h.get("arabic") or "").strip()
            if not ar:
                continue
            HADITHS.append({
                "book": name, "slug": slug, "num": h.get("idInBook"),
                "arabic": ar, "norm": normalize(ar),
            })
    print(f"حُمّل {len(HADITHS)} حديثًا من {len(BOOKS)} كتب", flush=True)


def search_local(query: str, limit: int = 3):
    q = normalize(query)
    if not q:
        return []
    words = [w for w in q.split() if len(w) > 2]
    scored = []
    for h in HADITHS:
        score = 0
        if q in h["norm"]:
            score += 100 + len(q)
        score += sum(10 for w in words if w in h["norm"])
        if words and all(w in h["norm"] for w in words):
            score += 30
        if score:
            if h["slug"] in ("bukhari", "muslim"):
                score += 15
            scored.append((score, len(h["arabic"]), h))
    scored.sort(key=lambda t: (-t[0], t[1]))
    out, seen = [], set()
    for _, _, h in scored:
        key = h["norm"][:120]
        if key in seen:
            continue
        seen.add(key)
        out.append(h)
        if len(out) >= limit:
            break
    return out


def search_dorar(query: str):
    """محاولة اختيارية لبحث الدرر السنية؛ أي تعذر يعيد None دون تعطيل."""
    try:
        url = "https://dorar.net/dorar_api.json?skey=" + urllib.parse.quote(query)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
        html = data.get("ahadith", {}).get("result", "")
        text = re.sub(r"<[^>]+>", "\n", html)
        text = re.sub(r"\n{2,}", "\n", text).strip()
        return text[:3500] if text else None
    except Exception:
        return None


def load_cache():
    try:
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_cache(cache):
    try:
        CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


# ---------- واجهة العرض (HTML تيليغرام) ----------

SEP = "─" * 18
SESSIONS = {}  # chat_id -> {"results": [...], "idx": int, "query": str}


def _variants(word: str):
    """صور الكلمة للمطابقة: كما هي، وبدون «ال» أو واو العطف."""
    out = {word}
    if word.startswith("ال") and len(word) > 4:
        out.add(word[2:])
    if word.startswith("و") and len(word) > 3:
        out.add(word[1:])
        if word[1:].startswith("ال") and len(word) > 5:
            out.add(word[3:])
    return out


def highlight(text: str, query: str = "") -> str:
    """إبراز كلمات البحث داخل المتن بخط سميك، مع escape آمن.

    المطابقة على الصورة المطبّعة (بلا تشكيل وهمزات موحّدة) لكل كلمة
    على حدة، فيبقى التشكيل الأصلي كما هو داخل النص المعروض.
    """
    qwords = set()
    for w in normalize(query).split():
        if len(w) > 2:
            qwords |= _variants(w)
    if not qwords:
        return html.escape(text)
    parts = []
    for token in re.split(r"(\s+)", text):
        if not token or token.isspace():
            parts.append(token)
            continue
        core = normalize(token)
        hit = bool(core) and bool(_variants(core) & qwords)
        if not hit and core:
            # مطابقة جزئية: كلمة البحث داخل الكلمة أو العكس (لواحق/سوابق)
            hit = len(core) >= 4 and any(len(q) >= 4 and (q in core or core in q) for q in qwords)
        esc = html.escape(token)
        parts.append(f"<b>{esc}</b>" if hit else esc)
    return "".join(parts)


def format_hadith(h, query: str = "", header: str = "") -> str:
    matn = h["arabic"]
    if len(matn) > 3200:
        matn = matn[:3200].rsplit(" ", 1)[0] + " …"
    lines = []
    if header:
        lines.append(header)
        lines.append("")
    lines.append(f"📚 <b>{html.escape(h['book'])} — حديث رقم {h['num']}</b>")
    lines.append("")
    lines.append(f"<blockquote>{highlight(matn, query)}</blockquote>")
    lines.append(SEP)
    lines.append(f"🔖 <i>المصدر: {html.escape(h['book'])}، رقم {h['num']}</i>")
    return "\n".join(lines)


def _btn(text, data):
    return {"text": text, "callback_data": data}


def kb(rows):
    return json.dumps({"inline_keyboard": rows}, ensure_ascii=False)


def welcome_kb():
    return kb([
        [_btn("🌿 حديث اليوم", "today"), _btn("🔎 طريقة البحث", "help")],
        [_btn("📚 الكتب التسعة", "books"), _btn("🔢 بحث برقم الحديث", "bynum")],
    ])


COPY_LIMIT = 256  # حد copy_text في Bot API: 1-256 حرفًا


def copy_btn(h):
    """زر نسخ متن الحديث وحده: نسخ مباشر إن قصُر، وإلا callback يرسله وحده."""
    matn = (h["arabic"] or "").strip()
    if 0 < len(matn) <= COPY_LIMIT:
        return {"text": "📋 نسخ الحديث", "copy_text": {"text": matn}}
    return _btn("📋 نسخ الحديث", f"copy:{h['slug']}:{h['num']}")


def result_kb(has_next: bool, h=None):
    rows = []
    if h is not None:
        rows.append([copy_btn(h)])
    if has_next:
        rows.append([_btn("⏭️ حديث آخر من النتائج", "next")])
    rows.append([_btn("🌿 حديث اليوم", "today"), _btn("🏠 القائمة الرئيسية", "menu")])
    return kb(rows)


def hadith_kb(h):
    return kb([[copy_btn(h)],
               [_btn("🌿 حديث اليوم", "today"), _btn("🏠 القائمة الرئيسية", "menu")]])


def back_kb():
    return kb([[_btn("🌿 حديث اليوم", "today"), _btn("🏠 القائمة الرئيسية", "menu")]])


WELCOME = (
    "🌿 <b>أحسن الهدي</b> 🌿\n"
    "<i>بوت الباحث الحديثي — من قناة أحسن الحديث</i>\n"
    f"{SEP}\n"
    "السلام عليكم ورحمة الله وبركاته، وأهلًا بك.\n\n"
    "🔎 <b>اكتب كلمات من الحديث</b> وسأبحث لك عنه في الكتب التسعة "
    "وأعرضه مع مصدره ورقمه، وأبرز كلمات بحثك داخل متنه.\n\n"
    "مثال: <code>إنما الأعمال بالنيات</code>\n\n"
    "🎙️ <b>أو ابعث رسالة صوتية</b> بجزء من الحديث وسأفهمه وأبحث لك عنه، "
    "وهذا أنفع إن كان الجزء طويلًا أو الكتابة صعبة.\n\n"
    "أو اختر من الأزرار تحت 👇"
)

HELP = (
    "🔎 <b>طريقة البحث</b>\n"
    f"{SEP}\n"
    "• اكتب <b>كلمات من متن الحديث</b> كما تذكرها، ولو بلا تشكيل، "
    "مثل: <code>الطهور شطر الإيمان</code>\n"
    "• أعرض لك أقرب حديث أولًا، وزر <b>«حديث آخر من النتائج»</b> "
    "يتنقّل بين بقية النتائج.\n"
    "• كلمات بحثك تظهر <b>سميكة</b> داخل المتن لتصل إليها عينك بسرعة.\n"
    "• زر <b>«نسخ الحديث»</b> تحت كل نتيجة ينسخ متن الحديث وحده نظيفًا، "
    "دون العنوان والمصدر.\n"
    "• للبحث برقم الحديث في الصحيحين يكفي أن تكتب: "
    "<code>مسلم 5</code> أو <code>البخاري 1</code>\n"
    "🎙️ <b>البحث الصوتي:</b> ابعث رسالة صوتية (حتى دقيقتين) بجزء من "
    "الحديث، وسأعرض ما سمعته ثم أبحث به كالبحث الكتابي تمامًا.\n\n"
    "⌨️ <b>اختصارات:</b>\n"
    "/today — حديث اليوم\n"
    "/bukhari 1 — حديث برقمه في صحيح البخاري\n"
    "/muslim 1 — حديث برقمه في صحيح مسلم\n"
    "/books — الكتب التسعة\n"
    "/help — هذه المساعدة"
)

BYNUM = (
    "🔢 <b>البحث برقم الحديث</b>\n"
    f"{SEP}\n"
    "يكفي أن تكتب اسم الكتاب ثم الرقم:\n"
    "• <code>مسلم 5</code> — الحديث رقم 5 في صحيح مسلم\n"
    "• <code>البخاري 1</code> — الحديث رقم 1 في صحيح البخاري\n\n"
    "وتصلح صيغ أخرى أيضًا، مثل: <code>مسلم - 5</code>، "
    "<code>صحيح مسلم رقم 5</code>، <code>/muslim 5</code>\n\n"
    "أو جرّب مثالًا جاهزًا 👇"
)


def books_text() -> str:
    counts = {}
    for h in HADITHS:
        counts[h["slug"]] = counts.get(h["slug"], 0) + 1
    lines = ["📚 <b>الكتب التسعة</b>", SEP,
             "يبحث البوت في هذه الكتب كلها معًا، ويقدّم الصحيحين عند التساوي:", ""]
    for slug, name in BOOKS.items():
        n = counts.get(slug, 0)
        lines.append(f"• <b>{name}</b>" + (f" — {n:,} حديثًا" if n else ""))
    lines += ["", "اكتب كلمات من الحديث للبحث فيها كلها 🔎"]
    return "\n".join(lines)


def _resp(text, markup=None):
    return {"text": text, "reply_markup": markup or back_kb()}


def search_response(query: str, chat_id=None):
    dorar = search_dorar(query)
    if dorar:
        body = highlight(dorar[:3200], query)
        return _resp(f"🔎 <b>نتائج البحث عن:</b> {html.escape(query)}\n{SEP}\n\n{body}\n\n{SEP}\n"
                     "🔖 <i>المصدر: الدرر السنية</i>")
    results = search_local(query)
    if not results:
        return _resp(
            "🤔 لم أجد حديثًا مطابقًا لكلماتك.\n\n"
            "جرّب كلمات أخرى من متن الحديث، أو قلّل الكلمات، مثل:\n"
            "<code>إنما الأعمال بالنيات</code>\n"
            "<code>من غدا إلى المسجد</code>")
    if chat_id is not None:
        SESSIONS[chat_id] = {"results": results, "idx": 0, "query": query}
    header = f"🔎 <b>أقرب نتيجة لبحثك:</b> {html.escape(query)}"
    if len(results) > 1:
        header += f"\n<i>(النتيجة 1 من {len(results)} — زر «حديث آخر» للبقية)</i>"
    return {"text": format_hadith(results[0], query, header),
            "reply_markup": result_kb(len(results) > 1, results[0])}


def hadith_of_day():
    pool = [h for h in HADITHS if h["slug"] in ("bukhari", "muslim") and 200 < len(h["arabic"]) < 900]
    idx = int(hashlib.sha1(date.today().isoformat().encode()).hexdigest(), 16) % len(pool)
    h = pool[idx]
    return {"text": format_hadith(h, header="🌿 <b>حديث اليوم</b>"),
            "reply_markup": hadith_kb(h)}


def by_number(slug: str, num: int):
    for h in HADITHS:
        if h["slug"] == slug and h["num"] == num:
            return {"text": format_hadith(h), "reply_markup": hadith_kb(h)}
    return _resp(f"🤔 لم أجد الحديث رقم {num} في {BOOKS[slug]}.\n"
                 "تأكد من الرقم وجرّب من جديد، مثل: <code>/bukhari 1</code>")


_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_BYNUM_RE = re.compile(
    r"^(?:صحيح\s+)?(البخاري|بخاري|مسلم)"
    r"(?:\s*[-–—:#]?\s*(?:رقم)?\s*[-–—:#]?\s*)(\d+)$")


def parse_by_number(text: str):
    """يفهم صيغ البحث برقم الطبيعية: «مسلم 5»، «مسلم - 5»، «صحيح مسلم رقم ٥»...

    يعيد (slug, num) أو None إن لم تكن الرسالة بحثًا برقم.
    """
    t = DIACRITICS.sub("", (text or "").strip()).translate(_DIGITS)
    t = re.sub(r"\s+", " ", t)
    m = _BYNUM_RE.match(t)
    if not m:
        return None
    slug = "muslim" if m.group(1) == "مسلم" else "bukhari"
    return slug, int(m.group(2))


def handle(text: str, chat_id=None):
    """يعيد dict فيه text وreply_markup (HTML)."""
    text = (text or "").strip()
    low = text.lower().translate(_DIGITS)
    if low.startswith("/start") or low.startswith("/menu"):
        return {"text": WELCOME, "reply_markup": welcome_kb()}
    if low.startswith("/help"):
        return _resp(HELP)
    if low.startswith("/today"):
        return hadith_of_day()
    if low.startswith("/books"):
        return _resp(books_text())
    m = re.match(r"/(bukhari|muslim)(?:@\w+)?\s+(\d+)", low)
    if m:
        return by_number(m.group(1), int(m.group(2)))
    if re.match(r"/(bukhari|muslim)\b", low):
        return {"text": BYNUM, "reply_markup": kb([
            [_btn("📖 البخاري 1", "bukhari:1"), _btn("📖 مسلم 1", "muslim:1")],
            [_btn("🏠 القائمة الرئيسية", "menu")]])}
    if text.startswith("/"):
        return _resp("🤔 لم أعرف هذا الأمر.\nاكتب كلمات من الحديث للبحث، "
                     "أو /help لعرض الطرق والاختصارات.")
    bynum = parse_by_number(text)
    if bynum:
        return by_number(*bynum)
    if len(normalize(text)) < 3:
        return _resp("✍️ اكتب كلمات من الحديث أطول قليلًا لأبحث لك، "
                     "مثل: <code>إنما الأعمال بالنيات</code>")
    return search_response(text, chat_id)


def copy_response(slug: str, num: int):
    """المتن وحده برسالة مستقلة نظيفة للنسخ، مقسّمًا إن طال عن حد الرسالة."""
    for h in HADITHS:
        if h["slug"] == slug and h["num"] == num:
            matn = (h["arabic"] or "").strip()
            chunks = []
            while len(matn) > 4000:
                cut = matn.rfind(" ", 0, 4000)
                cut = cut if cut > 0 else 4000
                chunks.append(matn[:cut].strip())
                matn = matn[cut:].strip()
            chunks.append(matn)
            return {"texts": chunks, "plain": True, "send_new": True,
                    "reply_markup": None}
    return _resp("🤔 لم أجد هذا الحديث للنسخ. ابحث عنه من جديد 🔎")


def handle_callback(data: str, chat_id=None):
    if data == "menu":
        return {"text": WELCOME, "reply_markup": welcome_kb()}
    if data == "today":
        return hadith_of_day()
    if data == "help":
        return _resp(HELP)
    if data == "books":
        return _resp(books_text())
    if data == "bynum":
        return handle("/bukhari", chat_id)
    m = re.match(r"copy:([a-z]+):(\d+)$", data or "")
    if m and m.group(1) in BOOKS:
        return copy_response(m.group(1), int(m.group(2)))
    m = re.match(r"(bukhari|muslim):(\d+)$", data or "")
    if m:
        return by_number(m.group(1), int(m.group(2)))
    if data == "next":
        sess = SESSIONS.get(chat_id)
        if not sess or len(sess["results"]) < 2:
            return _resp("انتهت نتائج هذا البحث. اكتب كلمات جديدة لأبحث لك من جديد 🔎")
        sess["idx"] = (sess["idx"] + 1) % len(sess["results"])
        h = sess["results"][sess["idx"]]
        header = (f"🔎 <b>نتيجة أخرى لبحثك:</b> {html.escape(sess['query'])}\n"
                  f"<i>(النتيجة {sess['idx'] + 1} من {len(sess['results'])})</i>")
        return {"text": format_hadith(h, sess["query"], header),
                "reply_markup": result_kb(True, h)}
    return {"text": WELCOME, "reply_markup": welcome_kb()}


COMMANDS = [
    {"command": "start", "description": "🏠 القائمة الرئيسية"},
    {"command": "today", "description": "🌿 حديث اليوم"},
    {"command": "bukhari", "description": "📖 حديث برقمه في البخاري: /bukhari 1"},
    {"command": "muslim", "description": "📖 حديث برقمه في مسلم: /muslim 1"},
    {"command": "books", "description": "📚 الكتب التسعة"},
    {"command": "help", "description": "🔎 طريقة البحث والاختصارات"},
]


def tg(method, **params):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}", data=data)
    with urllib.request.urlopen(req, timeout=70) as r:
        return json.loads(r.read().decode())


def setup_commands():
    try:
        tg("setMyCommands", commands=json.dumps(COMMANDS, ensure_ascii=False))
        print("سُجّلت أوامر البوت المختصرة", flush=True)
    except Exception as e:
        print("تعذّر تسجيل الأوامر:", e, flush=True)


def _send(chat_id, resp):
    for text in resp.get("texts") or [resp["text"]]:
        params = {"chat_id": chat_id, "text": text[:4000],
                  "disable_web_page_preview": "true"}
        if not resp.get("plain"):
            params["parse_mode"] = "HTML"
        if resp.get("reply_markup"):
            params["reply_markup"] = resp["reply_markup"]
        tg("sendMessage", **params)


# ---------- البحث الصوتي (Groq Whisper المجاني) ----------

class VoiceError(Exception):
    """خطأ بحث صوتي برسالة ودودة جاهزة للعرض على المستخدم."""


def _download_telegram_file(file_id: str) -> bytes:
    info = tg("getFile", file_id=file_id).get("result") or {}
    path = info.get("file_path")
    if not path:
        raise VoiceError("تعذّر الوصول إلى الملف الصوتي. جرّب إرساله من جديد 🎙️")
    url = f"https://api.telegram.org/file/bot{TOKEN}/{path}"
    with urllib.request.urlopen(url, timeout=60) as r:
        data = r.read(MAX_VOICE_BYTES + 1)
    if len(data) > MAX_VOICE_BYTES:
        raise VoiceError("الملف الصوتي كبير. ابعث رسالة صوتية أقصر، حتى دقيقتين 🎙️")
    return data


_MIME_BY_EXT = {
    ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
    ".mp3": "audio/mpeg", ".m4a": "audio/m4a", ".wav": "audio/wav",
    ".flac": "audio/flac", ".aac": "audio/aac", ".webm": "audio/webm",
}


def _audio_mime(filename: str, mime_type: str = "") -> str:
    mt = (mime_type or "").split(";")[0].strip().lower()
    if mt.startswith("audio/"):
        return "audio/ogg" if mt in ("audio/opus", "audio/ogg; codecs=opus") else mt
    return _MIME_BY_EXT.get(Path(filename or "").suffix.lower(), "audio/ogg")


def transcribe_gemini(audio: bytes, filename: str = "voice.ogg",
                      mime_type: str = "") -> str:
    """يفرّغ الصوت عربيًا عبر Gemini Transcribe المجاني (REST generateContent).

    الصوت inline بصيغة base64 وmime ‏audio/ogg لرسائل تيليغرام الصوتية
    (ogg/opus)، والمفتاح بترويسة x-goog-api-key من متغير البيئة فقط.
    """
    if not GEMINI_API_KEY:
        raise VoiceError(
            "🎙️ البحث الصوتي غير مفعّل بعد.\n"
            "اكتب كلمات من الحديث وسأبحث لك كتابيًا كالمعتاد 🔎")
    payload = {
        "contents": [{
            "parts": [{
                "inlineData": {
                    "mimeType": _audio_mime(filename, mime_type),
                    "data": base64.b64encode(audio).decode("ascii"),
                },
            }],
        }],
        "generationConfig": {
            "audioTranscriptionConfig": {
                "mode": "VERBATIM",
                "languageCodes": ["ar-EG"],
                "customVocabulary": [
                    "قال رسول الله صلى الله عليه وسلم", "صحيح البخاري",
                    "صحيح مسلم", "سنن أبي داود", "جامع الترمذي",
                    "سنن النسائي", "سنن ابن ماجه", "موطأ مالك",
                    "مسند أحمد", "سنن الدارمي", "حدثنا", "أخبرنا",
                    "أبو هريرة", "عائشة رضي الله عنها",
                    "إنما الأعمال بالنيات", "الطهور شطر الإيمان",
                ],
            },
        },
    }
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "x-goog-api-key": GEMINI_API_KEY,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise VoiceError(
                "🎙️ بلغ البحث الصوتي حدّه المجاني لليوم، فتوقف مؤقتًا.\n"
                "جرّب البحث الكتابي الآن، أو أعد المحاولة صوتيًا غدًا إن شاء الله.")
        if e.code in (400, 401, 403):
            raise VoiceError(
                "🎙️ البحث الصوتي غير مفعّل بشكل صحيح بعد.\n"
                "اكتب كلمات من الحديث وسأبحث لك كتابيًا كالمعتاد 🔎")
        raise VoiceError(
            "🎙️ تعذّر تفريغ الصوت الآن. جرّب من جديد بعد قليل، "
            "أو اكتب كلمات من الحديث 🔎")
    except Exception:
        raise VoiceError(
            "🎙️ تعذّر الاتصال بخدمة التفريغ الصوتي. جرّب من جديد بعد قليل، "
            "أو اكتب كلمات من الحديث 🔎")
    texts = []
    for cand in data.get("candidates") or []:
        for part in ((cand.get("content") or {}).get("parts") or []):
            t = (part.get("text") or "").strip()
            if not t:
                t = ((part.get("audioTranscription") or {}).get("text")
                     or "").strip()
            if t:
                texts.append(t)
    return " ".join(texts).strip()


def transcribe_groq(audio: bytes, filename: str = "voice.ogg") -> str:
    """يفرّغ الصوت عربيًا عبر Groq Whisper. يرفع VoiceError برسالة ودودة عند الفشل."""
    if not GROQ_API_KEY:
        raise VoiceError(
            "🎙️ البحث الصوتي غير مفعّل بعد.\n"
            "اكتب كلمات من الحديث وسأبحث لك كتابيًا كالمعتاد 🔎")
    boundary = "----ahsan" + uuid.uuid4().hex
    fields = {
        "model": GROQ_MODEL,
        "language": "ar",
        "prompt": VOICE_PROMPT,
        "response_format": "json",
        "temperature": "0",
    }
    body = b""
    for name, value in fields.items():
        body += (f"--{boundary}\r\n"
                 f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                 f"{value}\r\n").encode("utf-8")
    body += (f"--{boundary}\r\n"
             f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
             "Content-Type: application/octet-stream\r\n\r\n").encode("utf-8")
    body += audio + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/audio/transcriptions",
        data=body,
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise VoiceError(
                "🎙️ بلغ البحث الصوتي حدّه المجاني لليوم، فتوقف مؤقتًا.\n"
                "جرّب البحث الكتابي الآن، أو أعد المحاولة صوتيًا غدًا إن شاء الله.")
        if e.code in (401, 403):
            raise VoiceError(
                "🎙️ البحث الصوتي غير مفعّل بشكل صحيح بعد.\n"
                "اكتب كلمات من الحديث وسأبحث لك كتابيًا كالمعتاد 🔎")
        raise VoiceError(
            "🎙️ تعذّر تفريغ الصوت الآن. جرّب من جديد بعد قليل، "
            "أو اكتب كلمات من الحديث 🔎")
    except Exception:
        raise VoiceError(
            "🎙️ تعذّر الاتصال بخدمة التفريغ الصوتي. جرّب من جديد بعد قليل، "
            "أو اكتب كلمات من الحديث 🔎")
    return (data.get("text") or "").strip()


def transcribe(audio: bytes, filename: str = "voice.ogg",
               mime_type: str = "") -> str:
    """Gemini أساسيًا، وGroq احتياطيًا إن وُجد مفتاحه وتعذّر Gemini."""
    if GEMINI_API_KEY:
        try:
            return transcribe_gemini(audio, filename, mime_type)
        except VoiceError:
            if not GROQ_API_KEY:
                raise
    if GROQ_API_KEY:
        return transcribe_groq(audio, filename)
    raise VoiceError(
        "🎙️ البحث الصوتي غير مفعّل بعد.\n"
        "اكتب كلمات من الحديث وسأبحث لك كتابيًا كالمعتاد 🔎")


def handle_voice(msg, chat_id):
    """يعالج رسالة صوتية/ملف صوت: تفريغ، عرض المسموع، ثم بحث كالنصي."""
    media = msg.get("voice") or msg.get("audio")
    if not media:
        doc = msg.get("document") or {}
        if (doc.get("mime_type") or "").startswith("audio/"):
            media = doc
    if not media or not media.get("file_id"):
        return
    if not GEMINI_API_KEY and not GROQ_API_KEY:
        _send(chat_id, _resp(
            "🎙️ البحث الصوتي غير مفعّل بعد.\n"
            "اكتب كلمات من الحديث وسأبحث لك كتابيًا كالمعتاد، "
            "مثل: <code>إنما الأعمال بالنيات</code>"))
        return
    duration = media.get("duration") or 0
    if duration > MAX_VOICE_SECONDS:
        _send(chat_id, _resp(
            "🎙️ الرسالة الصوتية طويلة. ابعث جزءًا من الحديث حتى دقيقتين، "
            "وسأبحث لك عنه."))
        return
    if (media.get("file_size") or 0) > MAX_VOICE_BYTES:
        _send(chat_id, _resp(
            "🎙️ الملف الصوتي كبير. ابعث رسالة صوتية أقصر، حتى دقيقتين."))
        return
    try:
        tg("sendChatAction", chat_id=chat_id, action="typing")
    except Exception:
        pass
    filename = media.get("file_name") or "voice.ogg"
    try:
        audio = _download_telegram_file(media["file_id"])
        text = transcribe(audio, filename, media.get("mime_type") or "")
    except VoiceError as e:
        _send(chat_id, _resp(str(e)))
        return
    except Exception:
        _send(chat_id, _resp(
            "🎙️ تعذّر معالجة الصوت الآن. جرّب من جديد بعد قليل، "
            "أو اكتب كلمات من الحديث 🔎"))
        return
    if len(normalize(text)) < 3:
        _send(chat_id, _resp(
            "🎙️ لم أتبيّن كلمات واضحة في الصوت.\n"
            "قرّب الجوال وتكلم بهدوء بجزء من الحديث، أو اكتبه كتابة 🔎"))
        return
    shown = text if len(text) <= 500 else text[:500].rsplit(" ", 1)[0] + " …"
    _send(chat_id, {"text": f"🎙️ <b>سمعتك تقول:</b>\n{html.escape(shown)}",
                    "reply_markup": None})
    _send(chat_id, handle(text, chat_id))


def process_update(u):
    cb = u.get("callback_query")
    if cb:
        chat_id = ((cb.get("message") or {}).get("chat") or {}).get("id")
        msg_id = (cb.get("message") or {}).get("message_id")
        try:
            tg("answerCallbackQuery", callback_query_id=cb["id"])
        except Exception:
            pass
        if not chat_id:
            return
        resp = handle_callback(cb.get("data") or "", chat_id)
        if resp.get("send_new"):
            _send(chat_id, resp)
            return
        try:
            tg("editMessageText", chat_id=chat_id, message_id=msg_id,
               text=resp["text"][:4000], parse_mode="HTML",
               reply_markup=resp["reply_markup"], disable_web_page_preview="true")
        except Exception:
            _send(chat_id, resp)
        return
    msg = u.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    if chat_id and (msg.get("voice") or msg.get("audio") or
                    ((msg.get("document") or {}).get("mime_type") or "").startswith("audio/")):
        handle_voice(msg, chat_id)
        return
    if chat_id and msg.get("text"):
        if not msg["text"].strip().startswith("/"):
            try:
                tg("sendChatAction", chat_id=chat_id, action="typing")
            except Exception:
                pass
        _send(chat_id, handle(msg["text"], chat_id))


def main():
    if not TOKEN:
        sys.exit("عيّن متغير البيئة TELEGRAM_BOT_TOKEN أولًا (انظر README).")
    load()
    setup_commands()
    offset = 0
    print("البوت يعمل...", flush=True)
    while True:
        try:
            updates = tg("getUpdates", offset=offset, timeout=60).get("result", [])
            for u in updates:
                offset = u["update_id"] + 1
                process_update(u)
        except Exception as e:
            print("خطأ مؤقت:", e, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
