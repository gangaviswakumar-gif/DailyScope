import os
import requests

from datetime import datetime, timezone
from dotenv import load_dotenv

from database.db import (
    get_connection,
    create_table,
    assign_event,
    assign_missing_events,
    parse_date
)


load_dotenv()

API_KEY = os.getenv("GNEWS_API_KEY")
BASE_URL = "https://gnews.io/api/v4"
MAX_ARTICLES = 10


CATEGORIES = {
    "International": {
        "endpoint": "top-headlines",
        "params": {"category": "world"}
    },
    "National": {
        "endpoint": "top-headlines",
        "params": {"category": "nation", "country": "in"}
    },
    "Kerala": {
        "endpoint": "search",
        "params": {
            "q": '"Kerala" AND (government OR politics OR infrastructure OR policy)',
            "country": "in"
        }
    },
    "Local": {
        "endpoint": "search",
        "params": {
            "q": '"Thrissur" OR "Irinjalakuda" OR "Kochi" OR "Kozhikode" OR "Kannur" OR "Palakkad"',
            "country": "in"
        }
    },
    "Sports": {
        "endpoint": "top-headlines",
        "params": {"category": "sports", "country": "in"}
    },
    "Business": {
        "endpoint": "top-headlines",
        "params": {"category": "business", "country": "in"}
    },
    "Technology": {
        "endpoint": "top-headlines",
        "params": {"category": "technology", "country": "in"}
    },
    "Science": {
        "endpoint": "top-headlines",
        "params": {"category": "science", "country": "in"}
    },
    "Education": {
        "endpoint": "search",
        "params": {
            "q": "India AND (education OR university OR examination OR admission)",
            "country": "in"
        }
    },
    "Culture & Entertainment": {
        "endpoint": "search",
        "params": {
            "q": "(India OR Kerala) AND (culture OR festival OR cinema OR art OR heritage)",
            "country": "in"
        }
    }
}


def fetch_news(category, config):
    if not API_KEY:
        raise ValueError("GNEWS_API_KEY is missing in .env")

    endpoint = config["endpoint"]
    params = config["params"].copy()
    params["lang"] = "en"
    params["max"] = MAX_ARTICLES

    try:
        response = requests.get(
            f"{BASE_URL}/{endpoint}",
            params=params,
            headers={"X-Api-Key": API_KEY},
            timeout=30
        )
        response.raise_for_status()
        articles = response.json().get("articles", [])

        print(f"{category}: {len(articles)} articles fetched")
        return articles

    except requests.exceptions.RequestException as error:
        print(f"Error fetching {category}: {error}")
        return []


def save_articles(articles, category):
    conn = get_connection()
    saved = 0
    skipped = 0

    try:
        for article in articles:
            source = article.get("source") or {}
            title = article.get("title")
            url = article.get("url")

            if not title or not url:
                skipped += 1
                continue

            published_at = parse_date(article.get("publishedAt"))
            fetched_at = datetime.now(timezone.utc)

            try:
                row = conn.execute("""
                    INSERT INTO articles (
                        title,
                        description,
                        source,
                        url,
                        published_at,
                        category,
                        fetched_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (url) DO NOTHING
                    RETURNING id
                """, (
                    title,
                    article.get("description"),
                    source.get("name"),
                    url,
                    published_at,
                    category,
                    fetched_at
                )).fetchone()

                # Commit before assign_event(), because that function
                # opens a separate database connection.
                conn.commit()

                if row is None:
                    skipped += 1
                    continue

                article_id = row["id"]
                saved += 1

                event_id = assign_event(article_id)
                print(f"Article saved | Event ID: {event_id}")

            except Exception:
                conn.rollback()
                raise

        return saved, skipped

    finally:
        conn.close()


def collect_news():
    if not API_KEY:
        raise ValueError("GNEWS_API_KEY is missing in .env")

    create_table()

    print("\n========== DAILY SCOPE ==========")
    print("Processing previously collected articles...\n")

    assign_missing_events()

    total_fetched = 0
    total_saved = 0
    total_skipped = 0

    print("\nStarting news collection...\n")

    for category, config in CATEGORIES.items():
        print(f"\n========== {category} ==========")

        articles = fetch_news(category, config)
        saved, skipped = save_articles(articles, category)

        total_fetched += len(articles)
        total_saved += saved
        total_skipped += skipped

        print(f"New articles saved: {saved}")
        print(f"Articles skipped: {skipped}")

    print("\n========== COLLECTION SUMMARY ==========")
    print(f"Categories processed: {len(CATEGORIES)}")
    print(f"Total articles fetched: {total_fetched}")
    print(f"New articles saved: {total_saved}")
    print(f"Articles skipped: {total_skipped}")
    print("\nNews collection completed!")


if __name__ == "__main__":
    collect_news()
