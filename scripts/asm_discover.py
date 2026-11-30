"""Разведка схемы ASM: какие таблицы/представления доступны и где координаты машин.

Только метаданные (ALL_TAB_COLUMNS) — лёгкие запросы, ничего не меняют.
Запуск: .venv/Scripts/python scripts/asm_discover.py
"""

import asyncio
import os
import sys

from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.asm import AsmClient, read_asm_config  # noqa: E402

COLUMNS = ("CAR_LATITUDE", "LAST_KNOWN_LAT_LON_UPD_DT", "DRIVER_NAME", "LATITUDE")


async def main() -> None:
    load_dotenv()
    client = AsmClient(read_asm_config(), os.environ["ASM_DB_PASSWORD"], None)
    try:
        cols = ", ".join(f"'{c}'" for c in COLUMNS)
        rows = await client.select(
            f"SELECT owner, table_name, column_name FROM all_tab_columns "
            f"WHERE column_name IN ({cols}) ORDER BY owner, table_name"
        )
        for r in rows:
            print(r["OWNER"], r["TABLE_NAME"], r["COLUMN_NAME"])
    finally:
        client.close()


if __name__ == "__main__":
    asyncio.run(main())
