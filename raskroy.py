"""Бот вечера «Раскрой меня» («Эмбер» × «Драгоценная душа»).

Работает по умолчанию (BOT_MODE=raskroy). Другие режимы: meet, pairs, quest, shop.

Переменные .env:
  BOT_TOKEN       токен бота
  ADMIN_CHAT_ID   Telegram ID главного админа (может /addorg и /wipe)
  ORGANIZER_IDS   ID организаторов через запятую, например 111,222,333
  ORG_PASSWORD    пароль: кто напишет его боту, станет организатором

Все тексты, цвета, станции, призы и баллы - в raskroy_config.json (своя версия - data/raskroy_config.json).
Данные вечера - data/raskroy.json (имена, ответы, баллы, журнал). /wipe да - удалить всё после вечера.
"""
import base64
import csv
import io
import json
import os
import random
import re
import time
import uuid
import urllib.request
from datetime import datetime

from bot import ADMIN_CHAT_ID, API, BOT_TOKEN, DATA_DIR, HERE, MSK, REG_FILE, esc, log, send, tg

STATE_FILE = os.path.join(DATA_DIR, "raskroy.json")
CONFIG_PATHS = [os.path.join(DATA_DIR, "raskroy_config.json"), os.path.join(HERE, "raskroy_config.json")]
ORG_PASSWORD = os.environ.get("ORG_PASSWORD", "").strip()
ENV_ORGS = {int(x) for x in re.findall(r"\d+", os.environ.get("ORGANIZER_IDS", ""))}
# Mini App «Раскрой меня» (страница raskroy.html на GitHub Pages). Пустая строка в .env выключает кнопку.
APP_URL = os.environ.get("RASKROY_APP_URL", "https://german2008fs-dot.github.io/emberbot/raskroy.html").strip()
B_APP = "🤍 Открыть приложение"
B_DEMO = "👀 Приложение глазами гостя"
B_ORGAPP = "🛠 Пульт организатора"

# кнопки гостя
B_PLAN, B_PTS, B_ANS, B_FIND, B_RULES = "📅 Моё расписание", "⭐ Мои баллы", "📝 Мои ответы", "🔎 Найди человека", "🎁 Правила и призы"
# кнопки организатора
B_NEXT, B_PANEL, B_SEND, B_TABLE = "▶ Следующая станция", "🛠 Панель организатора", "📣 Рассылка", "📊 Таблица"
PENDING = {}  # chat -> {"what": ...} что бот ждёт следующим сообщением


def load_config():
    for p in CONFIG_PATHS:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    raise SystemExit("Нет raskroy_config.json")


CFG = load_config()
GROUPS = CFG["groups"]
Q = CFG["questions"]
ST = CFG["stations"]
ALL_Q = [q for s in ST.values() for q in s["qs"]]


def fresh_state():
    return {"users": {}, "orgs": [], "log": [], "slot": 0, "slot_at": None, "alerted": False,
            "phase": "collect", "winners": {}, "super": None, "next_id": 1}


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


# ---------- роли ----------
def user(chat):
    return S["users"].get(str(chat))


def is_main(chat):
    return str(chat) == str(ADMIN_CHAT_ID)


def is_org(chat):
    return is_main(chat) or int(chat) in ENV_ORGS or int(chat) in S["orgs"]


def orgs():
    out = set(ENV_ORGS) | set(S["orgs"])
    if ADMIN_CHAT_ID:
        out.add(int(ADMIN_CHAT_ID))
    return list(out)


def guests(group=None, present=True):
    return [int(c) for c, u in S["users"].items()
            if (group is None or u["group"] == group) and (not present or not u.get("left"))]


def tag(u):
    return f"№{u['num']} · {CFG['group_emoji'].get(u['group'], '')} {u['group']}"


def find_guests(text):
    text = (text or "").strip()
    if text.isdigit():
        return [int(c) for c, u in S["users"].items() if u["num"] == int(text)]
    low = text.lower()
    return [int(c) for c, u in S["users"].items() if low and low in u["name"].lower()][:10]


# ---------- клавиатуры ----------
def kb(rows):
    return {"keyboard": [[{"text": x} for x in r] for r in rows], "resize_keyboard": True}


def ikb(rows):
    return {"inline_keyboard": [[{"text": a, "callback_data": b} for a, b in r] for r in rows]}


def menu(chat):
    if is_org(chat):
        rows = kb([[B_NEXT, B_PANEL], [B_SEND, B_TABLE]])
        if APP_URL:
            rows["keyboard"].insert(0, [{"text": B_ORGAPP, "web_app": {"url": org_url()}}])
            rows["keyboard"].append([{"text": B_DEMO, "web_app": {"url": demo_url()}}])
        return rows
    if user(chat):
        rows = kb([[B_PLAN, B_PTS], [B_ANS, B_FIND], [B_RULES]])
        if APP_URL:
            rows["keyboard"].insert(0, [{"text": B_APP, "web_app": {"url": app_url(chat)}}])
        return rows
    return {"remove_keyboard": True}


def packed(answers):
    """Ответы коротко: номер варианта, если ответ из кнопок, иначе сам текст."""
    out = {}
    for q, v in (answers or {}).items():
        opts = Q.get(q, {}).get("opts", [])
        out[q] = opts.index(v) if v in opts else v
    return out


def app_url(chat):
    """Всё, что нужно приложению, едет в адресе (?d=...): своего сервера у Mini App нет.
    Не после #: туда Telegram кладёт свои данные и затирает наши."""
    u = user(chat)
    t = user(u["target"]) if u.get("target") else None
    data = {"n": u["num"], "g": GROUPS.index(u["group"]), "nm": u["name"], "p": points(chat),
            "pe": points(chat, "ember"), "pd": points(chat, "dd"), "ps": points(chat, "super"),
            "a": packed(u.get("ans")), "d": u.get("done", []), "s": S["slot"], "ph": S["phase"][0]}
    if t and S["phase"] in ("dealt", "revealed"):
        data.update(t=packed(t.get("ans")), f=1 if u.get("found") else 0, tr=u.get("tries", 0), c=u["code"])
        if S["phase"] == "revealed" and not u.get("found"):
            data["rt"] = tag(t)
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    return APP_URL + "?d=" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def org_url():
    """Пульт организатора в Mini App: сводка вечера едет в адресе, действия возвращаются боту."""
    top = sorted(guests(), key=lambda c: (-points(c), user(c)["num"]))[:5]
    data = {"o": 1, "s": S["slot"], "ph": S["phase"][0], "sc": 1 if S.get("super") else 0,
            "gc": [len(guests(g)) for g in GROUPS],
            "top": [[user(c)["num"], user(c)["name"][:14], points(c)] for c in top],
            "w": {k: v["label"][:40] for k, v in S["winners"].items()}}
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    return APP_URL + "?d=" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def undo_last(chat):
    mine = [e for e in S["log"] if e["by"] == chat and not e["undone"] and e["pts"]]
    if not mine:
        return None
    e = mine[-1]
    e["undone"] = True
    S["log"].append({"id": S["next_id"], "ts": datetime.now(MSK).strftime("%H:%M:%S"), "to": e["to"], "pts": 0,
                     "kind": "minus", "note": f"отмена начисления №{e['id']}", "by": chat, "undone": False})
    S["next_id"] += 1
    save_state()
    say(e["to"], f"🔸 Начисление {e['pts']:+d} отменено организатором. Всего: <b>{points(e['to'])}</b>")
    return e


