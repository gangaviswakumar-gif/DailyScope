import os
import json
import sys

from datetime import datetime, timezone

from dotenv import load_dotenv
from google import genai
from psycopg.types.json import Jsonb

from database.db import get_connection, create_table


load_dotenv()

API_KEY = os.getenv("GEMINI_API_KEY")
MODEL_NAME = "gemini-3.5-flash-lite"
MAX_ARTICLES_PER_EVENT = 5

if not API_KEY:
    raise ValueError("GEMINI_API_KEY not found in .env")

client = genai.Client(api_key=API_KEY)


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


RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "reports": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "event_id": {"type": "integer"},
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "background": {"type": "string"},
                    "impact": {"type": "string"}
                },
                "required": [
                    "event_id", "title", "summary",
                    "background", "impact"
                ],
                "additionalProperties": False
            }
        }
    },
    "required": ["reports"],
    "additionalProperties": False
}


def get_latest_report_date(conn):
    row = conn.execute("""
        SELECT MAX(report_date) AS report_date
        FROM selected_news
    """).fetchone()

    if row is None:
        return None

    return row["report_date"]


def get_category_events(conn, report_date, category):
    selected_events = conn.execute("""
        SELECT
            sn.event_id,
            sn.rank,
            e.canonical_title,
            e.ranking_score
        FROM selected_news sn
        JOIN events e ON sn.event_id = e.id
        WHERE sn.report_date = %s
          AND sn.category = %s
        ORDER BY sn.rank
    """, (report_date, category)).fetchall()

    results = []

    for event in selected_events:
        articles = conn.execute("""
            SELECT title, description, source, url, published_at
            FROM articles
            WHERE event_id = %s
            ORDER BY published_at DESC NULLS LAST
            LIMIT %s
        """, (event["event_id"], MAX_ARTICLES_PER_EVENT)).fetchall()

        if not articles:
            continue

        article_list = []
        for article in articles:
            article_list.append({
                "title": article["title"],
                "description": (article["description"] or "")[:1500],
                "source": article["source"],
                "published_at": (
                    article["published_at"].isoformat()
                    if article["published_at"] else None
                )
            })

        # Keep source URLs for the final report's JSONB field.
        sources = conn.execute("""
            SELECT source, url, published_at
            FROM articles
            WHERE event_id = %s
              AND url IS NOT NULL
            ORDER BY published_at DESC NULLS LAST
        """, (event["event_id"],)).fetchall()

        source_list = [
            {
                "source": row["source"],
                "url": row["url"],
                "published_at": (
                    row["published_at"].isoformat()
                    if row["published_at"] else None
                )
            }
            for row in sources
        ]

        results.append({
            "event_id": event["event_id"],
            "canonical_title": event["canonical_title"],
            "ranking_score": event["ranking_score"],
            "articles": article_list,
            "sources": source_list
        })

    return results


def generate_category_reports(conn, report_date, category):
    events = get_category_events(conn, report_date, category)

    if not events:
        print(f"No articles found for {category}.")
        return 0

    missing_events = []

    for event in events:
        existing = conn.execute("""
            SELECT id
            FROM reports
            WHERE report_date = %s
              AND category = %s
              AND event_id = %s
        """, (
            report_date, category, event["event_id"]
        )).fetchone()

        if existing is None:
            missing_events.append(event)

    if not missing_events:
        print(f"Reports already exist for {category}. Skipping.")
        return 0

    news_input = [
        {
            "event_id": event["event_id"],
            "headline": event["canonical_title"],
            "articles": event["articles"]
        }
        for event in missing_events
    ]

    prompt = f"""
You are the professional news editor of DailyScope.

Generate detailed, factual news reports for the following
selected {category} news events.

REPORT DATE: {report_date}
CATEGORY: {category}

NEWS DATA:
{json.dumps(news_input, ensure_ascii=False, indent=2)}

For EACH event:
1. Return the exact event_id provided.
2. Write a clear and informative headline.
3. Write a factual summary explaining what happened.
4. Explain the background using the supplied information.
5. Explain the impact, distinguishing confirmed facts
   from possible future consequences.

IMPORTANT RULES:
- Use only the information supplied in the articles.
- Do not invent names, dates, statistics or quotations.
- Do not introduce unsupported background information.
- If information is insufficient, say so clearly.
- Do not combine separate events.
- Return every supplied event exactly once.
- Keep the report informative and readable.
"""

    print(
        f"\nGenerating {len(missing_events)} reports for {category}..."
    )

    response = client.interactions.create(
        model=MODEL_NAME,
        input=prompt,
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": RESPONSE_SCHEMA
        }
    )

    generated_data = json.loads(response.output_text)
    generated_reports = generated_data.get("reports", [])

    allowed_events = {
        event["event_id"]: event for event in missing_events
    }

    saved_count = 0
    seen_ids = set()

    for report in generated_reports:
        event_id = report.get("event_id")

        if event_id not in allowed_events or event_id in seen_ids:
            continue

        required_fields = ("title", "summary", "background", "impact")
        if not all(isinstance(report.get(field), str) for field in required_fields):
            continue

        seen_ids.add(event_id)
        event = allowed_events[event_id]

        row = conn.execute("""
            INSERT INTO reports (
                report_date,
                category,
                event_id,
                title,
                summary,
                background,
                impact,
                sources_json,
                model_name,
                generated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (report_date, category, event_id)
            DO NOTHING
            RETURNING id
        """, (
            report_date,
            category,
            event_id,
            report["title"],
            report["summary"],
            report["background"],
            report["impact"],
            Jsonb(event["sources"]),
            MODEL_NAME,
            datetime.now(timezone.utc)
        )).fetchone()

        if row is not None:
            saved_count += 1

    missing_ids = set(allowed_events) - seen_ids
    if missing_ids:
        print(
            f"Warning: Gemini did not return "
            f"{len(missing_ids)} expected events."
        )

    print(f"Saved {saved_count} reports for {category}.")
    return saved_count


def generate_reports(report_date=None):
    create_table()
    conn = get_connection()

    try:
        if report_date is None:
            report_date = get_latest_report_date(conn)

        if report_date is None:
            print("No selected news found. Run selection.py first.")
            return

        print("\n========== DAILY SCOPE AI REPORT GENERATION ==========")
        print(f"Report date: {report_date}")
        print(f"Model: {MODEL_NAME}")

        total_saved = 0

        for category in CATEGORIES:
            try:
                saved = generate_category_reports(
                    conn, report_date, category
                )
                conn.commit()
                total_saved += saved

            except Exception as error:
                conn.rollback()
                print(f"Error generating {category} reports: {error}")

        print("\n========== GENERATION COMPLETE ==========")
        print(f"Total new reports saved: {total_saved}")

    finally:
        conn.close()


if __name__ == "__main__":
    selected_date = sys.argv[1] if len(sys.argv) > 1 else None
    generate_reports(selected_date)
