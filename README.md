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

## «Раскрой меня» (сейчас по умолчанию)

`git pull && docker compose up -d --build`. Другие режимы через `.env`: `BOT_MODE=meet`, `pairs`, `quest`, `shop`.

Добавьте в `.env`:
```
ORGANIZER_IDS=111111111,222222222
ORG_PASSWORD=придумайте-пароль
```
Главный админ - `ADMIN_CHAT_ID` (может `/addorg ID` и `/wipe да`).
Тексты, цвета, логотипы, станции, призы, баллы и режим розыгрыша - `raskroy_config.json` (своя версия - `data/raskroy_config.json`).
Данные вечера - `data/raskroy.json`.
Mini App - `raskroy.html` на GitHub Pages (собирается командой `python3 build_app.py` из `raskroy_app.template.html` и конфига). Адрес меняется переменной `RASKROY_APP_URL`, пустое значение убирает кнопку. Карточки гостя рисует Pillow (`assets/`: шрифт Montserrat, логотипы).

## «С первого взгляда»

Включается строкой `BOT_MODE=meet` в `.env`.

Гости: `/start` и имя, бот сам даёт номер и группу (Искра, Звезда, Луна, Снежинка).
Организатор (ADMIN_CHAT_ID или код `admin_code`): «▶ Дальше», «🗒 Сценарий», «📣 Рассылка», «📊 Статистика»,
`/missing`, `/who Луна-5`, `/left Луна-5`, `/reset да`. Тексты и вопросы - `meet_config.json` (своя версия - в `data/`).

## «10 шагов навстречу»

Включается строкой `BOT_MODE=pairs` в `.env`.

Тексты, станции, наполнения и оттенки - в `pairs_config.json`. Свою версию кладите в `data/pairs_config.json`.
Участники пишут боту `/start`, имя и номер пары. Помощники - код `helper_code`, организатор - `admin_code` или ADMIN_CHAT_ID.
Организатор: «▶ Дальше» - следующий шаг вечера, «🗒 Сценарий» - любой шаг, «📣 Рассылка» - любое сообщение всем,
«📊 Статистика», «📍 Столы», `/reset да` - начать вечер заново.

## Квест «В поисках тепла»

Включается строкой `BOT_MODE=quest` в `.env`.

Настоящие ответы, подсказки и коды кладите в `data/quest_config.json` на сервере (образец - `quest_config.json` в репозитории). Репозиторий открытый, поэтому ответы в нём не храним.

Вход: капитан пишет боту код `KAP1`…`KAP4`, сопровождающий - `SOP1`…`SOP4`, организатор - `admin_code`.
Команды организатора: `/go` старт, `/score` счёт, `/teams` кто в игре, `/accept N` зачесть задание команде N, `/bonus N ±k` поправка очков, `/vote` и `/endvote` «Битва наборов», `/msg текст` всем, `/results` итоги всем, `/reset да` сброс.
