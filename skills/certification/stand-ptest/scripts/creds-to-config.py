#!/usr/bin/env python3
"""Сборка config.yaml для Shannon из файла с учётными данными стенда (без вывода паролей).

Зачем: пароль целевого приложения Shannon хранит только в конфиге (переменные окружения в нём
не подставляются), а в чат секреты попадать не должны. Скрипт сам читает файл, который заказчик
положил (шара, 600-файл, пароль из менеджера), пишет config.yaml с правами 600 и печатает только
логин, длину пароля и длину текста (для настройки подгонки).

Формат файла учётных данных — YAML-подобно или `ключ=значение`; имена ключей:
  admin_login / admin_password            (или login / password)
  operator_login / operator_password      (или user_login / user_password)
  success_value   — необязательно: текст элемента, видимого только после входа

Шаблон конфига — `assets/config.yaml.example` (или свой), плейсхолдеры:
  {username} {password} {success_value}

Пример:
  python3 scripts/creds-to-config.py --creds creds.txt \
      --template config.template.yaml --role admin --out config.yaml
  python3 scripts/creds-to-config.py --creds creds.txt \
      --template config.template.yaml --role operator --out config-operator.yaml
"""
import argparse
import os
import re
import stat
import sys


def parse(path):
    raw = {}
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = re.match(r"^([A-Za-z0-9_ .-]+)\s*[:=]\s*(.*)$", line)
            if not m:
                continue
            key = m.group(1).strip().lower().replace(" ", "_").replace(".", "_")
            val = m.group(2).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            else:
                val = re.split(r"\s+#", val, maxsplit=1)[0].strip()
            if val:
                raw[key] = val
    return raw


def pick(raw, *names):
    for n in names:
        if raw.get(n):
            return raw[n]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--creds", required=True, help="файл с учётными данными стенда")
    ap.add_argument("--template", required=True, help="шаблон config.yaml с {username} {password} {success_value}")
    ap.add_argument("--out", required=True)
    ap.add_argument("--role", choices=["admin", "operator"], default="admin")
    ap.add_argument("--success-word", default=None, help="текст элемента после входа (если нет в файле учётных данных)")
    args = ap.parse_args()

    raw = parse(args.creds)
    if args.role == "admin":
        user = pick(raw, "admin_login", "admin_user", "login", "user", "username")
        pwd = pick(raw, "admin_password", "admin_pass", "password", "pass")
    else:
        user = pick(raw, "operator_login", "operator_user", "user_login")
        pwd = pick(raw, "operator_password", "operator_pass", "user_password")
    if not user or not pwd:
        sys.exit(f"не найдены учётные данные для роли {args.role}")
    if re.search(r"[<>]", user + pwd):
        sys.exit("значение содержит < или > — валидатор конфига Shannon такое отклоняет (потенциально опасный шаблон)")
    succ = pick(raw, "success_value", "success_text") or args.success_word or "Login"

    def q(v):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'

    tpl = open(args.template, encoding="utf-8").read()
    for ph in ("{username}", "{password}", "{success_value}"):
        if ph not in tpl:
            sys.exit(f"в шаблоне нет плейсхолдера {ph}")
    body = tpl.replace("{username}", q(user)).replace("{password}", q(pwd)).replace("{success_value}", q(succ))

    old = os.umask(0o077)
    try:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.chmod(args.out, 0o600)
    finally:
        os.umask(old)
    mode = stat.S_IMODE(os.stat(args.out).st_mode)
    print(f"config: {args.out} (права {oct(mode)}), роль {args.role}, логин: {user}, "
          f"success_condition={succ!r}, длина пароля: {len(pwd)}")


if __name__ == "__main__":
    main()
