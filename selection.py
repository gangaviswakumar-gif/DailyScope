from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from database.db import get_connection, create_table, parse_date


MAX_EVENTS_PER_CATEGORY = 10
MIN_EVENTS_PER_CATEGORY = 7
MIN_RANKING_SCORE = 40

REPORT_TIMEZONE = ZoneInfo("Asia/Kolkata")

CATEGORIES = [
    "International",
    "National",
    "Kerala",
    "Local",
    "Sports",
    "Business",
    "Technology",
    "Science",
    "Education",
    "Culture & Entertainment"
]


def get_report_window():
    now = datetime.now(REPORT_TIMEZONE)

    report_end = now.replace(
        hour=7, minute=0, second=0, microsecond=0
    )

    if now < report_end:
        report_end -= timedelta(days=1)

    report_start = report_end - timedelta(days=1)

    return (
        report_start.astimezone(timezone.utc),
        report_end.astimezone(timezone.utc),
        report_end.date().isoformat()
    )


def get_category_events(conn, start_time, end_time):
    articles = conn.execute("""
        SELECT id, event_id, category, published_at, fetched_at
        FROM articles
        WHERE event_id IS NOT NULL
    """).fetchall()

    category_event_ids = {category: set() for category in CATEGORIES}

    for article in articles:
        category = article["category"]
        event_id = article["event_id"]

        if category not in category_event_ids:
            continue

        article_date = (
            parse_date(article["published_at"])
            or parse_date(article["fetched_at"])
        )

        if article_date and start_time <= article_date < end_time:
            category_event_ids[category].add(event_id)

    return category_event_ids


def select_news():
    create_table()
    conn = get_connection()

    try:
        start_time, end_time, report_date = get_report_window()

        print("\n========== DAILY SCOPE SELECTION ==========")
        print(f"Report date: {report_date}")
        print(f"Window starts: {start_time}")
        print(f"Window ends: {end_time}")

        category_event_ids = get_category_events(
            conn, start_time, end_time
        )

        # Rebuild this report date's selections in one transaction.
        conn.execute("""
            DELETE FROM selected_news
            WHERE report_date = %s
        """, (report_date,))

        total_selected = 0

        for category in CATEGORIES:
            print(f"\n========== {category} ==========")
            event_ids = sorted(category_event_ids[category])

            if not event_ids:
                print("No events found in this reporting period.")
                continue

            placeholders = ", ".join(["%s"] * len(event_ids))
            query = f"""
                SELECT id, canonical_title, ranking_score
                FROM events
                WHERE id IN ({placeholders})
                  AND ranking_score >= %s
                ORDER BY ranking_score DESC, id ASC
                LIMIT %s
            """

            selected_events = conn.execute(
                query,
                (*event_ids, MIN_RANKING_SCORE, MAX_EVENTS_PER_CATEGORY)
            ).fetchall()

            if not selected_events:
                print("No events met the minimum ranking score.")
                continue

            for position, event in enumerate(selected_events, start=1):
                conn.execute("""
                    INSERT INTO selected_news (
                        report_date,
                        category,
                        event_id,
                        rank,
                        ranking_score,
                        selected_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (report_date, category, event_id)
                    DO NOTHING
                """, (
                    report_date,
                    category,
                    event["id"],
                    position,
                    event["ranking_score"],
                    datetime.now(timezone.utc)
                ))

                total_selected += 1

                print(f"\nRank: {position}")
                print(f"Event ID: {event['id']}")
                print(f"Title: {event['canonical_title']}")
                print(f"Score: {event['ranking_score']}/100")

            count = len(selected_events)
            print(f"\nSelected {count} events.")

            if count < MIN_EVENTS_PER_CATEGORY:
                print(
                    "Note: Fewer than 7 qualifying events were available. "
                    "No low-quality stories were added."
                )

        conn.commit()

        print("\n========== SELECTION COMPLETED ==========")
        print(f"Total events selected: {total_selected}")

    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    select_news()
