#!/usr/bin/env bash
# Пуска API, работник и фронтенд заедно; спира се с Ctrl+C.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
if [ ! -x .venv/bin/python ]; then
  echo "Липсва .venv — вижте „Инсталиране“ в README.md." >&2
  exit 1
fi
exec .venv/bin/python -X utf8 -m sekretar.run
