"""Бот «Эмбер»: открывает Mini App и пересылает заказы команде.

Работает без внешних библиотек, только стандартный Python 3.10+.
В одном процессе:
  - веб-сервер отдаёт index.html (Mini App) на порту $PORT;
  - бот опрашивает Telegram (long polling) и принимает заказы из Mini App.

Переменные окружения:
  BOT_TOKEN      токен бота от @BotFather (обязательно)
  ADMIN_CHAT_ID  куда слать заказы: id чата команды или ваш личный id
                 (узнать: написать боту /id)
  WEBAPP_URL     https-адрес Mini App; на Railway подставится сам
                 из RAILWAY_PUBLIC_DOMAIN, если не задан
  PORT           порт веб-сервера; Railway задаёт сам
"""

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
ADMIN_CHAT_ID = os.environ.get("ADMIN_CHAT_ID", "").strip()
PORT = int(os.environ.get("PORT", "8080"))
_domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "").strip()
WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip() or (f"https://{_domain}/" if _domain else "")

API = f"https://api.telegram.org/bot{BOT_TOKEN}/"
HERE = os.path.dirname(os.path.abspath(__file__))
COUNTER_FILE = os.path.join(HERE, "counter.txt")
MSK = timezone(timedelta(hours=3))
DELIV = {"ozon": "Ozon, пункт выдачи", "ya": "Яндекс Доставка, курьер"}


def log(*a):
    print(datetime.now(MSK).strftime("%H:%M:%S"), *a, flush=True)


