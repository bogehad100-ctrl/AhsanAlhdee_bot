#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""بوت «أحسن الهدي» — بحث أحاديث بالعربية لقناة أحسن الحديث.

المصدر الأساسي: قاعدة hadith-json المفتوحة (بيانات sunnah.com) تُنزَّل محليًا
عند أول تشغيل وتُحفظ في data/، فلا يتوقف البوت إذا تعذّر مصدر خارجي.
بحث الدرر السنية dorar.net محاولة اختيارية أولًا، وإن تعذّرت (حجب/انقطاع)
يكمل البوت من القاعدة المحلية دون تعطيل.
التوكن من متغير البيئة TELEGRAM_BOT_TOKEN.
"""
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
CACHE_FILE = BASE / "cache.json"
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()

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


def format_hadith(h):
    return f"{h['arabic']}\n\n📚 {h['book']} — حديث رقم {h['num']}"


def answer_search(query: str) -> str:
    cache = load_cache()
    key = hashlib.sha1(normalize(query).encode()).hexdigest()
    if key in cache:
        return cache[key]
    dorar = search_dorar(query)
    if dorar:
        ans = "🔎 من الدرر السنية:\n\n" + dorar
    else:
        results = search_local(query)
        if not results:
            ans = "لم أجد حديثًا مطابقًا. جرّب كلمات من متن الحديث، مثل: إنما الأعمال بالنيات"
        else:
            ans = "\n\n— — —\n\n".join(format_hadith(h) for h in results)
    cache[key] = ans
    save_cache(cache)
    return ans


def hadith_of_day() -> str:
    pool = [h for h in HADITHS if h["slug"] in ("bukhari", "muslim") and 200 < len(h["arabic"]) < 900]
    idx = int(hashlib.sha1(date.today().isoformat().encode()).hexdigest(), 16) % len(pool)
    return "🌿 حديث اليوم\n\n" + format_hadith(pool[idx])


def by_number(slug: str, num: int):
    for h in HADITHS:
        if h["slug"] == slug and h["num"] == num:
            return format_hadith(h)
    return f"لم أجد الحديث رقم {num} في {BOOKS[slug]}."


WELCOME = (
    "السلام عليكم ورحمة الله وبركاته 🌿\n"
    "أهلًا بك في بوت «أحسن الهدي» من قناة أحسن الحديث.\n\n"
    "اكتب كلمات من الحديث وسأبحث لك عنه مع مصدره ورقمه.\n"
    "الأوامر:\n"
    "/today — حديث اليوم\n"
    "/bukhari 1 — حديث برقمه في صحيح البخاري\n"
    "/muslim 1 — حديث برقمه في صحيح مسلم"
)


def handle(text: str) -> str:
    text = (text or "").strip()
    if text.startswith("/start") or text.startswith("/help"):
        return WELCOME
    if text.startswith("/today"):
        return hadith_of_day()
    m = re.match(r"/(bukhari|muslim)\s+(\d+)", text)
    if m:
        return by_number(m.group(1), int(m.group(2)))
    if text.startswith("/"):
        return WELCOME
    return answer_search(text)


def tg(method, **params):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}", data=data)
    with urllib.request.urlopen(req, timeout=70) as r:
        return json.loads(r.read().decode())


def main():
    if not TOKEN:
        sys.exit("عيّن متغير البيئة TELEGRAM_BOT_TOKEN أولًا (انظر README).")
    load()
    offset = 0
    print("البوت يعمل...", flush=True)
    while True:
        try:
            updates = tg("getUpdates", offset=offset, timeout=60).get("result", [])
            for u in updates:
                offset = u["update_id"] + 1
                msg = u.get("message") or {}
                chat_id = (msg.get("chat") or {}).get("id")
                if chat_id and msg.get("text"):
                    tg("sendMessage", chat_id=chat_id, text=handle(msg["text"])[:4000])
        except Exception as e:
            print("خطأ مؤقت:", e, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
