#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""نقطة تشغيل بوت «أحسن الهدي» على Railway.

- خادم ويب بسيط على منفذ Railway (صفحة صحة).
- polling تيليغرام في خيط مستقل، بمنطق bot.py نفسه.
- التوكن من متغير TELEGRAM_BOT_TOKEN في Variables، لا في الكود.
- قاعدة الأحاديث (الكتب التسعة، نحو 60MB) تُنزَّل عند أول تشغيل
  من hadith-json المفتوحة وتحفظ محليًا؛ عند إعادة النشر
  تُنزَّل من جديد تلقائيًا.
"""
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import bot

PORT = int(os.environ.get("PORT", "8080"))


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        body = (
            "<!doctype html><html lang='ar' dir='rtl'><meta charset='utf-8'>"
            "<title>أحسن الهدي</title>"
            "<body style='font-family:sans-serif;text-align:center;padding:3em'>"
            "<h1>🌿 بوت أحسن الهدي</h1>"
            "<p>البوت يعمل. جرّبه على تيليغرام: "
            "<a href='https://t.me/AhsanAlhdee_Bot'>@AhsanAlhdee_Bot</a></p>"
            f"<p>الأحاديث المحمّلة: {len(bot.HADITHS)}</p>"
            "</body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def run_bot():
    if not bot.TOKEN:
        print("تحذير: TELEGRAM_BOT_TOKEN غير مضبوط في Variables؛ "
              "صفحة الصحة تعمل والبوت متوقف حتى يضاف المتغير.", flush=True)
        return
    bot.load()
    offset = 0
    print("البوت يعمل (polling)...", flush=True)
    while True:
        try:
            updates = bot.tg("getUpdates", offset=offset, timeout=60).get("result", [])
            for u in updates:
                offset = u["update_id"] + 1
                msg = u.get("message") or {}
                chat_id = (msg.get("chat") or {}).get("id")
                if chat_id and msg.get("text"):
                    bot.tg("sendMessage", chat_id=chat_id,
                           text=bot.handle(msg["text"])[:4000])
        except Exception as e:
            print("خطأ مؤقت:", e, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    threading.Thread(target=run_bot, daemon=True).start()
    print(f"خادم الصحة على المنفذ {PORT}", flush=True)
    HTTPServer(("0.0.0.0", PORT), Health).serve_forever()