# ---------- Telegram API ----------
def tg(method, **params):
    data = json.dumps(params).encode()
    req = urllib.request.Request(API + method, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        log("Ошибка API", method, e.code, e.read()[:300])
    except Exception as e:  # сеть, таймаут
        log("Сбой сети", method, e)
    return None


def send(chat_id, text, **extra):
    return tg("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", **extra)


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def next_number():
    n = 0
    try:
        with open(COUNTER_FILE) as f:
            n = int(f.read().strip() or 0)
    except (FileNotFoundError, ValueError):
        pass
    n += 1
    try:
        with open(COUNTER_FILE, "w") as f:
            f.write(str(n))
    except OSError:
        pass
    return f"ЭМ-{n:03d}"


def keyboard():
    if not WEBAPP_URL:
        return {"remove_keyboard": True}
    return {
        "keyboard": [[{"text": "🎁 Собрать подарок", "web_app": {"url": WEBAPP_URL}}]],
        "resize_keyboard": True,
        "is_persistent": True,
    }


# ---------- обработка сообщений ----------
def on_start(msg):
    chat = msg["chat"]["id"]
    if not WEBAPP_URL:
        send(chat, "Бот запущен, но не задан адрес Mini App (WEBAPP_URL).")
        return
    send(
        chat,
        "Привет! Это <b>Эмбер</b>: новогодние кружки с подарками внутри "
        "и браслетом под цвет глаз.\n\n"
        "Нажми кнопку <b>«Собрать подарок»</b> внизу: выбери готовый набор "
        "или собери свой с нуля.",
        reply_markup=keyboard(),
    )


def on_order(msg):
    chat = msg["chat"]["id"]
    user = msg.get("from", {})
    raw = msg["web_app_data"].get("data", "")
    try:
        o = json.loads(raw)
    except json.JSONDecodeError:
        send(chat, "Не получилось прочитать заказ. Попробуй ещё раз или напиши нам сюда.")
        log("Битые данные заказа:", raw[:200])
        return

    num = next_number()
    when = datetime.now(MSK).strftime("%d.%m %H:%M")
    items = ", ".join(o.get("items", [])) or "—"
    extras = ", ".join(o.get("extras", []))
    username = f"@{user['username']}" if user.get("username") else "без username"

    lines = [
        f"🆕 <b>Заказ {num}</b> · {when}",
        f"<b>{esc(o.get('title', ''))}</b>",
    ]
    if o.get("gift"):
        lines.append(f"Название: {esc(o['gift'])}")
    lines += [f"Внутри: {esc(items)}"]
    if extras:
        lines.append(f"Доплата за: {esc(extras)}")
    lines += [
        f"Браслет: {esc(o.get('eye', ''))}",
        f"Открытка: {esc(o.get('card') or 'нет')}",
        f"Доставка: {esc(DELIV.get(o.get('deliv'), o.get('deliv', '')))}",
        f"Контакт: {esc(o.get('contact', ''))}",
        f"Телеграм: {esc(username)} (id {user.get('id')})",
        f"<b>Сумма: {o.get('sum', 0):,} ₽</b>".replace(",", " "),
    ]
    card = "\n".join(lines)

    if ADMIN_CHAT_ID:
        res = send(ADMIN_CHAT_ID, card)
        if not res or not res.get("ok"):
            log("Не удалось отправить заказ в ADMIN_CHAT_ID", ADMIN_CHAT_ID)
    else:
        log("ADMIN_CHAT_ID не задан, заказ только в логах:\n" + card)

    total = f"{o.get('sum', 0):,}".replace(",", " ")
    send(
        chat,
        f"Спасибо! Заказ <b>{num}</b> принят 🎄\n\n"
        f"{esc(o.get('title', ''))}\nСумма: {total} ₽\n\n"
        + "Скоро напишем тебе, чтобы уточнить адрес и оплату. "
        "Перед отправкой пришлём фото набора.",
        reply_markup=keyboard(),
    )
    log("Заказ", num, "от", user.get("id"))


def handle(update):
    msg = update.get("message")
    if not msg:
        return
    if "web_app_data" in msg:
        return on_order(msg)
    text = (msg.get("text") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text else ""
    if cmd == "/start":
        on_start(msg)
    elif cmd == "/id":
        send(msg["chat"]["id"], f"id этого чата: <code>{msg['chat']['id']}</code>")
    elif cmd == "/help":
        send(msg["chat"]["id"], "Нажми «Собрать подарок», чтобы оформить заказ. "
             "Если что-то не работает, просто напиши сюда, и мы поможем.", reply_markup=keyboard())
    elif msg["chat"]["type"] == "private" and ADMIN_CHAT_ID and str(msg["chat"]["id"]) != ADMIN_CHAT_ID:
        # обычное сообщение клиента: пересылаем команде, чтобы ответить вручную
        tg("forwardMessage", chat_id=ADMIN_CHAT_ID, from_chat_id=msg["chat"]["id"], message_id=msg["message_id"])
        send(msg["chat"]["id"], "Передали команде, ответим здесь в ближайшее время.")


def poll():
    tg("deleteWebhook", drop_pending_updates=False)
    me = tg("getMe")
    if me and me.get("ok"):
        log("Бот запущен:", "@" + me["result"]["username"], "| Mini App:", WEBAPP_URL or "не задан")
    # Кнопку меню слева от поля ввода не ставим: из неё Mini App не может
    # передать заказ боту (sendData работает только с кнопки клавиатуры).
    tg("setChatMenuButton", menu_button={"type": "commands"})
    tg("setMyCommands", commands=[{"command": "start", "description": "Открыть магазин"},
                                  {"command": "help", "description": "Помощь"}])
    offset = 0
    while True:
        res = tg("getUpdates", offset=offset, timeout=30, allowed_updates=["message"])
        if not res or not res.get("ok"):
            time.sleep(3)
            continue
        for upd in res["result"]:
            offset = upd["update_id"] + 1
            try:
                handle(upd)
            except Exception as e:
                log("Ошибка обработки:", repr(e))


# ---------- веб-сервер для Mini App ----------
class Static(SimpleHTTPRequestHandler):
    """Отдаёт только страницу Mini App, больше ничего из папки проекта."""

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=HERE, **kw)

    def do_GET(self):
        if self.path.split("?")[0] not in ("/", "/index.html"):
            self.send_error(404)
            return
        self.path = "/index.html"
        super().do_GET()

    def do_HEAD(self):
        self.do_GET()

    def log_message(self, *a):
        pass


def serve():
    ThreadingHTTPServer(("0.0.0.0", PORT), Static).serve_forever()


if __name__ == "__main__":
    if not BOT_TOKEN:
        raise SystemExit("Нет BOT_TOKEN. Добавь его в Variables на Railway.")
    threading.Thread(target=serve, daemon=True).start()
    log("Mini App раздаётся на порту", PORT)
    poll()
