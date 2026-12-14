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

## Квест «В поисках тепла»

В `.env` добавьте `BOT_MODE=quest` и перезапустите: `docker compose up -d --build`.
Бот перестаёт быть магазином и становится ведущим квеста. Вернуть магазин: удалить строку `BOT_MODE=quest` и перезапустить.

Настоящие ответы, подсказки и коды кладите в `data/quest_config.json` на сервере (образец - `quest_config.json` в репозитории). Репозиторий открытый, поэтому ответы в нём не храним.

Вход: капитан пишет боту код `KAP1`…`KAP4`, сопровождающий - `SOP1`…`SOP4`, организатор - `admin_code`.
Команды организатора: `/go` старт, `/score` счёт, `/teams` кто в игре, `/accept N` зачесть задание команде N, `/bonus N ±k` поправка очков, `/vote` и `/endvote` «Битва наборов», `/msg текст` всем, `/results` итоги всем, `/reset да` сброс.
