"""Бот парной игры «10 шагов навстречу» (коллаборация «Эмбер» со студией мастер-классов).

Работает по умолчанию (BOT_MODE=pairs). Квест: BOT_MODE=quest, магазин: BOT_MODE=shop.

Роли: участник (регистрируется сам: имя и номер пары), помощник (helper_code),
организатор (ADMIN_CHAT_ID или admin_code).
Организатор ведёт вечер кнопкой «▶ Дальше»: бот рассылает каждому участнику его стол
и задание, сам напоминает о времени, отправляет перерыв, финал, письма, розыгрыш и отзыв.
Кнопка «📣 Рассылка» отправляет любое сообщение (текст, фото, видео) всем сразу.
"""
import json
import os
import random
import re
import time

from bot import ADMIN_CHAT_ID, BOT_TOKEN, DATA_DIR, HERE, esc, log, send, tg

STATE_FILE = os.path.join(DATA_DIR, "pairs.json")
CONFIG_PATHS = [os.path.join(DATA_DIR, "pairs_config.json"), os.path.join(HERE, "pairs_config.json")]

BTN_NEXT, BTN_PLAN, BTN_SEND, BTN_STATS = "▶ Дальше", "🗒 Сценарий", "📣 Рассылка", "📊 Статистика"
BTN_CARD, BTN_NOW, BTN_MAP = "📝 Моя карточка", "ℹ️ Что сейчас", "📍 Столы"
AUD = {"all": "Всем", "part": "Только участникам", "staff": "Помощникам и организаторам"}
PENDING = {}  # chat -> чего бот ждёт: имя, номер пары, сообщение для рассылки, текст отзыва


def load_config():
    for p in CONFIG_PATHS:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    raise SystemExit("Нет pairs_config.json")


CFG = load_config()
NST = len(CFG["stations"])


def fresh_state():
    return {"users": {}, "step": -1, "round": 0, "round_at": None, "alerts": [], "winners": []}


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return fresh_state()


