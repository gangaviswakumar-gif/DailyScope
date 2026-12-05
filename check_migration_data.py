
import sqlite3
from datetime import datetime, date

conn = sqlite3.connect("dailyscope.db")
cursor = conn.cursor()

checks = {
    "events": ["created_at"],
    "articles": ["published_at", "fetched_at"],
    "selected_news": ["report_date", "selected_at"],
    "reports": ["report_date", "generated_at"]
}

print("========== TIMESTAMP VALIDATION ==========")

for table, columns in checks.items():
    for column in columns:
        values = cursor.execute(
            f'SELECT "{column}" FROM "{table}"'
        ).fetchall()

        invalid = 0
        empty = 0

        for (value,) in values:
            if value is None or not str(value).strip():
                empty += 1
                continue

            try:
                if column == "report_date":
                    date.fromisoformat(str(value))
                else:
                    datetime.fromisoformat(
                        str(value).replace("Z", "+00:00")
                    )
            except ValueError:
                invalid += 1

        print(
            f"{table}.{column}: "
            f"Total={len(values)}, "
            f"Empty={empty}, "
            f"Invalid={invalid}"
        )

conn.close()
