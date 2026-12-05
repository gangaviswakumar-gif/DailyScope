
import sqlite3

connection = sqlite3.connect(
    "file:dailyscope.db?mode=ro",
    uri=True
)

cursor = connection.cursor()

tables = cursor.execute("""
    SELECT name, sql
    FROM sqlite_master
    WHERE type = 'table'
    AND name NOT LIKE 'sqlite_%'
    ORDER BY name
""").fetchall()

for table_name, create_sql in tables:
    print("\n" + "=" * 65)
    print("TABLE:", table_name)
    print("=" * 65)

    print("\nCREATE STATEMENT:")
    print(create_sql)

    print("\nCOLUMNS:")
    columns = cursor.execute(
        f'PRAGMA table_info("{table_name}")'
    ).fetchall()

    for column in columns:
        print(column)

    count = cursor.execute(
        f'SELECT COUNT(*) FROM "{table_name}"'
    ).fetchone()[0]

    print("\nRECORD COUNT:", count)

connection.close()
