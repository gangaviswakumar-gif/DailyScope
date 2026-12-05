
import sqlite3
import os
import json

import psycopg
from psycopg.types.json import Jsonb
from dotenv import load_dotenv
from datetime import datetime, date


# =========================================
# 1. LOAD DATABASE CONNECTION
# =========================================

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise ValueError("DATABASE_URL missing from .env file")


# =========================================
# 2. DATE CONVERSION HELPERS
# =========================================

def convert_datetime(value):
    if value is None:
        return None

    return datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )


def convert_date(value):
    if value is None:
        return None

    return date.fromisoformat(value)


# =========================================
# 3. READ SQLITE DATA
# =========================================

sqlite_conn = sqlite3.connect(
    "file:dailyscope.db?mode=ro",
    uri=True
)

sqlite_cursor = sqlite_conn.cursor()

print("Reading SQLite database...")


# =========================================
# 4. MIGRATION
# =========================================

try:
    with psycopg.connect(DATABASE_URL) as pg_conn:

        with pg_conn.cursor() as pg:

            # ---------------------------------
            # EVENTS
            # ---------------------------------

            rows = sqlite_cursor.execute("""
                SELECT id, canonical_title, created_at,
                       importance_score, relevance_score,
                       credibility_score, recency_score,
                       coverage_score, ranking_score
                FROM events
                ORDER BY id
            """).fetchall()

            pg.executemany("""
                INSERT INTO public.events (
                    id, canonical_title, created_at,
                    importance_score, relevance_score,
                    credibility_score, recency_score,
                    coverage_score, ranking_score
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, [
                (
                    r[0], r[1], convert_datetime(r[2]),
                    r[3], r[4], r[5], r[6], r[7], r[8]
                )
                for r in rows
            ])

            print("Events migrated:", len(rows))


            # ---------------------------------
            # ARTICLES
            # ---------------------------------

            rows = sqlite_cursor.execute("""
                SELECT id, title, description, source,
                       url, published_at, category,
                       fetched_at, event_id
                FROM articles
                ORDER BY id
            """).fetchall()

            pg.executemany("""
                INSERT INTO public.articles (
                    id, title, description, source,
                    url, published_at, category,
                    fetched_at, event_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, [
                (
                    r[0], r[1], r[2], r[3], r[4],
                    convert_datetime(r[5]), r[6],
                    convert_datetime(r[7]), r[8]
                )
                for r in rows
            ])

            print("Articles migrated:", len(rows))


            # ---------------------------------
            # SELECTED NEWS
            # ---------------------------------

            rows = sqlite_cursor.execute("""
                SELECT id, report_date, category,
                       event_id, "rank", ranking_score,
                       selected_at
                FROM selected_news
                ORDER BY id
            """).fetchall()

            pg.executemany("""
                INSERT INTO public.selected_news (
                    id, report_date, category,
                    event_id, "rank", ranking_score,
                    selected_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, [
                (
                    r[0], convert_date(r[1]), r[2],
                    r[3], r[4], r[5],
                    convert_datetime(r[6])
                )
                for r in rows
            ])

            print("Selected news migrated:", len(rows))


            # ---------------------------------
            # REPORTS
            # ---------------------------------

            rows = sqlite_cursor.execute("""
                SELECT id, report_date, category,
                       event_id, title, summary,
                       background, impact, sources_json,
                       model_name, generated_at
                FROM reports
                ORDER BY id
            """).fetchall()

            pg.executemany("""
                INSERT INTO public.reports (
                    id, report_date, category,
                    event_id, title, summary,
                    background, impact, sources_json,
                    model_name, generated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s)
            """, [
                (
                    r[0], convert_date(r[1]), r[2],
                    r[3], r[4], r[5], r[6], r[7],
                    Jsonb(json.loads(r[8])),
                    r[9], convert_datetime(r[10])
                )
                for r in rows
            ])

            print("Reports migrated:", len(rows))


            # ---------------------------------
            # SOURCES
            # ---------------------------------

            rows = sqlite_cursor.execute("""
                SELECT source_name, credibility_score
                FROM sources
                ORDER BY source_name
            """).fetchall()

            pg.executemany("""
                INSERT INTO public.sources (
                    source_name, credibility_score
                )
                VALUES (%s, %s)
            """, rows)

            print("Sources migrated:", len(rows))


            # ---------------------------------
            # RESET IDENTITY SEQUENCES
            # ---------------------------------

            for table in [
                "events",
                "articles",
                "selected_news",
                "reports"
            ]:
                pg.execute(f"""
                    SELECT setval(
                        pg_get_serial_sequence(
                            'public.{table}', 'id'
                        ),
                        COALESCE(MAX(id), 1),
                        COUNT(*) > 0
                    )
                    FROM public.{table}
                """)

            print("\nIdentity sequences updated.")


            # ---------------------------------
            # VERIFY MIGRATION
            # ---------------------------------

            print("\n========== MIGRATION VERIFICATION ==========")

            expected = {
                "events": 120,
                "articles": 126,
                "selected_news": 67,
                "reports": 67,
                "sources": 60
            }

            for table, expected_count in expected.items():

                pg.execute(
                    f"SELECT COUNT(*) FROM public.{table}"
                )

                actual = pg.fetchone()[0]

                print(
                    f"{table}: "
                    f"Expected={expected_count}, "
                    f"Actual={actual}"
                )

                if actual != expected_count:
                    raise RuntimeError(
                        f"Count mismatch in {table}"
                    )

            print("\nALL RECORD COUNTS VERIFIED!")

    # Transaction committed successfully here.
    print("\n========== MIGRATION SUCCESSFUL ==========")

except Exception as error:
    print("\nMIGRATION FAILED!")
    print("Error:", error)
    print("PostgreSQL transaction rolled back.")

finally:
    sqlite_conn.close()
