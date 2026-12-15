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
  EVENT_CHAT_ID  куда слать записи на мероприятие (по умолчанию ADMIN_CHAT_ID)
  EVENT_OPEN     1 — запись на мероприятие открыта, 0 — закрыта (по умолчанию 1)

Запись на мероприятие: ссылка https://t.me/<бот>?start=event или кнопка в боте.
Команды для админа (только из ADMIN_CHAT_ID или EVENT_CHAT_ID):
  /list          все записавшиеся и сколько всего людей
  /remind текст  отправить текст всем записавшимся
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
DATA_DIR = os.path.join(HERE, "data")
REG_FILE = os.path.join(DATA_DIR, "registrations.json")
EVENT_CHAT_ID = os.environ.get("EVENT_CHAT_ID", "").strip() or ADMIN_CHAT_ID
EVENT_OPEN = os.environ.get("EVENT_OPEN", "1").strip() != "0"

EVENT = {
    "title": "«Раскрой меня»",
    "host": "«Эмбер» × «Драгоценная душа»",
    "when": "15 декабря, 17:00",
    "where": "Измайловское шоссе, 73Ж, стр. 6 (метро «Партизанская»)",
    "price": "200 ₽",
}
EVENT_BTN = "📝 Записаться на «Раскрой меня»"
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
    rows = []
    if WEBAPP_URL:
        rows.append([{"text": "🎁 Собрать подарок", "web_app": {"url": WEBAPP_URL}}])
    if EVENT_OPEN:
        rows.append([{"text": EVENT_BTN}])
    if not rows:
        return {"remove_keyboard": True}
    return {"keyboard": rows, "resize_keyboard": True, "is_persistent": True}


# ---------- запись на мероприятие ----------
STATE = {}  # chat_id -> {"step": ..., "name": ..., "company": ..., "friends": ...}