def save_state():
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(S, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


S = load_state()


# ---------- сценарий вечера ----------
def build_steps():
    steps = [("welcome", 0, "Приветствие и правила")]
    for r in range(1, NST + 1):
        steps.append(("round", r, f"Станция {r} из {NST}"))
        if r == CFG.get("break_after"):
            steps.append(("break", 0, "Перерыв"))
    steps += [("final", 0, "Финал: подбор набора"), ("letters", 0, "Обмен письмами"),
              ("photo", 0, "Фото и образцы наборов"), ("draw", 0, "Розыгрыш"),
              ("feedback", 0, "Отзыв"), ("thanks", 0, "Спасибо")]
    return steps


STEPS = build_steps()


# ---------- помощники ----------
def user(chat):
    return S["users"].get(str(chat))


def is_admin(chat):
    u = user(chat)
    return str(chat) == str(ADMIN_CHAT_ID) or bool(u and u["role"] == "admin")


def ids(role=None):
    return [int(c) for c, u in S["users"].items() if role is None or u["role"] == role]


def admins():
    out = set(ids("admin"))
    if ADMIN_CHAT_ID:
        out.add(int(ADMIN_CHAT_ID))
    return list(out)


def staff():
    return list(set(admins() + ids("helper")))


def everyone():
    return list(set(ids() + admins()))


def kb(rows):
    return {"keyboard": [[{"text": x} for x in r] for r in rows], "resize_keyboard": True}


def ikb(rows):
    return {"inline_keyboard": [[{"text": a, "callback_data": b} for a, b in r] for r in rows]}


def role_kb(chat):
    u = user(chat)
    if is_admin(chat):
        return kb([[BTN_NEXT, BTN_PLAN], [BTN_SEND, BTN_STATS], [BTN_MAP]])
    if u and u["role"] == "helper":
        return kb([[BTN_MAP, BTN_STATS]])
    if u and u["role"] == "part":
        return kb([[BTN_NOW, BTN_CARD]])
    return {"remove_keyboard": True}


def say(chat, text, **extra):
    extra.setdefault("reply_markup", role_kb(chat))
    return send(chat, text, **extra)


def broadcast(targets, text, **extra):
    for c in set(targets):
        send(c, text, **extra)


def who(msg):
    u = msg.get("from", {})
    return " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x) or "без имени"


def pairs_per_table():
    return -(-CFG["pairs"] // NST)  # 30 пар на 10 столов = 3 пары за столом


def table_of(pair, rnd):
    """Номер стола (0..NST-1) пары в раунде rnd: пары начинают с разных столов и идут по кругу."""
    start = (pair - 1) // pairs_per_table()
    return (start + rnd - 1) % NST


def partner(chat):
    u = user(chat)
    for c, v in S["users"].items():
        if v["role"] == "part" and v.get("pair") == u.get("pair") and c != str(chat):
            return v
    return None


# ---------- тексты для участника ----------
def round_text(u, rnd):
    i = table_of(u["pair"], rnd)
    st = CFG["stations"][i]
    text = (f"<b>Шаг {rnd} из {NST}. Стол №{i + 1} «{esc(st['name'])}»</b>\n\n{esc(st['task'])}\n\n"
            f"На задание {CFG['station_minutes']} мин.")
    if st.get("card"):
        text += f"\n\n📝 Запишите сюда ответ партнёра: <i>{esc(st['card'])}</i>"
    return text, i


def card_text(chat):
    u = user(chat)
    p = partner(chat)
    lines = [f"<b>Карточка предпочтений" + (f": {esc(p['name'])}" if p else "") + "</b>"]
    for i, st in enumerate(CFG["stations"]):
        if not st.get("card"):
            continue
        ans = u.get("card", {}).get(str(i))
        lines.append(f"• {esc(st['name'])}: " + (esc(ans) if ans else "—"))
    pick = u.get("pick", {})
    if pick.get("fill") is not None:
        lines.append(f"\n<b>Подборка:</b> {esc(CFG['fillings'][pick['fill']])}"
                     + (f", браслет «{esc(CFG['shades'][pick['shade']])}»" if pick.get("shade") is not None else ""))
    return "\n".join(lines)


def shade_buttons(prefix):
    sh = CFG["shades"]
    return ikb([[(sh[j], f"{prefix}:{j}") for j in range(k, min(k + 2, len(sh)))] for k in range(0, len(sh), 2)])


def fill_buttons():
    return ikb([[(f, f"f:{j}")] for j, f in enumerate(CFG["fillings"])])


def now_text(chat):
    """То, что сейчас актуально для участника: повтор последнего шага."""
    u = user(chat)
    if S["step"] < 0:
        return "Игра ещё не началась. Ведущий скоро даст сигнал."
    kind, rnd, title = STEPS[S["step"]]
    if kind == "round":
        return round_text(u, rnd)[0]
    return {"welcome": CFG["welcome"], "break": CFG["break_text"], "final": CFG["final_text"],
            "letters": CFG["letters_text"], "photo": CFG["photo_text"] + "\n\n" + CFG["order_text"],
            "draw": CFG["draw_text"], "feedback": CFG["feedback_text"], "thanks": CFG["thanks_text"]}.get(kind, title)


def table_map(rnd):
    if rnd < 1:
        return "Станции ещё не начались."
    tables = {}
    for c, u in S["users"].items():
        if u["role"] == "part":
            tables.setdefault(table_of(u["pair"], rnd), set()).add(u["pair"])
    lines = [f"<b>Шаг {rnd}: кто за каким столом</b>"]
    for i, st in enumerate(CFG["stations"]):
        prs = ", ".join(str(x) for x in sorted(tables.get(i, [])))
        lines.append(f"№{i + 1} {esc(st['name'])}: пары {prs or '—'}")
    return "\n".join(lines)


# ---------- шаги ----------
def run_step(chat, i):
    kind, rnd, title = STEPS[i]
    S["step"] = i
    if kind != "round":
        S["round_at"] = None
    parts = ids("part")
    if kind == "welcome":
        broadcast(parts, CFG["welcome"])
    elif kind == "round":
        S["round"], S["round_at"], S["alerts"] = rnd, time.time(), []
        for c in parts:
            text, t = round_text(user(c), rnd)
            st = CFG["stations"][t]
            say(c, text, reply_markup=shade_buttons("e") if st.get("kind") == "shade" else role_kb(c))
        broadcast(staff(), table_map(rnd))
    elif kind == "break":
        broadcast(parts, CFG["break_text"])
    elif kind == "final":
        for c in parts:
            say(c, CFG["final_text"])
            say(c, card_text(c))
            say(c, "Выберите наполнение кружки для партнёра:", reply_markup=fill_buttons())
    elif kind == "letters":
        broadcast(parts, CFG["letters_text"])
    elif kind == "photo":
        broadcast(parts, CFG["photo_text"] + "\n\n" + CFG["order_text"])
    elif kind == "draw":
        broadcast(parts, CFG["draw_text"])
        say(chat, "Нажмите, чтобы бот выбрал победителя случайно:", reply_markup=ikb([[("🎲 Выбрать победителя", "draw")]]))
    elif kind == "feedback":
        for c in parts:
            say(c, CFG["feedback_text"], reply_markup=ikb([[(str(n), f"r:{n}") for n in range(1, 6)]]))
    elif kind == "thanks":
        broadcast(parts, CFG["thanks_text"])
    save_state()
    nxt = STEPS[i + 1][2] if i + 1 < len(STEPS) else "сценарий закончен"
    say(chat, f"Отправлено: <b>{esc(title)}</b> ({len(parts)} участникам).\nДальше: {esc(nxt)}")


def check_timers():
    """Напоминания о времени на станции уходят сами."""
    if not S.get("round_at"):
        return
    passed = (time.time() - S["round_at"]) / 60
    m = CFG["station_minutes"]
    rnd = S["round"]
    if passed >= m - 1 and "1min" not in S["alerts"]:
        S["alerts"].append("1min")
        save_state()
        broadcast(ids("part"), "⏳ Осталась 1 минута. Не забудьте записать ответ партнёра.")
    if passed >= m and "end" not in S["alerts"]:
        S["alerts"].append("end")
        S["round_at"] = None
        save_state()
        if rnd < NST:
            for c in ids("part"):
                nt = table_of(user(c)["pair"], rnd + 1)
                say(c, f"🔔 Время! Переходите к столу №{nt + 1} «{esc(CFG['stations'][nt]['name'])}». "
                       f"На переход {CFG['transfer_minutes']} мин.")
        else:
            broadcast(ids("part"), "🔔 Время! Последняя станция пройдена.")
        nxt = STEPS[S["step"] + 1][2] if S["step"] + 1 < len(STEPS) else "конец"
        broadcast(admins(), f"Шаг {rnd} закончен. Когда все пересядут, нажмите «▶ Дальше» ({esc(nxt)}).")


def stats_text():
    parts = [u for u in S["users"].values() if u["role"] == "part"]
    pairs = {}
    for u in parts:
        pairs[u["pair"]] = pairs.get(u["pair"], 0) + 1
    picks = sum(1 for u in parts if u.get("pick", {}).get("shade") is not None)
    notes = sum(len(u.get("card", {})) for u in parts)
    rates = [u["fb"]["rate"] for u in parts if u.get("fb", {}).get("rate")]
    step = STEPS[S["step"]][2] if S["step"] >= 0 else "не начали"
    return (f"<b>Статистика</b>\nСейчас: {esc(step)}\n"
            f"Участников в боте: {len(parts)} из {CFG['pairs'] * 2}\n"
            f"Полных пар: {sum(1 for n in pairs.values() if n >= 2)} из {CFG['pairs']}\n"
            f"Записей в карточках: {notes}\n"
            f"Сохранённых подборок: {picks}\n"
            f"Отзывов: {len(rates)}" + (f", средняя оценка {sum(rates) / len(rates):.1f}" if rates else ""))


# ---------- регистрация ----------
def try_code(chat, msg, text):
    code = re.sub(r"\s", "", text).upper()
    for role, key, title in (("admin", "admin_code", "организатор"), ("helper", "helper_code", "помощник")):
        if CFG.get(key) and code == CFG[key].upper():
            S["users"][str(chat)] = {"role": role, "name": who(msg)}
            save_state()
            PENDING.pop(chat, None)
            say(chat, f"Вы {title}." + (" Ведите вечер кнопкой «▶ Дальше», любое сообщение всем - «📣 Рассылка»."
                                        if role == "admin" else " Кнопка «📍 Столы» покажет, какие пары за каким столом."))
            return True
    return False


def ask_name(chat):
    PENDING[chat] = {"what": "name"}
    send(chat, f"Привет! Это бот игры «{esc(CFG['title'])}» от «Эмбер».\nКак вас зовут?",
         reply_markup={"remove_keyboard": True})


def on_registration(chat, msg, text):
    p = PENDING.get(chat, {})
    if p.get("what") == "name":
        if not text or text.startswith("/"):
            send(chat, "Напишите, пожалуйста, своё имя.")
            return
        PENDING[chat] = {"what": "pair", "name": text[:40]}
        send(chat, f"Приятно познакомиться, {esc(text[:40])}! Какой номер у вашей пары? Его выдали на регистрации "
                   f"(от 1 до {CFG['pairs']}).")
    elif p.get("what") == "pair":
        if not text.isdigit() or not 1 <= int(text) <= CFG["pairs"]:
            send(chat, f"Нужно число от 1 до {CFG['pairs']}.")
            return
        pair = int(text)
        taken = [u for u in S["users"].values() if u["role"] == "part" and u.get("pair") == pair]
        if len(taken) >= 2:
            send(chat, "В этой паре уже двое. Проверьте номер у организаторов.")
            return
        S["users"][str(chat)] = {"role": "part", "name": p["name"], "pair": pair, "card": {}}
        PENDING.pop(chat, None)
        save_state()
        mate = partner(chat)
        say(chat, f"Готово! Вы в паре №{pair}" + (f" с {esc(mate['name'])}" if mate else "") + ".\n\n" + CFG["welcome"])
        if S["step"] >= 0:
            say(chat, now_text(chat))
    else:
        ask_name(chat)


# ---------- кнопки ----------
def on_callback(cq):
    chat = cq["message"]["chat"]["id"]
    data = cq.get("data", "")
    u = user(chat)
    answer = ""
    if data.startswith("b:") and is_admin(chat):
        PENDING[chat] = {"what": "bc", "aud": data[2:]}
        answer = "Жду сообщение"
        send(chat, f"Аудитория: {AUD.get(data[2:], '')}. Отправьте сообщение: текст, фото, видео или голосовое. "
                   "Оно уйдёт как есть. Отмена: /cancel")
    elif data.startswith(("s:", "go:")) and is_admin(chat) and not 0 <= int(data.split(":")[1]) < len(STEPS):
        answer = "Такого шага нет"
    elif data.startswith("s:") and is_admin(chat):
        i = int(data[2:])
        send(chat, f"Отправить шаг «{esc(STEPS[i][2])}»?", reply_markup=ikb([[("Отправить", f"go:{i}"), ("Отмена", "x")]]))
    elif data.startswith("go:") and is_admin(chat):
        run_step(chat, int(data[3:]))
    elif data == "draw" and is_admin(chat):
        pool = [c for c in ids("part") if c not in S["winners"]]
        if not pool:
            answer = "Некого выбирать"
        else:
            w = random.choice(pool)
            S["winners"].append(w)
            save_state()
            wu = user(w)
            broadcast(everyone(), f"🎉 Победитель розыгрыша: <b>{esc(wu['name'])}</b> (пара №{wu['pair']})!")
            say(w, "Это вы! Подойдите к организаторам за призом.")
            say(chat, "Ещё раз?", reply_markup=ikb([[("🎲 Выбрать ещё одного", "draw")]]))
    elif u and u["role"] == "part" and data.startswith("e:"):
        j = int(data[2:])
        i = next((k for k, st in enumerate(CFG["stations"]) if st.get("kind") == "shade"), None)
        if i is not None:
            u.setdefault("card", {})[str(i)] = CFG["shades"][j]
            save_state()
            answer = f"Записано: {CFG['shades'][j]}"
    elif u and u["role"] == "part" and data.startswith("f:"):
        u.setdefault("pick", {})["fill"] = int(data[2:])
        save_state()
        guess = u.get("card", {}).get(str(next((k for k, st in enumerate(CFG["stations"]) if st.get("kind") == "shade"), -1)))
        send(chat, "Теперь оттенок браслета под цвет глаз партнёра"
                   + (f" (в карточке: {esc(guess)})" if guess else "") + ":", reply_markup=shade_buttons("h"))
    elif u and u["role"] == "part" and data.startswith("h:"):
        u.setdefault("pick", {})["shade"] = int(data[2:])
        save_state()
        say(chat, "Подборка сохранена! 🎁\n\n" + card_text(chat) + "\n\n" + esc(CFG["order_text"]))
    elif u and u["role"] == "part" and data.startswith("r:"):
        u["fb"] = {"rate": int(data[2:])}
        save_state()
        PENDING[chat] = {"what": "fb"}
        send(chat, "Спасибо! Если хотите, напишите пару слов: что понравилось, что улучшить.")
    tg("answerCallbackQuery", callback_query_id=cq["id"], text=answer)
    if data.startswith(("e:", "f:", "h:", "r:", "go:", "x")):
        tg("editMessageReplyMarkup", chat_id=chat, message_id=cq["message"]["message_id"],
           reply_markup={"inline_keyboard": []})


# ---------- сообщения ----------
def handle(upd):
    if "callback_query" in upd:
        on_callback(upd["callback_query"])
        return
    msg = upd.get("message")
    if not msg or msg["chat"]["type"] != "private":
        return
    chat = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    u = user(chat)
    pend = PENDING.get(chat, {})

    if cmd == "/cancel":
        PENDING.pop(chat, None)
        say(chat, "Отменено.")
        return
    if cmd in ("/start", "/help"):
        if u or is_admin(chat):
            say(chat, f"Вы в боте «{esc(CFG['title'])}».")
            if u and u["role"] == "part":
                say(chat, now_text(chat))
        else:
            ask_name(chat)
        return
    if is_admin(chat):
        if pend.get("what") == "bc" and not cmd:
            aud = pend["aud"]
            targets = everyone() if aud == "all" else ids("part") if aud == "part" else staff()
            ok = 0
            for c in set(targets):
                if c == chat:
                    continue
                r = tg("copyMessage", chat_id=c, from_chat_id=chat, message_id=msg["message_id"])
                ok += bool(r and r.get("ok"))
            PENDING.pop(chat, None)
            say(chat, f"Отправлено: {ok}.")
            return
        if text == BTN_NEXT:
            if S["step"] + 1 >= len(STEPS):
                say(chat, "Сценарий закончен. Любой шаг можно отправить заново через «🗒 Сценарий».")
            else:
                run_step(chat, S["step"] + 1)
            return
        if text == BTN_PLAN:
            rows = [[(("✅ " if k <= S["step"] else "") + title, f"s:{k}")] for k, (_, _, title) in enumerate(STEPS)]
            say(chat, "Сценарий вечера. Нажмите на шаг, чтобы отправить его (можно повторить или перескочить):",
                reply_markup=ikb(rows))
            return
        if text == BTN_SEND:
            say(chat, "Кому отправить?", reply_markup=ikb([[(v, f"b:{k}")] for k, v in AUD.items()]))
            return
        if cmd == "/reset":
            if text.lower().endswith("да"):
                users = S["users"]
                S.clear()
                S.update(fresh_state())
                S["users"] = users
                save_state()
                say(chat, "Вечер сброшен на начало, участники остались.")
            else:
                say(chat, "Сбросить вечер на начало? Участники останутся. Подтвердите: /reset да")
            return
    if u and u["role"] in ("admin", "helper") or is_admin(chat):
        if text == BTN_STATS:
            say(chat, stats_text())
        elif text == BTN_MAP:
            say(chat, table_map(S["round"]))
        elif text and not try_code(chat, msg, text):
            say(chat, "Кнопки внизу: «📍 Столы» и «📊 Статистика».")
        return
    if not u:
        if text and try_code(chat, msg, text):
            return
        on_registration(chat, msg, text)
        return
    # участник
    if text == BTN_NOW:
        say(chat, now_text(chat))
    elif text == BTN_CARD:
        say(chat, card_text(chat))
    elif pend.get("what") == "fb" and text:
        u.setdefault("fb", {})["text"] = text[:1000]
        PENDING.pop(chat, None)
        save_state()
        say(chat, "Спасибо за отзыв! 🧡")
    elif text and not cmd:
        if S["step"] >= 0 and STEPS[S["step"]][0] == "round":
            i = table_of(u["pair"], S["round"])
            st = CFG["stations"][i]
            if st.get("card"):
                old = u.setdefault("card", {}).get(str(i))
                u["card"][str(i)] = (old + "; " if old else "") + text[:500]
                save_state()
                say(chat, f"Записал в карточку: «{esc(st['name'])}». Можно дописать ещё.")
            else:
                say(chat, "На этой станции записывать ничего не нужно - просто выполняйте задание.")
        else:
            say(chat, "Ответы партнёра записываются во время станций. Сейчас: " + now_text(chat))


def main():
    if not BOT_TOKEN:
        raise SystemExit("Нет BOT_TOKEN")
    tg("deleteWebhook", drop_pending_updates=False)
    me = tg("getMe")
    if me and me.get("ok"):
        log("«10 шагов навстречу» запущен:", "@" + me["result"]["username"])
    tg("setChatMenuButton", menu_button={"type": "commands"})
    tg("setMyCommands", commands=[{"command": "start", "description": "Начать"}])
    offset = 0
    while True:
        res = tg("getUpdates", offset=offset, timeout=5, allowed_updates=["message", "callback_query"])
        if not res or not res.get("ok"):
            time.sleep(3)
        else:
            for upd in res["result"]:
                offset = upd["update_id"] + 1
                try:
                    handle(upd)
                except Exception as e:
                    log("Ошибка обработки:", repr(e))
        try:
            check_timers()
        except Exception as e:
            log("Ошибка таймера:", repr(e))
