"""Бот вечера «С первого взгляда» («Эмбер» × «Драгоценная душа»).

Работает по умолчанию (BOT_MODE=meet). Другие режимы: pairs, quest, shop.

Гость регистрируется по QR (/start и имя) и получает номер и группу: Искра, Звезда, Луна, Снежинка.
Организатор ведёт вечер кнопкой «▶ Дальше»: бот рассылает станции по маршрутам групп, сам даёт
сигнал перехода, собирает ответы, в начале игры раздаёт каждому чужую анонимную анкету из его
группы, проверяет догадки по игровым кодам (две попытки) и в конце раскрывает анкеты.
«📣 Рассылка» отправляет любое сообщение всем, одной группе или записавшимся заранее.
"""
import json
import os
import random
import re
import time

from bot import ADMIN_CHAT_ID, BOT_TOKEN, DATA_DIR, HERE, REG_FILE, esc, log, send, tg

STATE_FILE = os.path.join(DATA_DIR, "meet.json")
CONFIG_PATHS = [os.path.join(DATA_DIR, "meet_config.json"), os.path.join(HERE, "meet_config.json")]

BTN_NEXT, BTN_PLAN, BTN_SEND, BTN_STATS = "▶ Дальше", "🗒 Сценарий", "📣 Рассылка", "📊 Статистика"
BTN_FORM, BTN_CODE, BTN_NOW = "📝 Моя анкета", "🪪 Мой код", "ℹ️ Что сейчас"
PENDING = {}  # chat -> {"what": "name" | "bc", ...}


def load_config():
    for p in CONFIG_PATHS:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    raise SystemExit("Нет meet_config.json")


CFG = load_config()
GROUPS = CFG["groups"]
Q = CFG["questions"]
ALL_Q = [q for st in CFG["stations"].values() for q in st["qs"]]


def fresh_state():
    return {"users": {}, "step": -1, "slot": 0, "timer_at": None, "timer_kind": "", "alerts": [],
            "dealt": False, "revealed": False}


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

STEPS = [("welcome", 0, "Сбор гостей: приветствие"), ("groups", 0, "Распределение по группам")]
STEPS += [("slot", n, f"Станции: круг {n} из 4") for n in range(1, 5)]
STEPS += [("break", 0, "Перерыв"), ("deal", 0, "Правила игры и выдача анкет"),
          ("round1", 0, "Раунд 1 «Подарок с характером»"), ("round2", 0, "Раунд 2 «Идеальный декабрь»"),
          ("search", 0, "Свободный поиск (14 мин)"), ("reveal", 0, "Раскрытие анкет"),
          ("wishes", 0, "Пожелания из шапки"), ("thanks", 0, "Благодарность и общее фото")]


# ---------- помощники ----------
def user(chat):
    return S["users"].get(str(chat))


def is_admin(chat):
    u = user(chat)
    return str(chat) == str(ADMIN_CHAT_ID) or bool(u and u["role"] == "admin")


def guests(group=None, present=True):
    return [int(c) for c, u in S["users"].items() if u["role"] == "guest"
            and (group is None or u["group"] == group) and (not present or not u.get("left"))]


def admins():
    out = set(int(c) for c, u in S["users"].items() if u["role"] == "admin")
    if ADMIN_CHAT_ID:
        out.add(int(ADMIN_CHAT_ID))
    return list(out)


def tag(u):
    return f"{u['group']}-{u['num']}"


def find_tag(text):
    m = re.match(r"^\s*(\S+)\s*[- ]\s*(\d+)\s*$", text or "")
    if not m:
        return None
    g = next((x for x in GROUPS if x.lower() == m.group(1).lower()), None)
    for c, u in S["users"].items():
        if u["role"] == "guest" and u["group"] == g and u["num"] == int(m.group(2)):
            return int(c)
    return None


def kb(rows):
    return {"keyboard": [[{"text": x} for x in r] for r in rows], "resize_keyboard": True}


def ikb(rows):
    return {"inline_keyboard": [[{"text": a, "callback_data": b} for a, b in r] for r in rows]}


def role_kb(chat):
    u = user(chat)
    if is_admin(chat):
        return kb([[BTN_NEXT, BTN_PLAN], [BTN_SEND, BTN_STATS]])
    if u and u["role"] == "guest":
        return kb([[BTN_NOW, BTN_FORM], [BTN_CODE]]) if S["dealt"] else kb([[BTN_NOW, BTN_FORM]])
    return {"remove_keyboard": True}


