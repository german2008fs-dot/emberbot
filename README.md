# Эмбер

Телеграм-бот «Эмбер» и его Mini App в одном репозитории.

- `index.html` — Mini App. Публикуется через GitHub Pages: https://german2008fs-dot.github.io/emberbot/
- `bot.py` — бот: открывает Mini App кнопкой «Собрать подарок» и пересылает заказы команде.
  Внешние библиотеки не нужны, только Python 3.10+.

## Запуск на сервере
«Эмбер» работает как отдельный проект Docker `ember`: своя папка, свой `.env`, свой контейнер `ember-bot`.
Порты наружу не открывает и не мешает другим сервисам на этом сервере.

```
git clone https://github.com/german2008fs-dot/emberbot /opt/emberbot
cd /opt/emberbot
sudo bash deploy/install.sh
```
Скрипт спросит токен бота от @BotFather. Адрес Mini App уже вписан в `.env.example`.

Потом напишите боту `/id`, впишите число в `.env` как `ADMIN_CHAT_ID` и выполните `docker compose up -d`.

Команды из `/opt/emberbot`:
- логи: `docker compose logs -f`
- перезапуск после правки `.env`: `docker compose up -d`
- обновить код: `sudo bash deploy/install.sh`
- остановить: `docker compose down`

## Переменные `.env`
- `BOT_TOKEN` — токен бота (обязательно)
- `ADMIN_CHAT_ID` — куда слать заказы (узнать: `/id` в боте)
- `WEBAPP_URL` — адрес Mini App, https

## «10 шагов навстречу» (сейчас по умолчанию)

`git pull && docker compose up -d --build` - бот становится ведущим парной игры.
Другие режимы: строка в `.env` `BOT_MODE=quest` (квест) или `BOT_MODE=shop` (магазин и запись).

Тексты, станции, наполнения и оттенки - в `pairs_config.json`. Свою версию кладите в `data/pairs_config.json`.
Участники пишут боту `/start`, имя и номер пары. Помощники - код `helper_code`, организатор - `admin_code` или ADMIN_CHAT_ID.
Организатор: «▶ Дальше» - следующий шаг вечера, «🗒 Сценарий» - любой шаг, «📣 Рассылка» - любое сообщение всем,
«📊 Статистика», «📍 Столы», `/reset да` - начать вечер заново.

## Квест «В поисках тепла»

Включается строкой `BOT_MODE=quest` в `.env`.

Настоящие ответы, подсказки и коды кладите в `data/quest_config.json` на сервере (образец - `quest_config.json` в репозитории). Репозиторий открытый, поэтому ответы в нём не храним.

Вход: капитан пишет боту код `KAP1`…`KAP4`, сопровождающий - `SOP1`…`SOP4`, организатор - `admin_code`.
Команды организатора: `/go` старт, `/score` счёт, `/teams` кто в игре, `/accept N` зачесть задание команде N, `/bonus N ±k` поправка очков, `/vote` и `/endvote` «Битва наборов», `/msg текст` всем, `/results` итоги всем, `/reset да` сброс.
