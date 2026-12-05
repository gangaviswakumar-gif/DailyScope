
import sqlite3
import json

conn = sqlite3.connect("file:dailyscope.db?mode=ro", uri=True)
cursor = conn.cursor()

print("========== FOREIGN KEY CHECK ==========")

for table in ["articles", "reports", "selected_news"]:
    if table == "articles":
        query = """
        SELECT COUNT(*)
        FROM articles a
        LEFT JOIN events e ON a.event_id = e.id
        WHERE a.event_id IS NOT NULL AND e.id IS NULL
        """
    else:
        query = f"""
        SELECT COUNT(*)
        FROM {table} t
        LEFT JOIN events e ON t.event_id = e.id
        WHERE e.id IS NULL
        """

    count = cursor.execute(query).fetchone()[0]
    print(f"{table} invalid event references: {count}")

print("\n========== JSON CHECK ==========")

rows = cursor.execute(
    "SELECT id, sources_json FROM reports"
).fetchall()

invalid = 0

for report_id, data in rows:
    try:
        json.loads(data)
    except (json.JSONDecodeError, TypeError):
        invalid += 1
        print("Invalid JSON in report:", report_id)

print("Invalid JSON reports:", invalid)

print("\n========== DATABASE INTEGRITY ==========")
print(cursor.execute("PRAGMA integrity_check").fetchone()[0])

conn.close()
