"""Режим квеста «В поисках тепла» для бота Эмбер.

Включается переменной окружения BOT_MODE=quest. Магазин и запись на «Раскрой меня»
в этом режиме не работают, а при BOT_MODE=shop (или без переменной) бот снова магазин.

Роли: капитан команды, сопровождающий команды, организатор (ADMIN_CHAT_ID или admin_code).
Очки: +1 за каждое выполненное задание (до 6), +1 за каждый неистраченный уголёк (до 3),
+3 за лучший набор в «Битве наборов». При равенстве очков выше команда с меньшим временем.
"""
import json
import os
import re
import time

from bot import ADMIN_CHAT_ID, BOT_TOKEN, DATA_DIR, HERE, esc, log, send, tg

STATE_FILE = os.path.join(DATA_DIR, "quest.json")
# Настоящие ответы держим на сервере в data/quest_config.json: репозиторий открытый,
# и ответы из него могли бы увидеть игроки. Файл в репозитории - только образец.
CONFIG_PATHS = [os.path.join(DATA_DIR, "quest_config.json"), os.path.join(HERE, "quest_config.json")]

TASKS = ("cipher", "photo")
BTN_TASK, BTN_HINT, BTN_SCORE, BTN_TEAM = "ℹ️ Задание", "💡 Подсказка", "📊 Счёт", "👥 Моя команда"


# ---------- данные ----------
def load_config():
    for p in CONFIG_PATHS:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    raise SystemExit("Нет quest_config.json")


CFG = load_config()


def fresh_state():
    return {"users": {}, "started": None, "vote": {"open": False, "votes": {}, "done": False},
            "reviews": {}, "teams": {t: {"stage": 0, "done": {}, "coals": CFG.get("coals", 3), "hinted": [],
                                         "penalty": 0, "finish": None, "code_ok": False, "bonus": 0, "adj": 0}
                                     for t in CFG["teams"]}}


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


# ---------- помощники ----------
def norm(s):
    s = (s or "").lower().replace("ё", "е")
    return re.sub(r"[^0-9a-zа-я]", "", s)


def team_cfg(t):
    return CFG["teams"][t]


def tname(t):
    return team_cfg(t)["name"]


def pname(p):
    return CFG["points"][p]["name"]


def user(chat):
    return S["users"].get(str(chat))


def is_admin(chat):
    u = user(chat)
    return str(chat) == str(ADMIN_CHAT_ID) or (u and u["role"] == "admin")


def members(team=None, role=None):
    return [int(c) for c, u in S["users"].items()
            if (team is None or u.get("team") == team) and (role is None or u["role"] == role)]


def admins():
    ids = set(members(role="admin"))
    if ADMIN_CHAT_ID:
        ids.add(int(ADMIN_CHAT_ID))
    return list(ids)


def everyone():
    return list(set(members() + admins()))


def fmt_dur(sec):
    sec = max(0, int(sec))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def elapsed(t):
    st = S["teams"][t]
    if not S["started"]:
        return 0
    end = st["finish"] or time.time()
    return end - S["started"] + st["penalty"]


def tasks_done(t):
    return sum(len(v) for v in S["teams"][t]["done"].values())


def total(t):
    st = S["teams"][t]
    return tasks_done(t) + st["coals"] + st["bonus"] + st["adj"]


def code_of(t):
    tc = team_cfg(t)
    return "".join(tc["digits"][p] for p in tc["route"])


def current(t):
    """(точка, задание) или (None, None), если маршрут пройден."""
    st, route = S["teams"][t], team_cfg(t)["route"]
    if st["stage"] >= len(route):
        return None, None
    p = route[st["stage"]]
    for task in TASKS:
        if task not in st["done"].get(p, []):
            return p, task
    return p, None


def kb(rows):
    return {"keyboard": [[{"text": x} for x in r] for r in rows], "resize_keyboard": True}


def ikb(rows):
    return {"inline_keyboard": [[{"text": a, "callback_data": b} for a, b in r] for r in rows]}


def role_kb(chat):
    u = user(chat)
    if u and u["role"] == "captain":
        return kb([[BTN_TASK, BTN_HINT], [BTN_SCORE]])
    if u and u["role"] == "guide":
        return kb([[BTN_TEAM, BTN_SCORE]])
    return kb([[BTN_SCORE]])


def say(chat, text, **extra):
    extra.setdefault("reply_markup", role_kb(chat))
    return send(chat, text, **extra)


