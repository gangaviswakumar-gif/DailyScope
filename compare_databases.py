
import sqlite3
import hashlib
from pathlib import Path

databases = ["dailyscope.db", "dailyscope_backup.db"]

def get_hash(filename):
    with open(filename, "rb") as file:
        return hashlib.sha256(file.read()).hexdigest()

def inspect_database(filename):
    connection = sqlite3.connect(
        f"file:{Path(filename).resolve().as_posix()}?mode=ro",
        uri=True
    )

    cursor = connection.cursor()

    tables = cursor.execute("""
        SELECT name FROM sqlite_master
        WHERE type = 'table'
        AND name NOT LIKE 'sqlite_%'
        ORDER BY name
    """).fetchall()

    print(f"\nDatabase: {filename}")

    for (table,) in tables:
        count = cursor.execute(
            f'SELECT COUNT(*) FROM "{table}"'
        ).fetchone()[0]

        print(f"{table}: {count} records")

    connection.close()


print("========== DATABASE HASH COMPARISON ==========")

for database in databases:
    print(f"\n{database}")
    print("SHA-256:", get_hash(database))

print("\n========== DATABASE CONTENTS ==========")

for database in databases:
    inspect_database(database)