def make_org(chat, name):
    """Сделать организатором. Если человек уже зарегистрировался гостем - убрать его из игры и розыгрыша."""
    if int(chat) not in S["orgs"]:
        S["orgs"].append(int(chat))
    S.setdefault("org_names", {})[str(chat)] = name
    if user(chat) and not user(chat).get("left"):
        mark_left(int(chat))
    save_state()


def org_app_action(chat, d):
    """Действия из пульта организатора (Mini App). Подтверждение уже спросило приложение."""
    t = d.get("t")
    nums = re.findall(r"\d+", str(d.get("n", "")))
    aud = str(d.get("aud", "all"))
    if aud not in ("all", "org") and not (aud.isdigit() and int(aud) < len(GROUPS)):
        aud = "all"
    if t == "next":
        next_station(chat)
    elif t == "pts" and d.get("k") in KIND:
        kind = d["k"]
        pts = CFG["super_chance_points"] if kind == "super" else -1 if kind == "minus" else CFG["station_points"]
        done, miss = [], []
        for n in nums:
            g = find_guests(n)
            if g:
                add_points(g[0], pts, kind, chat, KIND[kind])
                done.append(f"№{n}")
            else:
                miss.append(n)
        say(chat, f"{KIND[kind]} {pts:+d}: {', '.join(done) or 'никому'}" + (f"\nНе нашёл номера: {', '.join(miss)}" if miss else ""))
    elif t == "left":
        out = []
        for n in nums:
            g = find_guests(n)
            if g and not user(g[0]).get("left"):
                mark_left(g[0])
                out.append(f"№{n}")
        say(chat, f"🚪 Отмечены ушедшими: {', '.join(out) or 'никто'}.")
    elif t == "super" and str(d.get("text", "")).strip():
        S["super"] = {"aud": aud, "at": datetime.now(MSK).strftime("%H:%M")}
        save_state()
        targets = audience(aud)
        broadcast(targets, f"✨ <b>Супер шанс +{CFG['super_chance_points']}!</b>\n{esc(str(d['text'])[:1500])}")
        say(chat, f"✨ Супер шанс отправлен: {len(set(targets))}. Выполнивших отметьте в пульте.")
    elif t == "bc" and str(d.get("text", "")).strip():
        targets = [c for c in set(audience(aud)) if c != chat]
        broadcast(targets, esc(str(d["text"])[:3000]))
        say(chat, f"📣 Отправлено: {len(targets)}.")
    elif t == "an":
        a = d.get("a")
        if a == "close":
            S["phase"] = "closed" if S["phase"] == "collect" else S["phase"]
            save_state()
            say(chat, "🔒 Сбор анкет закрыт.")
        elif a == "deal":
            say(chat, "🎲 Анкеты розданы.\n" + esc(deal()))
        elif a == "reveal":
            say(chat, "🔓 Раскрыто. Кого свести:\n" + esc(reveal()))
        elif a == "status":
            say(chat, game_status())
    elif t == "draw" and str(d.get("i", "")).isdigit() and int(d["i"]) < len(CFG["prizes"]):
        do_draw(chat, str(d["i"]))
    elif t == "undo":
        e = undo_last(chat)
        say(chat, f"↩️ Отменено: {e['pts']:+d} → {esc(tag(user(e['to'])))}" if e else "Ваших начислений пока нет.")
    elif t == "table":
        send(chat, table_text(), reply_markup=table_kb())
    elif t == "export":
        export(chat)
    else:
        say(chat, "Не понял действие из пульта.")


def demo_url():
    """Пример для организаторов: как приложение выглядит у гостя (данные выдуманные)."""
    a = {"eye": 4, "eye2": 1, "style": 0, "metal": 0}
    data = {"n": 7, "g": 0, "nm": "Пример гостя", "p": 5, "pe": 1, "pd": 1, "ps": 3, "a": a,
            "d": ["eyes", "style"], "s": max(S["slot"], 1), "ph": "c"}
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    return APP_URL + "?d=" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def apply_answers(chat, answers):
    """Ответы из Mini App: сохраняем все сразу, за каждую законченную станцию +1 балл."""
    u = user(chat)
    if S["phase"] != "collect":
        say(chat, "Сбор анкет уже закрыт, ответы не изменились.")
        return
    saved = 0
    for q, v in (answers or {}).items():
        if q in Q and str(v).strip():
            opts = Q[q]["opts"]
            v = opts[v] if isinstance(v, int) and 0 <= v < len(opts) else str(v).strip()
            u.setdefault("ans", {})[q] = v[:Q[q].get("max", 60)]
            saved += 1
    u.pop("asking", None)
    save_state()
    for key, st in ST.items():
        if all(u["ans"].get(x) for x in st["qs"]) and key not in u.setdefault("done", []):
            u["done"].append(key)
            save_state()
            add_points(chat, CFG["station_points"], st["brand"], "bot", f"станция «{st['name']}»")
    say(chat, f"Ответы сохранены ✅ ({saved})" if saved else "Ничего не выбрано.")


def say(chat, text, **extra):
    extra.setdefault("reply_markup", menu(chat))
    return send(chat, text, **extra)


def broadcast(targets, text, **extra):
    for c in set(targets):
        say(c, text, **extra)


BACK = [("« Панель", "pn")]