def broadcast(ids, text, **extra):
    for c in set(ids):
        send(c, text, **extra)


def notify_team(t, text):
    broadcast(members(team=t), text)


def staff_feed(text):
    """Ленту хода игры видят организаторы и все сопровождающие."""
    broadcast(admins() + members(role="guide"), text)


# ---------- тексты заданий ----------
def task_text(t):
    p, task = current(t)
    st = S["teams"][t]
    if p is None:
        if st["code_ok"]:
            return "Маршрут пройден, код верный. Открывайте коробку «Эмбер» и собирайте набор для «Битвы наборов»."
        return (f"Маршрут пройден. Идите к финалу: {esc(CFG['final_place'])}.\n"
                "Соберите трёхзначный код из цифр в том порядке, в каком вы их получали, и отправьте сюда.")
    pc = CFG["points"][p]
    n = st["stage"] + 1
    head = (f"<b>Точка {n} из {len(team_cfg(t)['route'])}: {esc(pc['name'])}</b>\n"
            f"Здесь вы узнаёте: {esc(pc['part'])} получателя «{esc(team_cfg(t)['recipient'])}».\n\n")
    if task == "cipher":
        return head + "<b>Задание 1.</b> " + esc(pc["cipher"])
    return head + "<b>Задание 2.</b> " + esc(pc["photo"])


def send_task(t):
    for c in members(team=t, role="captain"):
        say(c, task_text(t))


# ---------- вход по коду ----------
def try_join(chat, msg, text):
    code = norm(text)
    if CFG.get("admin_code") and code == norm(CFG["admin_code"]):
        S["users"][str(chat)] = {"role": "admin", "name": who(msg)}
        save_state()
        say(chat, "Вы организатор. Команды: /go старт, /score счёт, /teams кто в игре, /vote «Битва наборов», "
                  "/endvote итог голосования, /accept N зачесть текущее задание команде N, /bonus N ±k, "
                  "/msg текст всем, /results итоги всем, /reset да - сбросить игру.")
        return True
    for t, tc in CFG["teams"].items():
        for role, key in (("captain", "captain_code"), ("guide", "guide_code")):
            if code == norm(tc[key]):
                S["users"][str(chat)] = {"role": role, "team": t, "name": who(msg)}
                save_state()
                if role == "captain":
                    say(chat, f"Вы капитан: {esc(tname(t))}. "
                              + ("Игра уже идёт, вот ваше задание." if S["started"] else
                                 "Ждём старта, задание придёт сюда само."))
                    if S["started"]:
                        say(chat, task_text(t))
                else:
                    say(chat, f"Вы сопровождающий: {esc(tname(t))}. Сюда будут приходить ход игры "
                              "и фото других команд на оценку.")
                for a in admins():
                    send(a, f"Вошёл {'капитан' if role == 'captain' else 'сопровождающий'} "
                            f"{esc(who(msg))}: {esc(tname(t))}")
                return True
    return False


def who(msg):
    u = msg.get("from", {})
    name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x)
    return name + (f" (@{u['username']})" if u.get("username") else "")


# ---------- игра ----------
def complete_task(t, p, task):
    st = S["teams"][t]
    st["done"].setdefault(p, [])
    if task in st["done"][p]:
        return
    st["done"][p].append(task)
    if len(st["done"][p]) < len(TASKS):
        save_state()
        send_task(t)
        return
    # точка пройдена
    digit = team_cfg(t)["digits"][p]
    pos = st["stage"] + 1
    st["stage"] += 1
    last = st["stage"] >= len(team_cfg(t)["route"])
    if last:
        st["finish"] = time.time()
    save_state()
    notify_team(t, f"Точка «{esc(pname(p))}» пройдена. Цифра №{pos} кода: <b>{esc(digit)}</b>")
    staff_feed(f"{esc(tname(t))} прошла «{esc(pname(p))}» ({pos}/{len(team_cfg(t)['route'])}), "
               f"время {fmt_dur(elapsed(t))}" + (" - маршрут пройден" if last else ""))
    send_task(t)


