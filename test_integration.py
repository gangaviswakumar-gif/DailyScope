from database.db import get_connection

REQUIRED_TABLES = {
    "articles",
    "events",
    "reports",
    "selected_news",
    "sources"
}


def main():
    conn = get_connection()

    try:
        print("Connected to PostgreSQL successfully.")

        rows = conn.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_type = 'BASE TABLE'
        """).fetchall()

        existing_tables = {row["table_name"] for row in rows}

        for table in sorted(REQUIRED_TABLES):
            if table in existing_tables:
                print(f"PASS: {table} exists")
            else:
                print(f"FAIL: {table} is missing")

        missing = REQUIRED_TABLES - existing_tables

        if missing:
            raise RuntimeError(f"Missing tables: {sorted(missing)}")

        for table in sorted(REQUIRED_TABLES):
            row = conn.execute(
                f"SELECT COUNT(*) AS total FROM {table}"
            ).fetchone()
            print(f"{table}: {row['total']} rows")

        print("\nDATABASE CONNECTION AND TABLE CHECK PASSED.")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
