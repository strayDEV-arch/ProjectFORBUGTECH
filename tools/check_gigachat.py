"""Проверка ключа GigaChat. По умолчанию токен и ключ в вывод не попадают."""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sverka.gigachat import DEFAULT_SCOPE, SCOPES, GigaChatError, client_for  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=SCOPES, default=DEFAULT_SCOPE)
    parser.add_argument("--ca-file", default="", help="PEM-файл сертификатов Минцифры")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--models", action="store_true", help="показать доступные модели чата")
    output.add_argument("--print-token", action="store_true", help="вывести краткоживущий токен в stdout")
    args = parser.parse_args()
    key = os.getenv("GIGACHAT_CREDENTIALS") or getpass.getpass("Ключ GigaChat: ")
    try:
        client = client_for({"gigachat_key": key, "gigachat_scope": args.scope, "gigachat_ca_file": args.ca_file})
        token = client.access_token()
        if args.print_token:
            print(token)
        elif args.models:
            print("\n".join(client.models()))
        else:
            print("GigaChat выдал токен доступа.")
    except GigaChatError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