def load_regs():
    try:
        with open(REG_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def save_regs(regs):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = REG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(regs, f, ensure_ascii=False, indent=1)
    os.replace(tmp, REG_FILE)


def my_reg(user_id):
    for r in load_regs():
        if r["user_id"] == user_id and not r.get("cancelled"):
            return r
    return None


def people(r):
    return 1 + (r.get("friends") or 0)


def event_info():
    return (f"<b>{EVENT['title']}</b>, новогодний вечер {EVENT['host']}\n"
            f"📅 {EVENT['when']}\n📍 {EVENT['where']}\n💰 Вход {EVENT['price']}")


def ikb(rows):
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


def reg_summary(st):
    comp = "одна / один" if st["company"] == "solo" else f"с друзьями, +{st['friends']}"
    return f"Имя: {esc(st['name'])}\nИду: {comp}\nТелефон: {esc(st.get('phone') or 'не указан')}"


def event_start(chat, user):
    if not EVENT_OPEN:
        send(chat, "Запись на мероприятие закрыта. Следи за новостями в нашем канале!", reply_markup=keyboard())
        return
    r = my_reg(user.get("id"))
    if r:
        send(chat, f"Ты уже записан(а) 🎉 Номер записи <b>{r['num']}</b>\n\n{event_info()}",
             reply_markup=ikb([[("Отменить запись", "ev:cancel")]]))
        return
    STATE[chat] = {"step": "name"}
    send(chat, f"{event_info()}\n\nЗапишем тебя за минуту. Как тебя зовут?",
         reply_markup={"remove_keyboard": True})


def event_text(msg, st):
    chat = msg["chat"]["id"]
    if st["step"] == "name":
        name = (msg.get("text") or "").strip()
        if not name or name.startswith("/") or len(name) > 60:
            send(chat, "Напиши, пожалуйста, просто имя.")
            return
        st["name"] = name
        st["step"] = "company"
        send(chat, f"Приятно познакомиться, {esc(name)}! Ты придёшь одна (один) или с друзьями?",
             reply_markup=ikb([[("Одна / один", "ev:solo"), ("С друзьями", "ev:friends")]]))
    elif st["step"] == "phone":
        phone = msg.get("contact", {}).get("phone_number") or (msg.get("text") or "").strip()
        if phone == "Пропустить":
            phone = ""
        st["phone"] = phone[:30]
        st["step"] = "confirm"
        send(chat, "Почти готово 👌", reply_markup={"remove_keyboard": True})
        send(chat, "Проверь, всё верно?\n\n" + reg_summary(st),
             reply_markup=ikb([[("✅ Записаться", "ev:ok")], [("Заполнить заново", "ev:restart")]]))
    else:
        send(chat, "Нажми одну из кнопок выше 👆")


def ask_phone(chat, st):
    st["step"] = "phone"
    send(chat, "Оставь номер телефона, чтобы мы могли связаться, если что-то изменится. "
         "Можно пропустить.",
         reply_markup={"keyboard": [[{"text": "📱 Отправить номер", "request_contact": True}], [{"text": "Пропустить"}]],
                       "resize_keyboard": True, "one_time_keyboard": True})


def event_callback(cq):
    data = cq.get("data", "")
    msg = cq.get("message") or {}
    chat = msg.get("chat", {}).get("id")
    user = cq.get("from", {})
    tg("answerCallbackQuery", callback_query_id=cq["id"])
    if not chat:
        return
    st = STATE.get(chat)

    if data == "ev:cancel":
        regs = load_regs()
        for r in regs:
            if r["user_id"] == user.get("id") and not r.get("cancelled"):
                r["cancelled"] = datetime.now(MSK).strftime("%d.%m %H:%M")
                save_regs(regs)
                send(chat, "Запись отменена. Если передумаешь, нажми кнопку записи ещё раз.", reply_markup=keyboard())
                if EVENT_CHAT_ID:
                    send(EVENT_CHAT_ID, f"❌ Отмена записи <b>{r['num']}</b>: {esc(r['name'])}")
                return
        send(chat, "Активной записи не нашли.", reply_markup=keyboard())
        return

    if not st:
        send(chat, "Начнём заново: нажми кнопку записи.", reply_markup=keyboard())
        return

    if data == "ev:solo" and st["step"] == "company":
        st["company"], st["friends"] = "solo", 0
        ask_phone(chat, st)
    elif data == "ev:friends" and st["step"] == "company":
        st["company"] = "friends"
        st["step"] = "count"
        send(chat, "Сколько друзей придёт с тобой?",
             reply_markup=ikb([[("+1", "ev:n1"), ("+2", "ev:n2"), ("+3", "ev:n3"), ("+4", "ev:n4")]]))
    elif data.startswith("ev:n") and st["step"] == "count":
        st["friends"] = int(data[4:])
        ask_phone(chat, st)
    elif data == "ev:restart":
        STATE[chat] = {"step": "name"}
        send(chat, "Хорошо, ещё раз. Как тебя зовут?")
    elif data == "ev:ok" and st["step"] == "confirm":
        finish_reg(chat, user, st)


def finish_reg(chat, user, st):
    STATE.pop(chat, None)
    if my_reg(user.get("id")):
        send(chat, "Ты уже записан(а) 🙂", reply_markup=keyboard())
        return
    regs = load_regs()
    num = f"РМ-{len(regs) + 1:03d}"
    r = {
        "num": num,
        "when": datetime.now(MSK).strftime("%d.%m %H:%M"),
        "user_id": user.get("id"),
        "username": user.get("username") or "",
        "name": st["name"],
        "company": st["company"],
        "friends": st.get("friends", 0),
        "phone": st.get("phone", ""),
    }
    regs.append(r)
    save_regs(regs)
    total = sum(people(x) for x in regs if not x.get("cancelled"))

    send(chat, f"Готово, ты в списке! 🎄 Номер записи <b>{num}</b>\n\n{event_info()}\n\n"
         "Про оплату и детали напишем сюда перед мероприятием. До встречи!",
         reply_markup=keyboard())
    if EVENT_CHAT_ID:
        uname = f"@{r['username']}" if r["username"] else f"id {r['user_id']}"
        send(EVENT_CHAT_ID, f"📝 <b>Запись {num}</b> · {r['when']}\n{reg_summary(st)}\n"
             f"Телеграм: {esc(uname)}\n<b>Всего придёт: {total} чел.</b>")
    log("Запись", num, "от", user.get("id"))


def is_admin(chat):
    return str(chat) in {c for c in (ADMIN_CHAT_ID, EVENT_CHAT_ID) if c}


def admin_list(chat):
    regs = [r for r in load_regs() if not r.get("cancelled")]
    if not regs:
        send(chat, "Пока никто не записался.")
        return
    lines = [f"<b>Записались: {len(regs)} заявок, {sum(people(r) for r in regs)} чел.</b>"]
    for r in regs:
        extra = f" +{r['friends']}" if r.get("friends") else ""
        uname = f"@{r['username']}" if r.get("username") else ""
        lines.append(f"{r['num']} · {esc(r['name'])}{extra} · {esc(uname)} {esc(r.get('phone', ''))}")
    text = "\n".join(lines)
    for i in range(0, len(text), 3800):
        send(chat, text[i:i + 3800])


def admin_remind(chat, text):
    if not text:
        send(chat, "Напиши текст после команды: /remind Ждём вас завтра в 17:00!")
        return
    regs = [r for r in load_regs() if not r.get("cancelled")]
    ok = 0
    for r in regs:
        res = send(r["user_id"], esc(text))
        ok += bool(res and res.get("ok"))
        time.sleep(0.05)
    send(chat, f"Отправлено {ok} из {len(regs)}.")


# ---------- обработка сообщений ----------
def on_start(msg):
    chat = msg["chat"]["id"]
    args = (msg.get("text") or "").split()[1:]
    if args and args[0] == "event":
        return event_start(chat, msg.get("from", {}))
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
    if "callback_query" in update:
        return event_callback(update["callback_query"])
    msg = update.get("message")
    if not msg:
        return
    if "web_app_data" in msg:
        return on_order(msg)
    text = (msg.get("text") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    chat = msg["chat"]["id"]
    if cmd == "/start":
        STATE.pop(chat, None)
    if text == EVENT_BTN:
        return event_start(chat, msg.get("from", {}))
    if chat in STATE and not cmd:
        return event_text(msg, STATE[chat])
    if cmd == "/list" and is_admin(chat):
        return admin_list(chat)
    if cmd == "/remind" and is_admin(chat):
        return admin_remind(chat, text[len(text.split()[0]):].strip())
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
    tg("setMyCommands", commands=[{"command": "start", "description": "Открыть магазин и запись на мероприятие"},
                                  {"command": "help", "description": "Помощь"}])
    offset = 0
    while True:
        res = tg("getUpdates", offset=offset, timeout=30, allowed_updates=["message", "callback_query"])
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
    mode = os.environ.get("BOT_MODE", "raskroy").strip().lower()
    if mode == "raskroy":
        import raskroy  # вечер «Раскрой меня»; другие режимы: meet, pairs, quest, shop
        raskroy.main()
    elif mode == "meet":
        import meet  # вечер «С первого взгляда»; другие режимы: pairs, quest, shop
        meet.main()
    elif mode == "pairs":
        import pairs  # «10 шагов навстречу»; квест: BOT_MODE=quest, магазин: BOT_MODE=shop
        pairs.main()
    elif mode == "quest":
        import quest  # квест «В поисках тепла»
        quest.main()
    threading.Thread(target=serve, daemon=True).start()
    log("Mini App раздаётся на порту", PORT)
    poll()
