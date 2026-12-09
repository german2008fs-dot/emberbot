#!/usr/bin/env bash
# Запуск «Эмбера» на сервере. Отдельно от всего остального: свой проект Docker «ember»,
# своя папка и свой .env, порты наружу не открываются.
# Запуск из папки репозитория: sudo bash deploy/install.sh
# Повторный запуск обновляет код и перезапускает бота, настройки не спрашивает.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "$(id -u)" -ne 0 ]; then echo "Запустите от root: sudo bash deploy/install.sh"; exit 1; fi
if ! command -v docker >/dev/null 2>&1; then echo "Устанавливаю Docker…"; curl -fsSL https://get.docker.com | sh; fi

[ -f .env ] || cp .env.example .env
chmod 600 .env
val() { grep -E "^$1=" .env | tail -n 1 | cut -d= -f2- || true; }
put() { if grep -qE "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else echo "$1=$2" >> .env; fi; }

if [ -z "$(val BOT_TOKEN)" ]; then
  read -rsp "Токен бота «Эмбер» от @BotFather (символы не видны): " t; echo
  [[ "$t" =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] || { echo "Это не похоже на токен. Запустите ещё раз."; exit 1; }
  put BOT_TOKEN "$t"
fi
if [ -z "$(val WEBAPP_URL)" ]; then
  read -rp "Адрес Mini App (https://…): " u
  [[ "$u" == https://* ]] || { echo "Адрес должен начинаться с https://"; exit 1; }
  put WEBAPP_URL "$u"
fi

[ -d .git ] && git pull --ff-only || true
docker compose up -d --build
echo
echo "Готово. Логи: docker compose logs -f   (из этой папки)"
echo "Напишите боту /id и впишите число в .env как ADMIN_CHAT_ID, затем: docker compose up -d"
