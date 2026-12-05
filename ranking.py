from datetime import datetime, timezone

from database.db import get_connection, create_table, parse_date


MAX_IMPORTANCE = 25
MAX_RELEVANCE = 25
MAX_CREDIBILITY = 20
MAX_RECENCY = 15
MAX_COVERAGE = 15


IMPORTANCE_KEYWORDS = {
    "critical": [
        "disaster", "earthquake", "flood", "cyclone", "war",
        "terrorist attack", "emergency", "major accident", "pandemic"
    ],
    "high": [
        "election", "government policy", "supreme court", "high court",
        "budget", "economic crisis", "resignation", "rescue operation",
        "major breakthrough", "international agreement"
    ],
    "medium": [
        "infrastructure", "development", "education policy", "investment",
        "technology", "research", "championship", "unemployment",
        "price hike", "protest"
    ]
}


def calculate_importance(title, descriptions):
    text = (title + " " + descriptions).lower()

    if any(word in text for word in IMPORTANCE_KEYWORDS["critical"]):
        return 25
    if any(word in text for word in IMPORTANCE_KEYWORDS["high"]):
        return 20
    if any(word in text for word in IMPORTANCE_KEYWORDS["medium"]):
        return 15
    return 8


def calculate_relevance(title, descriptions, categories):
    text = (title + " " + descriptions).lower()
    categories = set(categories)

    if categories.intersection({"Kerala", "Local"}):
        return 25
    if "kerala" in text:
        return 25
    if "National" in categories or "india" in text:
        return 22
    if "International" in categories:
        return 12
    return 15


def calculate_credibility(sources, conn):
    if not sources:
        return 10

    scores = []

    for source in sources:
        row = conn.execute("""
            SELECT credibility_score
            FROM sources
            WHERE LOWER(source_name) = LOWER(%s)
        """, (source,)).fetchone()

        if row is None:
            credibility = 50
            conn.execute("""
                INSERT INTO sources (source_name, credibility_score)
                VALUES (%s, %s)
                ON CONFLICT (source_name) DO NOTHING
            """, (source, credibility))
        else:
            credibility = row["credibility_score"]

        scores.append(credibility)

    average_score = sum(scores) / len(scores)
    return round((average_score / 100) * MAX_CREDIBILITY, 2)


def calculate_recency(dates):
    valid_dates = [date for date in dates if date is not None]

    if not valid_dates:
        return 0

    latest_date = max(valid_dates)
    now = datetime.now(timezone.utc)

    age_hours = max(0, (now - latest_date).total_seconds() / 3600)

    if age_hours <= 3:
        return 15
    if age_hours <= 6:
        return 12
    if age_hours <= 12:
        return 9
    if age_hours <= 24:
        return 6
    if age_hours <= 48:
        return 3
    return 0


def calculate_coverage(sources):
    count = len(set(sources))

    if count >= 5:
        return 15
    if count == 4:
        return 12
    if count == 3:
        return 9
    if count == 2:
        return 6
    if count == 1:
        return 3
    return 0


def rank_events():
    create_table()
    conn = get_connection()
    ranked_events = []

    try:
        events = conn.execute("""
            SELECT id, canonical_title
            FROM events
        """).fetchall()

        for event in events:
            articles = conn.execute("""
                SELECT title, description, source, category,
                       published_at, fetched_at
                FROM articles
                WHERE event_id = %s
            """, (event["id"],)).fetchall()

            if not articles:
                continue

            titles = [article["title"] or "" for article in articles]
            descriptions = [
                article["description"] or "" for article in articles
            ]
            sources = list({
                article["source"]
                for article in articles
                if article["source"]
            })
            categories = [
                article["category"]
                for article in articles
                if article["category"]
            ]

            dates = []
            for article in articles:
                date = (
                    parse_date(article["published_at"])
                    or parse_date(article["fetched_at"])
                )
                if date:
                    dates.append(date)

            title = event["canonical_title"] or ""
            combined_descriptions = " ".join(descriptions + titles)

            importance = calculate_importance(title, combined_descriptions)
            relevance = calculate_relevance(
                title, combined_descriptions, categories
            )
            credibility = calculate_credibility(sources, conn)
            recency = calculate_recency(dates)
            coverage = calculate_coverage(sources)

            total_score = round(
                importance + relevance + credibility + recency + coverage,
                2
            )

            conn.execute("""
                UPDATE events
                SET importance_score = %s,
                    relevance_score = %s,
                    credibility_score = %s,
                    recency_score = %s,
                    coverage_score = %s,
                    ranking_score = %s
                WHERE id = %s
            """, (
                importance, relevance, credibility, recency,
                coverage, total_score, event["id"]
            ))

            ranked_events.append({
                "id": event["id"],
                "title": title,
                "importance": importance,
                "relevance": relevance,
                "credibility": credibility,
                "recency": recency,
                "coverage": coverage,
                "total": total_score
            })

        conn.commit()

    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    ranked_events.sort(key=lambda item: item["total"], reverse=True)

    print("\n========== DAILY SCOPE RANKINGS ==========")

    for position, event in enumerate(ranked_events, start=1):
        print(f"\nRank: {position}")
        print(f"Event ID: {event['id']}")
        print(f"Title: {event['title']}")
        print(f"Importance: {event['importance']}/25")
        print(f"Relevance: {event['relevance']}/25")
        print(f"Credibility: {event['credibility']}/20")
        print(f"Recency: {event['recency']}/15")
        print(f"Coverage: {event['coverage']}/15")
        print(f"FINAL SCORE: {event['total']}/100")

    print("\n========== RANKING COMPLETED ==========")
    print(f"Events ranked: {len(ranked_events)}")


if __name__ == "__main__":
    rank_events()
