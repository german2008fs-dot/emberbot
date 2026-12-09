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