def on_answer(chat, t, text):
    p, task = current(t)
    st = S["teams"][t]
    if p is None:
        if st["code_ok"]:
            say(chat, task_text(t))
            return
        if norm(text) == code_of(t):
            st["code_ok"] = True
            save_state()
            notify_team(t, "Код верный! Открывайте коробку «Эмбер».")
            staff_feed(f"{esc(tname(t))} открыла коробку. Итоговое время {fmt_dur(elapsed(t))}")
        else:
            st["penalty"] += CFG.get("penalty_sec", 60)
            save_state()
            say(chat, f"Код неверный, +{CFG.get('penalty_sec', 60)} с штрафа. Проверьте порядок цифр.")
        return
    if task == "photo":
        say(chat, "Для этого задания нужно фото. Отправьте его сюда.")
        return
    if norm(text) in [norm(a) for a in team_cfg(t)["answers"][p]]:
        say(chat, "Верно! +1 очко.")
        complete_task(t, p, "cipher")
    else:
        st["penalty"] += CFG.get("penalty_sec", 60)
        save_state()
        say(chat, f"Неверно, +{CFG.get('penalty_sec', 60)} с штрафа. Попробуйте ещё раз "
                  f"или возьмите подсказку (угольков: {st['coals']}).")


def on_photo(chat, t, msg):
    p, task = current(t)
    if task != "photo":
        say(chat, "Сейчас фото не нужно. " + ("Ответ на задание пишите текстом." if task else ""))
        return
    rid = f"{t}-{p}-{int(time.time())}"
    S["reviews"][rid] = {"team": t, "point": p, "status": "wait"}
    save_state()
    file_id = msg["photo"][-1]["file_id"]
    judges = [c for c in members(role="guide") if user(c)["team"] != t] + admins()
    cap = (f"{esc(tname(t))}, «{esc(pname(p))}»\nЗадание: {esc(CFG['points'][p]['photo'])}\n\n"
           "Засчитать? Решает первый, кто нажмёт.")
    for c in set(judges):
        tg("sendPhoto", chat_id=c, photo=file_id, caption=cap, parse_mode="HTML",
           reply_markup=ikb([[("✅ Засчитать", f"q:ok:{rid}"), ("❌ Переснять", f"q:no:{rid}")]]))
    say(chat, "Фото отправлено сопровождающим других команд. Ждём решения, можно идти дальше по точке.")


def on_hint(chat, t):
    p, task = current(t)
    st = S["teams"][t]
    if p is None or task is None:
        say(chat, "Сейчас подсказка не нужна.")
        return
    if p in st["hinted"]:
        say(chat, "Подсказка на этой точке уже взята: " + esc(team_cfg(t)["hints"][p]))
        return
    if st["coals"] <= 0:
        say(chat, "Угольков не осталось, подсказку взять нельзя.")
        return
    st["coals"] -= 1
    st["hinted"].append(p)
    save_state()
    say(chat, f"Подсказка (−1 уголёк, осталось {st['coals']}):\n{esc(team_cfg(t)['hints'][p])}")
    staff_feed(f"{esc(tname(t))} взяла подсказку на «{esc(pname(p))}»")


def review_cb(cq, verdict, rid):
    chat = cq["message"]["chat"]["id"]
    r = S["reviews"].get(rid)
    u = user(chat)
    if not r or not (is_admin(chat) or (u and u["role"] == "guide" and u.get("team") != r["team"])):
        tg("answerCallbackQuery", callback_query_id=cq["id"], text="Нельзя оценить")
        return
    if r["status"] != "wait":
        tg("answerCallbackQuery", callback_query_id=cq["id"], text="Уже оценено")
        return
    t, p = r["team"], r["point"]
    tg("editMessageReplyMarkup", chat_id=chat, message_id=cq["message"]["message_id"], reply_markup={"inline_keyboard": []})
    if verdict == "ok":
        r["status"] = "ok"
        save_state()
        tg("answerCallbackQuery", callback_query_id=cq["id"], text="Засчитано")
        notify_team(t, f"Фото на «{esc(pname(p))}» засчитано! +1 очко.")
        complete_task(t, p, "photo")
    else:
        r["status"] = "no"
        save_state()
        tg("answerCallbackQuery", callback_query_id=cq["id"], text="Отправлено на пересъёмку")
        notify_team(t, f"Фото на «{esc(pname(p))}» не засчитали. Переснимите и отправьте ещё раз.")


# ---------- счёт и голосование ----------
def ranking():
    return sorted(CFG["teams"], key=lambda t: (-total(t), elapsed(t) if S["teams"][t]["finish"] else 10 ** 9))


