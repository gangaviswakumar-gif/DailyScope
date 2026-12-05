
import os
import random
import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv
from sentence_transformers import util

from embeddings.model import MODEL_NAME, generate_embeddings


load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise ValueError("DATABASE_URL not found in .env")


def get_test_articles():

    with psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row
    ) as conn:

        with conn.cursor() as cur:

            # Find events containing at least two articles
            cur.execute("""
                SELECT event_id
                FROM public.articles
                WHERE event_id IS NOT NULL
                GROUP BY event_id
                HAVING COUNT(*) >= 2
                ORDER BY COUNT(*) DESC
                LIMIT 20
            """)

            event_ids = [
                row["event_id"] for row in cur.fetchall()
            ]

            if not event_ids:
                raise ValueError("No events with multiple articles found.")

            # Select one event for same-event testing
            event_id = event_ids[0]

            cur.execute("""
                SELECT id, title, description, event_id
                FROM public.articles
                WHERE event_id = %s
                ORDER BY id
                LIMIT 2
            """, (event_id,))

            same_event = cur.fetchall()

            # Find articles belonging to different events
            cur.execute("""
                SELECT a.id, a.title, a.description, a.event_id
                FROM public.articles a
                WHERE a.event_id IS NOT NULL
                AND a.event_id != %s
                ORDER BY a.id
                LIMIT 20
            """, (event_id,))

            different_articles = cur.fetchall()

    if len(same_event) < 2:
        raise ValueError("Could not find two articles for the same event.")

    if not different_articles:
        raise ValueError("Could not find articles from different events.")

    # Pick one unrelated-event candidate
    different_event = random.choice(different_articles)

    return same_event[0], same_event[1], different_event


def article_text(article):

    title = article["title"] or ""
    description = article["description"] or ""

    return f"{title}. {description}".strip()


def similarity(text1, text2):

    embeddings = generate_embeddings([text1, text2])

    score = util.cos_sim(
        embeddings[0],
        embeddings[1]
    ).item()

    return score


def run_test():

    print("Loading articles from Supabase...")

    article1, article2, article3 = get_test_articles()

    print("\n========== SELECTED ARTICLES ==========")

    print("\nArticle 1:")
    print("ID:", article1["id"])
    print("Event ID:", article1["event_id"])
    print("Title:", article1["title"])

    print("\nArticle 2 (same event):")
    print("ID:", article2["id"])
    print("Event ID:", article2["event_id"])
    print("Title:", article2["title"])

    print("\nArticle 3 (different event):")
    print("ID:", article3["id"])
    print("Event ID:", article3["event_id"])
    print("Title:", article3["title"])

    print("\nGenerating and comparing embeddings...")

    same_score = similarity(
        article_text(article1),
        article_text(article2)
    )

    different_score = similarity(
        article_text(article1),
        article_text(article3)
    )

    print("\n========== RESULTS ==========")

    print("Same-event similarity:", round(same_score, 4))
    print("Different-event similarity:", round(different_score, 4))

    print("\n========== EVALUATION ==========")

    if same_score > different_score:
        print("PASS: Same-event articles have higher similarity.")
    else:
        print("OBSERVATION: Different-event article has equal or higher similarity.")

    print("\nTEST COMPLETED!")


if __name__ == "__main__":
    run_test()