def say(chat, text, **extra):
    extra.setdefault("reply_markup", role_kb(chat))
    return send(chat, text, **extra)


def broadcast(targets, text, **extra):
    for c in set(targets):
        say(c, text, **extra)


def answered(u):
    return sum(1 for q in ALL_Q if u.get("ans", {}).get(q))


def station_of(group, slot):
    return CFG["routes"][group][slot - 1]


def mini_group(num, rnd):
    """Мини-группы по 5 человек; во втором раунде состав меняется, как в плане."""
    k = num - 1
    if rnd == 1:
        return k // 5 + 1
    pos = k % 5
    return pos + 1 if pos < 4 else (k // 5) % 4 + 1


# ---------- вопросы ----------
def ask_next(chat, qs=None):
    """Задаёт следующий неотвеченный вопрос из списка (или из всей анкеты)."""
    u = user(chat)
    if S["dealt"]:
        u.pop("asking", None)
        return False
    for q in qs or ALL_Q:
        if not u.get("ans", {}).get(q):
            u["asking"] = q
            save_state()
            opts = Q[q]["opts"]
            rows = [[(o, f"a:{q}:{i}") for i, o in enumerate(opts[k:k + 2], start=k)] for k in range(0, len(opts), 2)]
            send(chat, "❓ " + esc(Q[q]["q"]) + ("\n<i>Можно выбрать кнопку или написать свой вариант.</i>" if opts else ""),
                 reply_markup=ikb(rows) if rows else role_kb(chat))
            return True
    u.pop("asking", None)
    save_state()
    return False


def save_answer(chat, q, value):
    u = user(chat)
    u.setdefault("ans", {})[q] = value[:60]
    u.pop("asking", None)
    save_state()
    station_qs = next((st["qs"] for st in CFG["stations"].values() if q in st["qs"]), None)
    if not ask_next(chat, station_qs):
        say(chat, "Ответы сохранены ✅")


def form_text(u, anonymous=False):
    a = u.get("ans", {})
    def v(q):
        return esc(a.get(q) or "—")
    head = "<b>Твой загадочный человек</b>" if anonymous else f"<b>Ваша анкета ({esc(tag(u))})</b>"
    return (f"{head}\nГлаза: {v('eye')}, оттенок: {v('eye2')}\nУкрашения: {v('style')}, {v('metal')}\n"
            f"Аромат: {v('aroma')}\nПодарок: {v('gift')}\nНовый год: {v('ny')}; ассоциация - {v('word')}")


# ---------- игра ----------
def deal():
    """Каждый получает анкету следующего по кругу участника своей группы (свою получить нельзя)."""
    report = []
    for g in GROUPS:
        ok = [c for c in guests(g) if answered(user(c)) >= CFG.get("min_answers", 4)]
        weak = [c for c in guests(g) if c not in ok]
        for c in weak:
            user(c)["target"] = None
            say(c, "Ваша анкета почти пустая, поэтому анкету для поиска бот не выдал. Подойдите к организатору - он поможет.")
        if len(ok) < 2:
            report.append(f"{g}: в игре {len(ok)}, раздать нельзя")
            continue
        random.shuffle(ok)
        for i, c in enumerate(ok):
            u = user(c)
            u.update(target=ok[(i + 1) % len(ok)], tries=0, found=False)
        report.append(f"{g}: в игре {len(ok)}" + (f", без анкеты {len(weak)}: "
                                                   + ", ".join(tag(user(c)) for c in weak) if weak else ""))
    S["dealt"] = True
    save_state()
    for c in guests():
        u = user(c)
        if u.get("target"):
            say(c, CFG["rules"])
            say(c, form_text(user(u["target"]), anonymous=True))
            say(c, f"🪪 Ваш игровой код: <b>{u['code']}</b>\nНазовите его тому, кто вас нашёл, только если он угадал.")
    return "\n".join(report)


def holder_of(chat):
    return next((int(c) for c, u in S["users"].items() if u.get("target") == chat and not u.get("left")), None)


def mark_left(chat):
    """Гость ушёл: тот, кто искал его, получает анкету следующего по кругу."""
    u = user(chat)
    u["left"] = True
    h = holder_of(chat)
    nxt = u.get("target")
    u["target"] = None
    if h is not None:
        hu = user(h)
        if nxt and nxt != h:
            hu.update(target=nxt, tries=0, found=False)
            save_state()
            say(h, "Человек из вашей анкеты ушёл. Вот новая анкета:")
            say(h, form_text(user(nxt), anonymous=True))
        else:
            hu["target"] = None
            save_state()
            say(h, "Человек из вашей анкеты ушёл. Подойдите к организатору - он поможет.")
    save_state()
    return h


def on_guess(chat, code):
    u = user(chat)
    if not u.get("target"):
        say(chat, "У вас нет анкеты для поиска. Подойдите к организатору.")
        return
    if u.get("found"):
        say(chat, "Вы уже нашли своего человека 🙂 Знакомьтесь с остальными!")
        return
    if u.get("tries", 0) >= 2:
        say(chat, "Попытки закончились. Подойдите к организатору - он поможет.")
        return
    t = user(u["target"])
    if code == t["code"]:
        u["found"] = True
        save_state()
        say(chat, f"🎉 Да! Вы нашли своего человека - это участник {esc(tag(t))}. Познакомьтесь поближе!")
        say(u["target"], f"🎉 Вас нашли! Вас искал участник {esc(tag(u))}.")
        return
    u["tries"] = u.get("tries", 0) + 1
    save_state()
    if u["tries"] >= 2:
        say(chat, "Не угадали, и попытки закончились. Подойдите к организатору - он поможет.")
        broadcast(admins(), f"{esc(tag(u))} не угадал(а) за 2 попытки. Его человек: {esc(tag(t))}.")
    else:
        say(chat, "Это не тот человек (или код с ошибкой). Осталась одна попытка.")


# ---------- шаги вечера ----------
def run_step(chat, i):
    kind, n, title = STEPS[i]
    S["step"] = i
    S["timer_at"], S["alerts"] = None, []
    everyone = guests()
    if kind == "welcome":
        broadcast(everyone, CFG["welcome"])
    elif kind == "groups":
        for c in everyone:
            u = user(c)
            route = " → ".join(CFG["stations"][s]["name"] for s in CFG["routes"][u["group"]])
            say(c, f"Ваша группа: <b>{esc(u['group'])}</b>, номер {esc(tag(u))}.\nМаршрут по станциям: {esc(route)}.\n"
                   "На каждой станции 11 минут. Сохраняйте ответы в боте - они ещё пригодятся вам сегодня!")
    elif kind == "slot":
        S["slot"], S["timer_at"], S["timer_kind"] = n, time.time(), "slot"
        for c in everyone:
            st = CFG["stations"][station_of(user(c)["group"], n)]
            say(c, f"<b>Станция {n} из 4: «{esc(st['name'])}»</b>" + (f" / {esc(st['brand'])}" if st["brand"] else "")
                   + f"\n\n{esc(st['text'])}")
            ask_next(c, st["qs"])
    elif kind == "break":
        for c in everyone:
            say(c, CFG["break_text"])
            if answered(user(c)) < len(ALL_Q):
                say(c, "В вашей анкете есть пустые ответы - допишите их сейчас, это важно для игры.")
                ask_next(c)
    elif kind == "deal":
        report = deal()
        say(chat, "Анкеты разданы.\n" + esc(report))
    elif kind in ("round1", "round2"):
        rnd = 1 if kind == "round1" else 2
        for c in everyone:
            say(c, CFG[kind] + f"\n\nВаша мини-группа: <b>{mini_group(user(c)['num'], rnd)}</b>")
    elif kind == "search":
        S["timer_at"], S["timer_kind"] = time.time(), "search"
        broadcast(everyone, CFG["search"])
    elif kind == "reveal":
        S["revealed"] = True
        lost = []
        for c in everyone:
            u = user(c)
            say(c, CFG["reveal_intro"])
            if u.get("target") and not u.get("found"):
                t = user(u["target"])
                say(c, f"Ваша анкета принадлежит участнику <b>{esc(tag(t))}</b>. Организаторы помогут вам встретиться.")
                lost.append(f"{tag(u)} ищет {tag(t)}")
        say(chat, "Не нашли своего человека:\n" + esc("\n".join(lost) or "все нашли 🎉"))
    elif kind in ("wishes", "thanks"):
        broadcast(everyone, CFG[kind])
    save_state()
    nxt = STEPS[i + 1][2] if i + 1 < len(STEPS) else "сценарий закончен"
    say(chat, f"Отправлено: <b>{esc(title)}</b> ({len(everyone)} гостям).\nДальше: {esc(nxt)}")


def check_timers():
    if not S.get("timer_at"):
        return
    passed = (time.time() - S["timer_at"]) / 60
    if S["timer_kind"] == "slot":
        m = CFG["slot_minutes"]
        if passed >= m - 2 and "1min" not in S["alerts"]:
            S["alerts"].append("1min")
            save_state()
            broadcast(guests(), "⏳ Осталась 1 минута. Проверьте, что ответы сохранены.")
        if passed >= m - 1 and "end" not in S["alerts"]:
            S["alerts"].append("end")
            S["timer_at"] = None
            save_state()
            n = S["slot"]
            for c in guests():
                u = user(c)
                if n < 4:
                    st = CFG["stations"][station_of(u["group"], n + 1)]
                    say(c, "🔔 " + CFG["signal"] + f"\nСледующая станция: «{esc(st['name'])}».")
                else:
                    say(c, "🔔 Станции пройдены! Скоро перерыв.")
            broadcast(admins(), f"Круг {n} закончен, сигнал отправлен. Через минуту нажмите «▶ Дальше».")
    elif S["timer_kind"] == "search":
        m = CFG["search_minutes"]
        if passed >= m - 4 and "4min" not in S["alerts"]:
            S["alerts"].append("4min")
            save_state()
            broadcast([c for c in guests() if not user(c).get("found")], "⏳ Осталось 4 минуты поиска!")
        if passed >= m and "end" not in S["alerts"]:
            S["alerts"].append("end")
            S["timer_at"] = None
            save_state()
            broadcast(guests(), "🔔 Время поиска вышло!")
            broadcast(admins(), "Поиск закончен. Дальше: раскрытие анкет.")


def stats_text():
    lines = ["<b>Статистика</b>", "Сейчас: " + esc(STEPS[S["step"]][2] if S["step"] >= 0 else "не начали")]
    for g in GROUPS:
        gs = [user(c) for c in guests(g)]
        full = sum(1 for u in gs if answered(u) >= len(ALL_Q))
        found = sum(1 for u in gs if u.get("found"))
        lines.append(f"{esc(g)}: {len(gs)} чел., полных анкет {full}" + (f", нашли {found}" if S["dealt"] else ""))
    lines.append(f"Ушли: {sum(1 for u in S['users'].values() if u.get('left'))}")
    lines.append("\n/missing - у кого пустые ответы, /who Луна-5 - анкета гостя, /left Луна-5 - гость ушёл")
    return "\n".join(lines)


# ---------- рассылка ----------
def audience_rows():
    rows = [[("Всем гостям", "b:all")]] + [[(f"Группе «{g}»", f"b:g{i}")] for i, g in enumerate(GROUPS)]
    rows += [[("Записавшимся заранее", "b:pre")], [("Организаторам", "b:org")]]
    return rows


def audience(key):
    if key == "all":
        return guests()
    if key.startswith("g"):
        return guests(GROUPS[int(key[1:])])
    if key == "org":
        return admins()
    if key == "pre":
        try:
            with open(REG_FILE, encoding="utf-8") as f:
                return [r["user_id"] for r in json.load(f) if not r.get("cancelled") and r.get("user_id")]
        except (OSError, ValueError):
            return []
    return []


# ---------- обработка ----------
def on_callback(cq):
    chat = cq["message"]["chat"]["id"]
    data = cq.get("data", "")
    u = user(chat)
    note = ""
    if data.startswith("a:") and u and u["role"] == "guest":
        _, q, i = data.split(":")
        if S["dealt"]:
            note = "Анкеты уже закрыты"
        elif q in Q:
            note = "Сохранено"
            tg("editMessageReplyMarkup", chat_id=chat, message_id=cq["message"]["message_id"],
               reply_markup={"inline_keyboard": []})
            save_answer(chat, q, Q[q]["opts"][int(i)])
    elif is_admin(chat) and data.startswith("b:"):
        PENDING[chat] = {"what": "bc", "aud": data[2:]}
        note = "Жду сообщение"
        send(chat, f"Получателей: {len(audience(data[2:]))}. Отправьте сообщение: текст, фото, видео или голосовое - "
                   "оно уйдёт как есть. Отмена: /cancel")
    elif is_admin(chat) and data.startswith("s:") and 0 <= int(data[2:]) < len(STEPS):
        i = int(data[2:])
        send(chat, f"Отправить шаг «{esc(STEPS[i][2])}»?", reply_markup=ikb([[("Отправить", f"go:{i}"), ("Отмена", "x")]]))
    elif is_admin(chat) and data.startswith("go:") and 0 <= int(data[3:]) < len(STEPS):
        tg("editMessageReplyMarkup", chat_id=chat, message_id=cq["message"]["message_id"], reply_markup={"inline_keyboard": []})
        run_step(chat, int(data[3:]))
    elif data == "x":
        tg("editMessageReplyMarkup", chat_id=chat, message_id=cq["message"]["message_id"], reply_markup={"inline_keyboard": []})
    tg("answerCallbackQuery", callback_query_id=cq["id"], text=note)


def register(chat, name):
    counts = {g: len([1 for x in S["users"].values() if x["role"] == "guest" and x["group"] == g]) for g in GROUPS}
    g = min(GROUPS, key=lambda x: (counts[x], GROUPS.index(x)))
    used = {x.get("code") for x in S["users"].values()}
    code = next(c for c in (str(random.randint(100, 999)) for _ in range(10000)) if c not in used)
    S["users"][str(chat)] = {"role": "guest", "name": name[:40], "group": g, "num": counts[g] + 1, "code": code, "ans": {}}
    save_state()
    u = user(chat)
    say(chat, f"Готово, {esc(u['name'])}! Ваш номер: <b>{esc(tag(u))}</b>, группа <b>«{esc(g)}»</b>.\n\n" + CFG["welcome"])
    if 0 <= S["step"]:
        say(chat, now_text(chat))


def now_text(chat):
    u = user(chat)
    if S["step"] < 0:
        return "Программа скоро начнётся."
    kind, n, title = STEPS[S["step"]]
    if kind == "slot":
        st = CFG["stations"][station_of(u["group"], n)]
        return f"Сейчас станция «{esc(st['name'])}». {esc(st['text'])}"
    if kind in ("round1", "round2"):
        return CFG[kind] + f"\n\nВаша мини-группа: {mini_group(u['num'], 1 if kind == 'round1' else 2)}"
    key = {"welcome": "welcome", "break": "break_text", "deal": "rules", "search": "search",
           "reveal": "reveal_intro", "wishes": "wishes", "thanks": "thanks"}.get(kind)
    return CFG[key] if key else esc(title)


def admin_command(chat, cmd, arg):
    if cmd == "/missing":
        lines = []
        for g in GROUPS:
            miss = [f"{tag(user(c))} ({esc(user(c)['name'])}): {len(ALL_Q) - answered(user(c))}"
                    for c in guests(g) if answered(user(c)) < len(ALL_Q)]
            lines.append(f"<b>{esc(g)}</b>: " + (", ".join(miss) or "все заполнили"))
        say(chat, "Не хватает ответов:\n" + "\n".join(lines))
    elif cmd in ("/who", "/left"):
        c = find_tag(arg)
        if not c:
            say(chat, f"Не нашёл гостя. Формат: {cmd} Луна-5")
            return
        u = user(c)
        if cmd == "/left":
            h = mark_left(c)
            say(chat, f"{esc(tag(u))} отмечен(а) ушедшим." + (f" Искавший его {esc(tag(user(h)))} получил новую анкету "
                                                             "или направлен к организатору." if h else ""))
        else:
            t = user(u["target"]) if u.get("target") else None
            h = holder_of(c)
            say(chat, f"<b>{esc(tag(u))}</b>, {esc(u['name'])}, код {u['code']}" + (" (ушёл)" if u.get("left") else "")
                      + "\n" + form_text(u).split("\n", 1)[1]
                      + (f"\nИщет: {esc(tag(t))}" + (" - нашёл" if u.get('found') else f", попыток {u.get('tries', 0)}/2")
                         if t else "")
                      + (f"\nЕго ищет: {esc(tag(user(h)))}" if h else ""))
    elif cmd == "/reset":
        if arg.strip().lower() == "да":
            keep = {c: u for c, u in S["users"].items() if u["role"] == "admin"}
            S.clear()
            S.update(fresh_state())
            S["users"] = keep
            save_state()
            say(chat, "Всё сброшено: гости и ответы удалены, организаторы остались.")
        else:
            say(chat, "Это удалит всех гостей и ответы (например, после пробного прогона). Подтвердите: /reset да")
    else:
        return False
    return True


def handle(upd):
    if "callback_query" in upd:
        on_callback(upd["callback_query"])
        return
    msg = upd.get("message")
    if not msg or msg["chat"]["type"] != "private":
        return
    chat = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    cmd, _, arg = text.partition(" ") if text.startswith("/") else ("", "", "")
    cmd = cmd.split("@")[0].lower()
    u = user(chat)
    pend = PENDING.get(chat, {})

    if cmd == "/cancel":
        PENDING.pop(chat, None)
        say(chat, "Отменено.")
        return
    if cmd in ("/start", "/help"):
        if is_admin(chat):
            say(chat, "Вы организатор. «▶ Дальше» - следующий шаг вечера, «🗒 Сценарий» - любой шаг, "
                      "«📣 Рассылка» - любое сообщение, «📊 Статистика» - группы и команды для гостей.")
        elif u:
            say(chat, f"Вы {esc(tag(u))}, группа «{esc(u['group'])}».\n" + now_text(chat))
        else:
            PENDING[chat] = {"what": "name"}
            send(chat, f"Привет! Это бот вечера «{esc(CFG['title'])}» от «Эмбер» и «Драгоценной души».\n"
                       "Как вас зовут?", reply_markup={"remove_keyboard": True})
        return
    if is_admin(chat):
        if pend.get("what") == "bc" and not cmd:
            ok = 0
            for c in set(audience(pend["aud"])):
                if c != chat:
                    r = tg("copyMessage", chat_id=c, from_chat_id=chat, message_id=msg["message_id"])
                    ok += bool(r and r.get("ok"))
            PENDING.pop(chat, None)
            say(chat, f"Отправлено: {ok}.")
        elif text == BTN_NEXT:
            if S["step"] + 1 < len(STEPS):
                run_step(chat, S["step"] + 1)
            else:
                say(chat, "Сценарий закончен. Любой шаг можно отправить снова через «🗒 Сценарий».")
        elif text == BTN_PLAN:
            say(chat, "Сценарий вечера. Нажмите на шаг, чтобы отправить его:",
                reply_markup=ikb([[(("✅ " if k <= S["step"] else "") + t, f"s:{k}")] for k, (_, _, t) in enumerate(STEPS)]))
        elif text == BTN_SEND:
            say(chat, "Кому отправить?", reply_markup=ikb(audience_rows()))
        elif text == BTN_STATS:
            say(chat, stats_text())
        elif cmd and admin_command(chat, cmd, arg):
            pass
        else:
            say(chat, "Кнопки организатора внизу.")
        return
    if not u:
        if text and re.sub(r"\s", "", text).upper() == CFG["admin_code"].upper():
            S["users"][str(chat)] = {"role": "admin", "name": msg.get("from", {}).get("first_name", "")}
            PENDING.pop(chat, None)
            save_state()
            say(chat, "Вы организатор. Ведите вечер кнопкой «▶ Дальше».")
        elif pend.get("what") == "name" and text and not cmd:
            PENDING.pop(chat, None)
            register(chat, text)
        else:
            PENDING[chat] = {"what": "name"}
            send(chat, "Чтобы зарегистрироваться, напишите своё имя.")
        return
    # гость
    if text == BTN_NOW:
        say(chat, now_text(chat))
    elif text == BTN_FORM:
        say(chat, form_text(u))
        if not S["dealt"]:
            ask_next(chat)
    elif text == BTN_CODE:
        say(chat, f"🪪 Ваш игровой код: <b>{u['code']}</b>. Говорите его только тому, кто вас правильно нашёл.")
    elif u.get("asking") and text and not cmd and not S["dealt"]:
        save_answer(chat, u["asking"], text)
    elif S["dealt"] and re.fullmatch(r"\d{3}", text):
        on_guess(chat, text)
    elif S["dealt"]:
        say(chat, "Чтобы проверить догадку, отправьте игровой код человека (3 цифры).")
    else:
        say(chat, "Ответы на вопросы станций придут сюда. Заполнить пропущенное: «📝 Моя анкета».")


def main():
    if not BOT_TOKEN:
        raise SystemExit("Нет BOT_TOKEN")
    tg("deleteWebhook", drop_pending_updates=False)
    me = tg("getMe")
    if me and me.get("ok"):
        log("«С первого взгляда» запущен:", "@" + me["result"]["username"])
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