def score_text(final=False):
    lines = ["<b>" + ("Итоги квеста «В поисках тепла»" if final else "Счёт") + "</b>"]
    for i, t in enumerate(ranking(), 1):
        st = S["teams"][t]
        state = "финиш" if st["finish"] else f"точка {min(st['stage'] + 1, 3)}"
        extra = f", битва +{st['bonus']}" if st["bonus"] else ""
        extra += f", поправка {st['adj']:+d}" if st["adj"] else ""
        lines.append(f"{i}. {esc(tname(t))} - <b>{total(t)}</b> "
                     f"(задания {tasks_done(t)}/6, угольки {st['coals']}{extra}), "
                     f"{state}, время {fmt_dur(elapsed(t))}")
    if not S["started"]:
        lines.append("\nИгра ещё не началась.")
    return "\n".join(lines)


def start_vote(chat):
    S["vote"] = {"open": True, "votes": {}, "done": False}
    save_state()
    for t in CFG["teams"]:
        rows = [[(tname(o), f"v:{o}")] for o in CFG["teams"] if o != t]
        for c in members(team=t, role="captain"):
            say(c, "«Битва наборов»: за чей набор голосует ваша команда? За свою нельзя.", reply_markup=ikb(rows))
    say(chat, "Голосование открыто. Закрыть и начислить +3: /endvote")


def vote_cb(cq, target):
    chat = cq["message"]["chat"]["id"]
    u = user(chat)
    if not S["vote"]["open"] or not u or u["role"] != "captain" or target == u["team"] or target not in CFG["teams"]:
        tg("answerCallbackQuery", callback_query_id=cq["id"], text="Голос не принят")
        return
    S["vote"]["votes"][u["team"]] = target
    save_state()
    tg("answerCallbackQuery", callback_query_id=cq["id"], text="Голос принят")
    tg("editMessageText", chat_id=chat, message_id=cq["message"]["message_id"],
       text=f"Ваш голос: {tname(target)}. Можно передумать, пока голосование открыто.",
       reply_markup=ikb([[(tname(o), f"v:{o}")] for o in CFG["teams"] if o != u["team"]]))
    for a in admins():
        send(a, f"Голосов: {len(S['vote']['votes'])} из {len(CFG['teams'])}")


def end_vote(chat):
    votes = S["vote"]["votes"]
    if not votes:
        say(chat, "Голосов пока нет.")
        return
    count = {}
    for v in votes.values():
        count[v] = count.get(v, 0) + 1
    top = max(count.values())
    winners = [t for t, n in count.items() if n == top]
    for t in CFG["teams"]:
        S["teams"][t]["bonus"] = 3 if t in winners else 0
    S["vote"]["open"], S["vote"]["done"] = False, True
    save_state()
    res = ", ".join(f"{tname(t)}: {n}" for t, n in sorted(count.items()))
    broadcast(everyone(), f"«Битва наборов» завершена. Голоса: {esc(res)}.\n"
                          f"+3 очка: {esc(', '.join(tname(t) for t in winners))}")


# ---------- команды организатора ----------
def admin_cmd(chat, cmd, arg):
    if cmd == "/go":
        if S["started"]:
            say(chat, "Игра уже идёт. Сбросить: /reset да")
            return
        S["started"] = time.time()
        save_state()
        broadcast(everyone(), "Старт! Время пошло. Капитанам пришли первые задания.")
        for t in CFG["teams"]:
            send_task(t)
    elif cmd == "/teams":
        lines = []
        for t in CFG["teams"]:
            caps = [user(c)["name"] for c in members(team=t, role="captain")]
            gds = [user(c)["name"] for c in members(team=t, role="guide")]
            lines.append(f"<b>{esc(tname(t))}</b> ({esc(team_cfg(t)['recipient'])})\n"
                         f"капитан: {esc(', '.join(caps) or 'нет')}\nсопровождающий: {esc(', '.join(gds) or 'нет')}")
        say(chat, "\n\n".join(lines))
    elif cmd == "/vote":
        start_vote(chat)
    elif cmd == "/endvote":
        end_vote(chat)
    elif cmd in ("/accept", "/bonus"):
        parts = arg.split()
        t = parts[0] if parts else ""
        if t not in CFG["teams"]:
            say(chat, f"Формат: {cmd} N" + (" ±k" if cmd == "/bonus" else "") + f" (N от 1 до {len(CFG['teams'])})")
            return
        if cmd == "/accept":
            p, task = current(t)
            if not task:
                say(chat, "У команды сейчас нет открытого задания.")
                return
            notify_team(t, "Организатор засчитал задание. +1 очко.")
            complete_task(t, p, task)
            say(chat, f"Засчитано: {esc(tname(t))}, «{esc(pname(p))}»")
        else:
            try:
                k = int(parts[1])
            except (IndexError, ValueError):
                say(chat, "Формат: /bonus N ±k, например /bonus 2 -1")
                return
            S["teams"][t]["adj"] += k
            save_state()
            say(chat, f"{esc(tname(t))}: поправка теперь {S['teams'][t]['adj']:+d}")
    elif cmd == "/msg":
        if arg:
            broadcast(everyone(), "📣 " + esc(arg))
    elif cmd == "/results":
        broadcast(everyone(), score_text(final=True))
    elif cmd == "/reset":
        if arg.strip().lower() != "да":
            say(chat, "Это сотрёт ход игры (участники останутся). Подтвердите: /reset да")
            return
        users = S["users"]
        S.clear()
        S.update(fresh_state())
        S["users"] = users
        save_state()
        say(chat, "Игра сброшена. Старт: /go")
    else:
        return False
    return True