# ---------- файлы в Telegram ----------
def upload(method, chat_id, field, filename, data, mime, **fields):
    boundary = uuid.uuid4().hex
    body = io.BytesIO()
    for k, v in {"chat_id": chat_id, **fields}.items():
        body.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    body.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{filename}\"\r\n"
               f"Content-Type: {mime}\r\n\r\n".encode())
    body.write(data)
    body.write(f"\r\n--{boundary}--\r\n".encode())
    req = urllib.request.Request(API + method, data=body.getvalue(),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except Exception as e:
        log("Сбой загрузки", method, e)
        return None


def card_png(u):
    """Карточка гостя «Раскрой меня» в палитре брендов. Без Pillow вернёт None, и бот ответит текстом."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    col = CFG["brand_colors"]
    W, H = 1080, 1080
    img = Image.new("RGB", (W, H), col["base"])
    d = ImageDraw.Draw(img)
    font_path = os.path.join(HERE, CFG["font"])

    def font(size, weight=500):
        f = ImageFont.truetype(font_path, size)
        try:
            f.set_variation_by_axes([weight])
        except Exception:
            pass
        return f

    d.rounded_rectangle((60, 60, W - 60, H - 60), radius=48, outline=col["ember"], width=6)
    d.rounded_rectangle((90, 90, W - 90, H - 90), radius=36, outline=col["dd"], width=2)
    logos = [os.path.join(HERE, CFG[k]) for k in ("logo_ember", "logo_dd") if CFG.get(k)]
    logos = [p for p in logos if os.path.exists(p)]
    for i, p in enumerate(logos):
        lg = Image.open(p).convert("RGBA")
        lg.thumbnail((150, 150))
        x = (W - lg.width) // 2 if len(logos) == 1 else (W // 2 - 190 if i == 0 else W // 2 + 40)
        img.paste(lg, (x, 140), lg)

    def center(y, text, f, fill):
        w = d.textlength(text, font=f)
        d.text(((W - w) / 2, y), text, font=f, fill=fill)

    center(330, "Раскрой меня", font(96, 700), col["text"])
    center(450, CFG["brands"].replace("«", "").replace("»", ""), font(34, 400), col["accent"])
    d.line((W / 2 - 160, 525, W / 2 + 160, 525), fill=col["ember"], width=3)
    center(570, f"№{u['num']}", font(200, 800), col["ember"])
    center(810, u["group"], font(72, 600), col["text"])
    center(905, u["name"][:24], font(40, 400), col["accent"])
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def send_card(chat, caption):
    u = user(chat)
    png = None
    try:
        png = card_png(u)
    except Exception as e:
        log("Карточка не нарисовалась:", repr(e))
    if png:
        r = upload("sendPhoto", chat, "photo", "card.png", png, "image/png", caption=caption, parse_mode="HTML",
                   reply_markup=json.dumps(menu(chat)))
        if r and r.get("ok"):
            return
    say(chat, caption)


def send_csv(chat, name, header, rows):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(header)
    w.writerows(rows)
    upload("sendDocument", chat, "document", name, buf.getvalue().encode("utf-8-sig"), "text/csv")


# ---------- баллы ----------
KIND = {"ember": "Станция Эмбер", "dd": "Станция коллаборации", "super": "Супер шанс", "minus": "Снятие"}


def add_points(chat, pts, kind, by, note=""):
    e = {"id": S["next_id"], "ts": datetime.now(MSK).strftime("%H:%M:%S"), "to": int(chat), "pts": pts,
         "kind": kind, "note": note, "by": by, "undone": False}
    S["next_id"] += 1
    S["log"].append(e)
    save_state()
    sign = f"+{pts}" if pts > 0 else str(pts)
    emoji = "✨" if kind == "super" else "💙" if kind == "ember" else "🤍" if kind == "dd" else "🔸"
    say(chat, f"{emoji} {sign} {ball(pts)}: {esc(note or KIND[kind])}. Всего: <b>{points(chat)}</b>")
    return e


def ball(n):
    n = abs(n)
    return "балл" if n % 10 == 1 and n % 100 != 11 else "балла" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "баллов"


def entries(chat):
    return [e for e in S["log"] if e["to"] == int(chat) and not e["undone"]]


def points(chat, kind=None):
    return sum(e["pts"] for e in entries(chat) if kind is None or e["kind"] == kind)


def org_name(chat):
    return "бот" if chat == "bot" else str(chat)


# ---------- станции и анкета ----------
def answered(u):
    return sum(1 for q in ALL_Q if u.get("ans", {}).get(q))


def ask_next(chat, qs=None):
    u = user(chat)
    if S["phase"] != "collect":
        u.pop("asking", None)
        return False
    for q in qs or ALL_Q:
        if not u.get("ans", {}).get(q):
            u["asking"] = q
            save_state()
            opts = Q[q]["opts"]
            rows = [[(o, f"a:{q}:{i}") for i, o in enumerate(opts[k:k + 2], start=k)] for k in range(0, len(opts), 2)]
            send(chat, "❓ " + esc(Q[q]["q"]) + ("\n<i>Можно нажать кнопку или написать свой вариант.</i>" if opts else ""),
                 reply_markup=ikb(rows) if rows else menu(chat))
            return True
    u.pop("asking", None)
    save_state()
    return False


def save_answer(chat, q, value):
    u = user(chat)
    u.setdefault("ans", {})[q] = value[:Q[q].get("max", 60)]
    u.pop("asking", None)
    save_state()
    key = next(k for k, s in ST.items() if q in s["qs"])
    s = ST[key]
    if all(u["ans"].get(x) for x in s["qs"]) and key not in u.setdefault("done", []):
        u["done"].append(key)
        save_state()
        add_points(chat, CFG["station_points"], s["brand"], "bot", f"станция «{s['name']}»")
    if not ask_next(chat, s["qs"]):
        if S["phase"] == "collect" and answered(u) < len(ALL_Q) and S["slot"] >= 4:
            ask_next(chat)
        else:
            say(chat, "Ответы сохранены ✅")


def answers_text(u, anonymous=False):
    a = u.get("ans", {})

    def v(q):
        return esc(a.get(q) or "—")
    head = "🎁 <b>Твой загадочный человек</b>" if anonymous else "📝 <b>Ваши ответы</b>"
    return (f"{head}\nГлаза: {v('eye')}, оттенок: {v('eye2')}\nУкрашения: {v('style')}, {v('metal')}\n"
            f"Аромат: {v('aroma')}\nПодарок: {v('gift')}\nНовый год: {v('ny')}; ассоциация - {v('word')}")


def station_of(group, slot):
    return CFG["routes"][group][slot - 1]


def plan_text(chat):
    u = user(chat)
    route = CFG["routes"][u["group"]]
    lines = [f"📅 <b>Расписание группы {esc(u['group'])}</b>"]
    for i, key in enumerate(route, 1):
        mark = "▶ " if i == S["slot"] else "✅ " if i < S["slot"] else "   "
        done = " (ответы есть)" if key in u.get("done", []) else ""
        lines.append(f"{mark}{CFG['slot_times'][i - 1]} - {ST[key]['emoji']} {esc(ST[key]['name'])}{done}")
    now = datetime.now(MSK).strftime("%H:%M")
    cur = next((i for i, (t, _) in enumerate(CFG["schedule"]) if t.split("–")[0] <= now < t.split("–")[1]), None)
    lines.append("\n<b>Вечер</b>")
    for i, (t, what) in enumerate(CFG["schedule"]):
        lines.append(("▶ " if i == cur else "") + f"{t} {esc(what)}")
    return "\n".join(lines)


# ---------- игра «Найди человека» ----------
def deal():
    report = []
    for g in GROUPS:
        ok = [c for c in guests(g) if answered(user(c)) >= CFG.get("min_answers", 4)]
        weak = [c for c in guests(g) if c not in ok]
        for c in weak:
            user(c)["target"] = None
            say(c, "Ваша анкета почти пустая, поэтому бот не выдал анкету для поиска. Подойдите к организатору 🤍")
        if len(ok) < 2:
            report.append(f"{g}: в игре {len(ok)}, раздать нельзя")
            continue
        random.shuffle(ok)
        for i, c in enumerate(ok):
            user(c).update(target=ok[(i + 1) % len(ok)], tries=0, found=False)
        report.append(f"{g}: в игре {len(ok)}" + (f", без анкеты: " + ", ".join(f"№{user(c)['num']}" for c in weak) if weak else ""))
    S["phase"] = "dealt"
    save_state()
    for c in guests():
        u = user(c)
        if u.get("target"):
            say(c, CFG["game_rules"])
            say(c, answers_text(user(u["target"]), anonymous=True))
            say(c, f"🪪 Ваш игровой код: <b>{u['code']}</b>. Покажите его тому, кто вас правильно нашёл.")
    return "\n".join(report)


def holder_of(chat):
    return next((int(c) for c, u in S["users"].items() if u.get("target") == int(chat) and not u.get("left")), None)


def mark_left(chat):
    u = user(chat)
    u["left"] = True
    h, nxt = holder_of(chat), u.get("target")
    u["target"] = None
    if h is not None:
        hu = user(h)
        if nxt and nxt != h:
            hu.update(target=nxt, tries=0, found=False)
            save_state()
            say(h, "Человек из вашей анкеты ушёл. Вот новая анкета:")
            say(h, answers_text(user(nxt), anonymous=True))
        else:
            hu["target"] = None
            save_state()
            say(h, "Человек из вашей анкеты ушёл. Подойдите к организатору 🤍")
    save_state()
    return h


def on_guess(chat, text):
    u = user(chat)
    if not u.get("target"):
        say(chat, "У вас нет анкеты для поиска. Подойдите к организатору 🤍")
        return
    if u.get("found"):
        say(chat, "Вы уже нашли своего человека 🎉 Знакомьтесь с остальными!")
        return
    if u.get("tries", 0) >= 2:
        say(chat, "Попытки закончились. Обратитесь к организатору 🤍")
        return
    t = user(u["target"])
    if text == t["code"] or text == str(t["num"]):
        u["found"] = True
        save_state()
        say(chat, f"🎉 Да! Это {esc(tag(t))}. Познакомьтесь поближе!")
        say(u["target"], f"🎉 Вас нашли! Вас искал(а) {esc(tag(u))}.")
        return
    u["tries"] = u.get("tries", 0) + 1
    save_state()
    if u["tries"] >= 2:
        say(chat, "Не угадали, попытки закончились. Обратитесь к организатору 🤍")
        broadcast(orgs(), f"{esc(tag(u))} не угадал(а) за 2 попытки. Его человек: {esc(tag(t))}.")
    else:
        say(chat, "Это не тот человек (или опечатка). Осталась одна попытка.")


def game_status():
    lines = [f"<b>Игра</b>: {'анкеты собираются' if S['phase'] == 'collect' else 'сбор закрыт' if S['phase'] == 'closed' else 'идёт поиск' if S['phase'] == 'dealt' else 'анкеты раскрыты'}"]
    for g in GROUPS:
        gs = [user(c) for c in guests(g)]
        playing = [u for u in gs if u.get("target")]
        lines.append(f"{esc(g)}: гостей {len(gs)}, полных анкет {sum(1 for u in gs if answered(u) >= len(ALL_Q))}"
                     + (f", в игре {len(playing)}, нашли {sum(1 for u in playing if u.get('found'))}" if S["phase"] in ("dealt", "revealed") else ""))
    return "\n".join(lines)


def reveal():
    S["phase"] = "revealed"
    save_state()
    lost = []
    for c in guests():
        u = user(c)
        if u.get("target") and not u.get("found"):
            t = user(u["target"])
            say(c, f"🤍 Время раскрыть анкеты! Ваш человек - <b>{esc(tag(t))}</b>. Организаторы помогут встретиться.")
            lost.append(f"{tag(u)} ищет {tag(t)}")
    return "\n".join(lost) or "Все нашли своих людей 🎉"


# ---------- розыгрыш ----------
def draw(prize):
    won = {int(w["chat"]) for p, w in S["winners"].items() if p != str(prize)}
    pool = [c for c in guests() if points(c) > 0 and c not in won]
    if not pool:
        return None
    if CFG.get("draw_mode") == "top":
        best = max(points(c) for c in pool)
        return random.choice([c for c in pool if points(c) == best])
    return random.choices(pool, weights=[points(c) for c in pool])[0]


# ---------- таблица и выгрузки ----------
def table_rows(group=None):
    rows = []
    for c in guests(group, present=False):
        u = user(c)
        rows.append((points(c), u["num"], u["name"], u["group"], points(c, "ember"), points(c, "dd"),
                     points(c, "super"), "ушёл" if u.get("left") else ""))
    rows.sort(key=lambda r: (-r[0], r[1]))
    return rows


def table_text(group=None):
    rows = table_rows(group)
    lines = [f"📊 <b>Таблица{' · ' + esc(group) if group else ''}</b> (всего / Эмбер / коллаб. / супер)"]
    for i, r in enumerate(rows[:60], 1):
        lines.append(f"{i}. №{r[1]} {esc(r[2][:16])}, {esc(r[3])}: <b>{r[0]}</b> ({r[4]}/{r[5]}/{r[6]}){' 🚪' if r[7] else ''}")
    if len(rows) > 60:
        lines.append(f"…и ещё {len(rows) - 60}, полный список - в CSV")
    return "\n".join(lines) if rows else "Пока никого нет."


def table_kb():
    return ikb([[("Все", "tb:all")] + [(g, f"tb:{i}") for i, g in enumerate(GROUPS[:2])],
                [(g, f"tb:{i + 2}") for i, g in enumerate(GROUPS[2:])] + [("📦 CSV", "ex")], BACK])


def export(chat):
    send_csv(chat, "uchastniki.csv", ["Номер", "Имя", "Группа", "Баллы", "Эмбер", "Коллаборация", "Супер шанс", "Ушёл"],
             [(r[1], r[2], r[3], r[0], r[4], r[5], r[6], r[7]) for r in table_rows()])
    send_csv(chat, "otvety.csv", ["Номер", "Имя", "Группа"] + ALL_Q + ["Нашёл", "Код"],
             [[u["num"], u["name"], u["group"]] + [u.get("ans", {}).get(q, "") for q in ALL_Q]
              + ["да" if u.get("found") else "", u["code"]] for u in S["users"].values()])
    send_csv(chat, "zhurnal.csv", ["№", "Время", "Кому", "Баллы", "Тип", "Комментарий", "Кто", "Отменено"],
             [[e["id"], e["ts"], f"№{user(e['to'])['num']} {user(e['to'])['name']}" if user(e["to"]) else e["to"],
               e["pts"], KIND.get(e["kind"], e["kind"]), e["note"], org_label(e["by"]), "да" if e["undone"] else ""]
              for e in S["log"]])


def org_label(by):
    if by == "bot":
        return "бот"
    return S.get("org_names", {}).get(str(by), str(by))


# ---------- панель организатора ----------
def panel(chat, edit_mid=None):
    rows = [[("🔍 Найти участника / баллы", "fd")], [("↩️ Отменить последнее начисление", "ud")],
            [("✨ Супер шанс", "sc"), ("🗂 Анкеты", "an")], [("🚪 Ушёл с мероприятия", "lf"), ("🎁 Розыгрыш", "dw")],
            [("📊 Таблица", "tb:all"), ("📜 Журнал", "lg")], [("🗒 Сообщения вечера", "pr"), ("📦 Экспорт CSV", "ex")]]
    text = (f"🛠 <b>Панель организатора</b>\nГостей: {len(guests())}, станция: {S['slot']} из 4, "
            f"анкеты: {'собираются' if S['phase'] == 'collect' else 'закрыты' if S['phase'] == 'closed' else 'розданы' if S['phase'] == 'dealt' else 'раскрыты'}")
    if edit_mid:
        tg("editMessageText", chat_id=chat, message_id=edit_mid, text=text, parse_mode="HTML", reply_markup=ikb(rows))
    else:
        send(chat, text, reply_markup=ikb(rows))


def guest_card_admin(chat, g):
    u = user(g)
    hist = entries(g)[-5:]
    text = (f"<b>{esc(tag(u))}</b> - {esc(u['name'])}{' 🚪 ушёл' if u.get('left') else ''}\n"
            f"Баллы: <b>{points(g)}</b> (Эмбер {points(g, 'ember')}, коллаб. {points(g, 'dd')}, супер {points(g, 'super')})\n"
            f"Код игры: {u['code']}\n" + answers_text(u).split("\n", 1)[1]
            + ("\n\nПоследние начисления:\n" + "\n".join(f"{e['ts']} {e['pts']:+d} {esc(e['note'] or KIND[e['kind']])}" for e in hist) if hist else ""))
    if u.get("target"):
        text += f"\nИщет: {esc(tag(user(u['target'])))}" + (" - нашёл" if u.get("found") else f", попыток {u.get('tries', 0)}/2")
    rows = [[("💙 +1 Станция Эмбер", f"pt:ember:{g}")], [("🤍 +1 Станция коллаборации", f"pt:dd:{g}")],
            [(f"✨ Супер шанс +{CFG['super_chance_points']}", f"pt:super:{g}")], [("🔸 Снять 1 балл", f"pt:minus:{g}")],
            [("🚪 Ушёл с мероприятия", f"lfc:{g}")], BACK]
    send(chat, text, reply_markup=ikb(rows))


def on_org_callback(chat, cq, data):
    mid = cq["message"]["message_id"]
    if data == "pn":
        panel(chat, mid)
    elif data == "fd":
        PENDING[chat] = {"what": "find"}
        send(chat, "Напишите номер или имя участника.")
    elif data.startswith("g:"):
        guest_card_admin(chat, int(data[2:]))
    elif data.startswith("pt:"):
        _, kind, g = data.split(":")
        pts = CFG["super_chance_points"] if kind == "super" else -1 if kind == "minus" else CFG["station_points"]
        send(chat, f"{KIND[kind]} {pts:+d} → {esc(tag(user(int(g))))}. Подтвердить?",
             reply_markup=ikb([[("✅ Да", f"ok:{kind}:{g}"), ("Отмена", "x")]]))
    elif data.startswith("ok:"):
        _, kind, g = data.split(":")
        pts = CFG["super_chance_points"] if kind == "super" else -1 if kind == "minus" else CFG["station_points"]
        add_points(int(g), pts, kind, chat, KIND[kind])
        tg("editMessageText", chat_id=chat, message_id=mid, text=f"Готово: {KIND[kind]} {pts:+d} → {tag(user(int(g)))}. "
           f"Теперь {points(int(g))}.", reply_markup=ikb([[("Карточка участника", f"g:{g}")], BACK]))
    elif data == "ud":
        mine = [e for e in S["log"] if e["by"] == chat and not e["undone"]]
        if not mine:
            send(chat, "Ваших начислений пока нет.")
        else:
            e = mine[-1]
            send(chat, f"Отменить: {e['pts']:+d} ({esc(e['note'] or KIND[e['kind']])}) → {esc(tag(user(e['to'])))} в {e['ts']}?",
                 reply_markup=ikb([[("✅ Отменить", f"uo:{e['id']}"), ("Нет", "x")]]))
    elif data.startswith("uo:"):
        e = next((x for x in S["log"] if x["id"] == int(data[3:])), None)
        if e and not e["undone"]:
            e["undone"] = True
            S["log"].append({"id": S["next_id"], "ts": datetime.now(MSK).strftime("%H:%M:%S"), "to": e["to"], "pts": 0,
                             "kind": "minus", "note": f"отмена начисления №{e['id']}", "by": chat, "undone": False})
            S["next_id"] += 1
            save_state()
            say(e["to"], f"🔸 Начисление {e['pts']:+d} отменено организатором. Всего: <b>{points(e['to'])}</b>")
            tg("editMessageText", chat_id=chat, message_id=mid, text="Отменено.", reply_markup=ikb([BACK]))
    elif data == "sc":
        rows = [[("Опубликовать всем", "scp:all")]] + [[(f"Опубликовать группе {g}", f"scp:{i}")] for i, g in enumerate(GROUPS)]
        if S.get("super"):
            rows.insert(0, [("✅ Отметить выполнивших", "scm")])
        send(chat, "✨ <b>Супер шанс</b>\nСначала опубликуйте задание, потом отметьте выполнивших (+"
             f"{CFG['super_chance_points']} каждому).", reply_markup=ikb(rows + [BACK]))
    elif data.startswith("scp:"):
        PENDING[chat] = {"what": "super", "aud": data[4:]}
        send(chat, "Напишите задание Супер шанса (можно с фото). Оно уйдёт гостям с пометкой «✨ Супер шанс».")
    elif data == "scm":
        PENDING[chat] = {"what": "super_mark"}
        send(chat, "Напишите номера выполнивших через пробел или запятую, например: 3 17 42")
    elif data == "an":
        send(chat, game_status(), reply_markup=ikb([
            [("🔒 Закрыть сбор анкет", "an:close")], [("🎲 Раздать анкеты", "an:deal")],
            [("🔄 Статус игры", "an")], [("🔓 Раскрыть оставшихся", "an:reveal")], BACK]))
    elif data == "an:close":
        S["phase"] = "closed" if S["phase"] == "collect" else S["phase"]
        save_state()
        send(chat, "Сбор анкет закрыт. Теперь можно раздать анкеты.", reply_markup=ikb([[("🎲 Раздать анкеты", "an:deal")], BACK]))
    elif data == "an:deal":
        if S["phase"] in ("dealt", "revealed"):
            send(chat, "Анкеты уже розданы. Раздать заново? Все догадки сбросятся.",
                 reply_markup=ikb([[("Да, раздать заново", "an:deal!")], BACK]))
        else:
            send(chat, "Анкеты розданы.\n" + esc(deal()), reply_markup=ikb([BACK]))
    elif data == "an:deal!":
        send(chat, "Анкеты розданы заново.\n" + esc(deal()), reply_markup=ikb([BACK]))
    elif data == "an:reveal":
        send(chat, "Раскрыто. Кого свести:\n" + esc(reveal()), reply_markup=ikb([BACK]))
    elif data == "lf":
        PENDING[chat] = {"what": "left"}
        send(chat, "Напишите номер гостя, который ушёл.")
    elif data.startswith("lfc:"):
        g = int(data[4:])
        h = mark_left(g)
        send(chat, f"{esc(tag(user(g)))} ушёл(ла): исключён(а) из игры и розыгрыша."
             + (f" Его искал(а) {esc(tag(user(h)))} - получил(а) новую анкету или направлен(а) к вам." if h else ""),
             reply_markup=ikb([BACK]))
    elif data.startswith("tb:"):
        grp = None if data == "tb:all" else GROUPS[int(data[3:])]
        send(chat, table_text(grp), reply_markup=table_kb())
    elif data == "lg":
        last = S["log"][-15:]
        send(chat, "📜 <b>Журнал (последние 15)</b>\n" + "\n".join(
            f"{e['ts']} {org_label(e['by'])} → №{user(e['to'])['num'] if user(e['to']) else '?'}: {e['pts']:+d} "
            f"{esc(e['note'] or KIND[e['kind']])}{' (отменено)' if e['undone'] else ''}" for e in last) if last else "Журнал пуст.",
             reply_markup=ikb([[("📦 Весь журнал CSV", "ex")], BACK]))
    elif data == "ex":
        export(chat)
    elif data == "dw":
        rows = []
        for i, p in enumerate(CFG["prizes"]):
            w = S["winners"].get(str(i))
            rows.append([(("✅ " if w else "🎁 ") + p[:40], f"dp:{i}")])
        lines = ["🎁 <b>Розыгрыш</b> (" + ("шанс пропорционален баллам" if CFG.get("draw_mode") != "top" else "побеждает больше баллов") + ")"]
        for i, p in enumerate(CFG["prizes"]):
            w = S["winners"].get(str(i))
            lines.append(f"{i + 1}. {esc(p)}: " + (f"<b>{esc(w['label'])}</b>" if w else "ещё не разыгран"))
        send(chat, "\n".join(lines), reply_markup=ikb(rows + [BACK]))
    elif data.startswith("dp:"):
        i = data[3:]
        if S["winners"].get(i):
            send(chat, f"Приз уже разыгран: {esc(S['winners'][i]['label'])}. Разыграть заново? Прежний победитель потеряет приз.",
                 reply_markup=ikb([[("🔁 Да, заново", f"dp!:{i}"), ("Нет", "x")]]))
        else:
            do_draw(chat, i)
    elif data.startswith("dp!:"):
        do_draw(chat, data[4:])
    elif data.startswith("da:"):
        w = S["winners"].get(data[3:])
        if w:
            broadcast(guests() + orgs(), f"🎉 <b>{esc(CFG['prizes'][int(data[3:])])}</b>\nПобедитель: {esc(w['label'])}!")
            say(int(w["chat"]), "🎁 Это вы! Подойдите к организаторам за призом 🤍")
    elif data == "pr":
        rows = [[(name, f"ps:{i}")] for i, name in enumerate(CFG["presets"])] + [BACK]
        send(chat, "🗒 Готовые сообщения вечера. Нажмите, чтобы отправить всем гостям:", reply_markup=ikb(rows))
    elif data.startswith("ps:"):
        name = list(CFG["presets"])[int(data[3:])]
        send(chat, f"Отправить всем «{esc(name)}»?\n\n{esc(CFG['presets'][name])}",
             reply_markup=ikb([[("✅ Отправить", f"pss:{data[3:]}"), ("Отмена", "x")]]))
    elif data.startswith("pss:"):
        name = list(CFG["presets"])[int(data[4:])]
        broadcast(guests(), CFG["presets"][name])
        tg("editMessageText", chat_id=chat, message_id=mid, text=f"Отправлено: {name} ({len(guests())} гостям).",
           reply_markup=ikb([BACK]))
    elif data.startswith("b:"):
        PENDING[chat] = {"what": "bc", "aud": data[2:]}
        send(chat, f"Получателей: {len(audience(data[2:]))}. Отправьте сообщение: текст, фото или видео - уйдёт как есть. "
                   "Отмена: /cancel")
    elif data == "nx!":
        next_station(chat)
    elif data == "x":
        tg("editMessageReplyMarkup", chat_id=chat, message_id=mid, reply_markup={"inline_keyboard": []})


def do_draw(chat, i):
    w = draw(int(i))
    if w is None:
        send(chat, "Некого разыгрывать: нет гостей с баллами.")
        return
    u = user(w)
    S["winners"][str(i)] = {"chat": w, "label": f"{tag(u)}, {u['name']}", "pts": points(w)}
    save_state()
    send(chat, f"🎉 <b>{esc(CFG['prizes'][int(i)])}</b>\nПобедитель: <b>{esc(tag(u))}</b>, {esc(u['name'])}, баллов: {points(w)}.\n"
               "Результат сохранён.",
         reply_markup=ikb([[("📣 Объявить всем", f"da:{i}")], [("🔁 Перевыбрать", f"dp:{i}")], [("« К розыгрышу", "dw")]]))


def audience(key):
    if key == "all":
        return guests()
    if key == "org":
        return orgs()
    if key == "pre":  # записались заранее через прошлую версию бота
        try:
            with open(REG_FILE, encoding="utf-8") as f:
                return [r["user_id"] for r in json.load(f) if r.get("user_id") and not r.get("cancelled")]
        except (OSError, ValueError):
            return []
    return guests(GROUPS[int(key)])


def station_post(chat, s, caption):
    """Станция с обложкой (картинка с GitHub Pages), если она есть; иначе просто текст."""
    if s.get("image") and APP_URL:
        url = APP_URL.rsplit("/", 1)[0] + "/" + s["image"]
        r = tg("sendPhoto", chat_id=chat, photo=url, caption=caption, parse_mode="HTML", reply_markup=menu(chat))
        if r and r.get("ok"):
            return
    say(chat, caption)


def next_station(chat):
    if S["slot"] >= 4:
        say(chat, "Все четыре станции уже пройдены.")
        return
    first = S["slot"] == 0
    S["slot"] += 1
    S["slot_at"], S["alerted"] = time.time(), False
    save_state()
    n = S["slot"]
    for c in guests():
        s = ST[station_of(user(c)["group"], n)]
        station_post(c, s, ("" if first else CFG["signal"] + "\n\n") + f"{s['emoji']} <b>Станция {n} из 4: «{esc(s['name'])}»</b>\n{esc(s['text'])}")
        ask_next(c, s["qs"])
    say(chat, f"Отправлено: станция {n} из 4 ({len(guests())} гостям)." + (" Это последняя." if n == 4 else ""))


def check_timers():
    if S.get("slot_at") and not S.get("alerted") and time.time() - S["slot_at"] >= (CFG["slot_minutes"] - 2) * 60:
        S["alerted"] = True
        save_state()
        broadcast(guests(), "⏳ Осталась 1 минута на станции. Проверьте, что ответы сохранены.")
        broadcast(orgs(), f"Через минуту сигнал: нажмите «{B_NEXT}»." if S["slot"] < 4 else "Станции заканчиваются, дальше перерыв.")


# ---------- гости: регистрация ----------
def register(chat, name):
    g = GROUPS[len(S["users"]) % len(GROUPS)]
    used = {u.get("code") for u in S["users"].values()}
    code = next(c for c in (str(random.randint(1000, 9999)) for _ in range(100000)) if c not in used)
    S["users"][str(chat)] = {"name": name[:40], "num": len(S["users"]) + 1, "group": g, "code": code, "ans": {}, "done": []}
    save_state()
    u = user(chat)
    send_card(chat, f"{esc(CFG['welcome'])}\n\nВы - <b>{esc(tag(u))}</b> 🤍\nНайдите табличку своей группы. "
                    "Задания станций будут приходить сюда.")
    if S["slot"]:
        s = ST[station_of(g, S["slot"])]
        station_post(chat, s, f"{s['emoji']} Сейчас идёт станция «{esc(s['name'])}». {esc(s['text'])}")
        ask_next(chat, s["qs"])


# ---------- обработка ----------
def on_callback(cq):
    chat = cq["message"]["chat"]["id"]
    data = cq.get("data", "")
    u = user(chat)
    note = ""
    if data == "cons":
        PENDING[chat] = {"what": "name"}
        tg("editMessageReplyMarkup", chat_id=chat, message_id=cq["message"]["message_id"], reply_markup={"inline_keyboard": []})
        send(chat, "Спасибо 🤍 Как вас зовут?")
    elif data.startswith("a:") and u:
        _, q, i = data.split(":")
        if S["phase"] != "collect":
            note = "Сбор анкет уже закрыт"
        elif q in Q:
            note = "Сохранено"
            tg("editMessageReplyMarkup", chat_id=chat, message_id=cq["message"]["message_id"], reply_markup={"inline_keyboard": []})
            save_answer(chat, q, Q[q]["opts"][int(i)])
    elif data.startswith("fill:") and u:
        ask_next(chat, ST[data[5:]]["qs"])
    elif is_org(chat):
        on_org_callback(chat, cq, data)
    tg("answerCallbackQuery", callback_query_id=cq["id"], text=note)


def on_org_message(chat, msg, text, cmd, arg):
    if msg.get("web_app_data"):
        try:
            d = json.loads(msg["web_app_data"]["data"])
        except ValueError:
            d = {}
        if d.get("o"):
            org_app_action(chat, d)
        else:
            say(chat, "Это пример приложения гостя - ответы из него никуда не сохраняются. "
                      "У гостей кнопка «🤍 Открыть приложение» появляется после регистрации.")
        return
    pend = PENDING.get(chat, {})
    what = pend.get("what")
    if what and not cmd and text not in (B_NEXT, B_PANEL, B_SEND, B_TABLE):
        PENDING.pop(chat, None)
        if what == "bc":
            ok = 0
            for c in set(audience(pend["aud"])):
                if c != chat:
                    r = tg("copyMessage", chat_id=c, from_chat_id=chat, message_id=msg["message_id"])
                    ok += bool(r and r.get("ok"))
            say(chat, f"Отправлено: {ok}.")
        elif what == "super":
            S["super"] = {"aud": pend["aud"], "at": datetime.now(MSK).strftime("%H:%M")}
            save_state()
            ok = 0
            for c in set(audience(pend["aud"])):
                send(c, f"✨ <b>Супер шанс +{CFG['super_chance_points']}!</b>")
                r = tg("copyMessage", chat_id=c, from_chat_id=chat, message_id=msg["message_id"])
                ok += bool(r and r.get("ok"))
            send(chat, f"Супер шанс отправлен: {ok}.", reply_markup=ikb([[("✅ Отметить выполнивших", "scm")], BACK]))
        elif what == "super_mark":
            done, miss = [], []
            for n in re.findall(r"\d+", text):
                g = find_guests(n)
                if g:
                    add_points(g[0], CFG["super_chance_points"], "super", chat, "Супер шанс")
                    done.append(f"№{n}")
                else:
                    miss.append(n)
            say(chat, f"✨ Начислено: {', '.join(done) or 'никому'}" + (f"\nНе нашёл номера: {', '.join(miss)}" if miss else ""))
        elif what in ("find", "left"):
            found = find_guests(text)
            if not found:
                say(chat, "Никого не нашёл. Попробуйте номер или часть имени.")
            elif what == "left":
                if len(found) > 1:
                    say(chat, "Нашлось несколько - напишите номер.")
                else:
                    send(chat, f"{esc(tag(user(found[0])))}, {esc(user(found[0])['name'])} ушёл(ла)?",
                         reply_markup=ikb([[("✅ Да", f"lfc:{found[0]}"), ("Нет", "x")]]))
            elif len(found) == 1:
                guest_card_admin(chat, found[0])
            else:
                send(chat, "Кого выбрать?", reply_markup=ikb([[(f"{tag(user(g))} {user(g)['name']}", f"g:{g}")] for g in found]))
        return
    if text == B_NEXT:
        n = S["slot"] + 1
        if n > 4:
            say(chat, "Все четыре станции уже пройдены.")
        else:
            send(chat, f"Отправить гостям {'старт станций' if n == 1 else 'сигнал перехода'}: станция {n} из 4?",
                 reply_markup=ikb([[("✅ Отправить", "nx!"), ("Отмена", "x")]]))
    elif text == B_PANEL:
        panel(chat)
    elif text == B_SEND:
        send(chat, "Кому отправить?", reply_markup=ikb([[("Всем гостям", "b:all")]]
                                                       + [[(f"Группе {g}", f"b:{i}")] for i, g in enumerate(GROUPS)]
                                                       + [[("Записавшимся заранее", "b:pre")], [("Организаторам", "b:org")]]))
    elif text == B_TABLE:
        send(chat, table_text(), reply_markup=table_kb())
    elif cmd == "/addorg":
        if not is_main(chat):
            say(chat, "Добавлять организаторов может только главный админ.")
        elif arg.strip().isdigit():
            make_org(int(arg.strip()), arg.strip())
            say(chat, f"Организатор {arg.strip()} добавлен. Пусть напишет боту /start.")
        else:
            say(chat, "Формат: /addorg 123456789")
    elif cmd == "/orgs":
        names = S.get("org_names", {})
        say(chat, f"🛠 <b>Организаторы: {len(orgs())}</b>\n" + "\n".join(
            f"{'👑 ' if is_main(o) else ''}{esc(names.get(str(o), str(o)))} ({o})" for o in orgs()))
    elif cmd == "/wipe":
        if not is_main(chat):
            say(chat, "Удалить данные может только главный админ.")
        elif arg.strip().lower() == "да":
            keep = S["orgs"]
            S.clear()
            S.update(fresh_state())
            S["orgs"] = keep
            save_state()
            say(chat, "Все данные гостей удалены: имена, ответы, баллы, журнал.")
        else:
            say(chat, "Это удалит всех гостей, ответы, баллы и журнал. Подтвердите: /wipe да")
    else:
        say(chat, "Кнопки организатора внизу 🤍")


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

    if cmd == "/cancel":
        PENDING.pop(chat, None)
        say(chat, "Отменено.")
        return
    if cmd == "/start":
        PENDING.pop(chat, None)
        if is_org(chat):
            S.setdefault("org_names", {})[str(chat)] = msg.get("from", {}).get("first_name", str(chat))
            save_state()
            say(chat, "🛠 Вы организатор «Раскрой меня». Кнопки внизу: станции, панель, рассылка, таблица.")
        elif u:
            say(chat, f"С возвращением, {esc(u['name'])}! Вы - {esc(tag(u))} 🤍")
        else:
            send(chat, esc(CFG["welcome"]) + "\n\n" + esc(CFG["consent"]),
                 reply_markup=ikb([[("✅ Согласен(на)", "cons")]]))
        return
    if is_org(chat):
        on_org_message(chat, msg, text, cmd, arg)
        return
    if ORG_PASSWORD and text == ORG_PASSWORD:
        make_org(chat, msg.get("from", {}).get("first_name", str(chat)))
        PENDING.pop(chat, None)
        say(chat, "🛠 Вы организатор «Раскрой меня». Сверху кнопка «🛠 Пульт организатора», ниже - кнопки в чате.")
        for o in orgs():
            if o != chat:
                send(o, f"🛠 Новый организатор: {esc(S['org_names'][str(chat)])}. Всего: {len(orgs())}")
        return
    if not u:
        if PENDING.get(chat, {}).get("what") == "name" and text and not cmd:
            PENDING.pop(chat, None)
            register(chat, text)
        else:
            send(chat, esc(CFG["consent"]), reply_markup=ikb([[("✅ Согласен(на)", "cons")]]))
        return
    if u.get("left"):
        say(chat, "Вы отмечены как ушедший гость. Если это ошибка - подойдите к организатору 🤍")
        return
    if msg.get("web_app_data"):
        try:
            data = json.loads(msg["web_app_data"]["data"])
        except ValueError:
            data = {}
        if data.get("t") == "ans":
            apply_answers(chat, data.get("a"))
        elif data.get("t") == "guess" and S["phase"] == "dealt":
            on_guess(chat, re.sub(r"\D", "", str(data.get("c", "")))[:4])
        elif data.get("t") == "guess":
            say(chat, "Игра «Найди человека» сейчас не идёт.")
        return
    # гость
    if text == B_PLAN:
        say(chat, plan_text(chat))
    elif text == B_PTS:
        hist = entries(chat)
        send_card(chat, f"⭐ <b>Ваши баллы: {points(chat)}</b>\n" + ("\n".join(
            f"{e['ts'][:5]} {e['pts']:+d} {esc(e['note'] or KIND[e['kind']])}" for e in hist if e["pts"]) or "Пока баллов нет - пройдите станции!"))
    elif text == B_ANS:
        rows = [[(f"{s['emoji']} Заполнить «{s['name']}»", f"fill:{k}")] for k, s in ST.items()
                if k not in u.get("done", [])] if S["phase"] == "collect" else []
        say(chat, answers_text(u), **({"reply_markup": ikb(rows)} if rows else {}))
    elif text == B_FIND:
        if S["phase"] in ("collect", "closed"):
            say(chat, "🔎 Игра начнётся после перерыва: тогда здесь появится анонимная анкета гостя из вашей группы.")
        elif not u.get("target"):
            say(chat, "У вас нет анкеты для поиска. Подойдите к организатору 🤍")
        else:
            say(chat, answers_text(user(u["target"]), anonymous=True)
                + f"\n\n🪪 Ваш код: <b>{u['code']}</b>\n"
                + ("✅ Вы уже нашли своего человека." if u.get("found") else
                   f"Нашли? Отправьте сюда его код или номер. Попыток осталось: {2 - u.get('tries', 0)}."))
    elif text == B_RULES:
        say(chat, CFG["rules"].replace("{prizes}", "\n".join(f"🎁 {esc(p)}" for p in CFG["prizes"])))
    elif u.get("asking") and text and not cmd and S["phase"] == "collect":
        save_answer(chat, u["asking"], text)
    elif S["phase"] == "dealt" and re.fullmatch(r"\d{1,4}", text):
        on_guess(chat, text)
    else:
        say(chat, "Выберите кнопку в меню внизу 🤍")


def main():
    if not BOT_TOKEN:
        raise SystemExit("Нет BOT_TOKEN")
    tg("deleteWebhook", drop_pending_updates=False)
    me = tg("getMe")
    if me and me.get("ok"):
        log("«Раскрой меня» запущен:", "@" + me["result"]["username"], "| организаторов:", len(orgs()))
    tg("setChatMenuButton", menu_button={"type": "commands"})
    tg("setMyCommands", commands=[{"command": "start", "description": "Меню"}])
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