# ---------- обработка ----------
def handle(upd):
    if "callback_query" in upd:
        cq = upd["callback_query"]
        data = cq.get("data", "")
        if data.startswith("q:"):
            _, verdict, rid = data.split(":", 2)
            review_cb(cq, verdict, rid)
        elif data.startswith("v:"):
            vote_cb(cq, data[2:])
        else:
            tg("answerCallbackQuery", callback_query_id=cq["id"])
        return
    msg = upd.get("message")
    if not msg or msg["chat"]["type"] != "private":
        return
    chat = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    cmd, _, arg = text.partition(" ") if text.startswith("/") else ("", "", "")
    cmd = cmd.split("@")[0].lower()
    u = user(chat)

    if cmd in ("/start", "/help"):
        if u or is_admin(chat):
            say(chat, "Вы в игре «В поисках тепла»." + (" Команды организатора: /go /score /teams /vote /endvote "
                                                       "/accept /bonus /msg /results /reset" if is_admin(chat) else ""))
            if u and u["role"] == "captain":
                say(chat, task_text(u["team"]) if S["started"] else "Ждём старта.")
        else:
            send(chat, "Это бот квеста «В поисках тепла» от «Эмбер».\nВведите код, который вам выдали организаторы.",
                 reply_markup={"remove_keyboard": True})
        return
    if is_admin(chat) and cmd and admin_cmd(chat, cmd, arg.strip()):
        return
    if text == BTN_SCORE or cmd == "/score":
        say(chat, score_text())
        return
    if not u:
        if text and try_join(chat, msg, text):
            return
        if not is_admin(chat):
            send(chat, "Код не подошёл. Проверьте его у организаторов.")
        return
    t = u.get("team")
    if u["role"] == "guide":
        if text == BTN_TEAM:
            p, task = current(t)
            st = S["teams"][t]
            ans = ""
            if p and task == "cipher":
                ans = "\nОтвет: " + esc(" / ".join(team_cfg(t)["answers"][p]))
            say(chat, f"<b>{esc(tname(t))}</b>, получатель «{esc(team_cfg(t)['recipient'])}»\n"
                      f"Очки: {total(t)}, угольки: {st['coals']}, штраф: {st['penalty']} с\n"
                      f"Код финала: {esc(code_of(t))}\n\n" + (task_text(t) if S["started"] else "Игра не началась.") + ans)
        else:
            say(chat, "Вы сопровождающий. Оценивайте фото других команд кнопками под ними.")
        return
    if u["role"] != "captain":
        return
    if not S["started"]:
        say(chat, "Игра ещё не началась, задание придёт сюда само.")
        return
    if text == BTN_TASK:
        say(chat, task_text(t))
    elif text == BTN_HINT:
        on_hint(chat, t)
    elif msg.get("photo"):
        on_photo(chat, t, msg)
    elif text and not cmd:
        on_answer(chat, t, text)


def main():
    if not BOT_TOKEN:
        raise SystemExit("Нет BOT_TOKEN")
    tg("deleteWebhook", drop_pending_updates=False)
    me = tg("getMe")
    if me and me.get("ok"):
        log("Квест запущен:", "@" + me["result"]["username"])
    tg("setChatMenuButton", menu_button={"type": "commands"})
    tg("setMyCommands", commands=[{"command": "start", "description": "Войти в игру"},
                                  {"command": "score", "description": "Счёт команд"}])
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
