
import os
import random
import numpy as np
import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv

from embeddings.model import generate_embeddings


load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise ValueError("DATABASE_URL not found in .env")


# Testing configuration
SAME_PAIR_LIMIT = 20
DIFFERENT_PAIR_LIMIT = 20
RANDOM_SEED = 42


def get_articles():

    with psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row
    ) as conn:

        with conn.cursor() as cur:

            cur.execute("""
                SELECT id, title, description, event_id
                FROM public.articles
                WHERE event_id IS NOT NULL
                AND title IS NOT NULL
                ORDER BY id
            """)

            return cur.fetchall()


def build_text(article):

    title = article["title"] or ""
    description = article["description"] or ""

    return f"{title}. {description}".strip()


def create_test_pairs(articles):

    rng = random.Random(RANDOM_SEED)

    # Group articles by event ID
    event_groups = {}

    for article in articles:
        event_id = article["event_id"]

        event_groups.setdefault(event_id, []).append(article)

    # Create same-event pairs
    same_pairs = []

    for event_id, group in event_groups.items():

        if len(group) >= 2:
            pair = rng.sample(group, 2)
            same_pairs.append(pair)

    rng.shuffle(same_pairs)
    same_pairs = same_pairs[:SAME_PAIR_LIMIT]

    # Create different-event pairs
    different_pairs = []
    attempts = 0

    while (
        len(different_pairs) < DIFFERENT_PAIR_LIMIT
        and attempts < 10000
    ):

        attempts += 1

        article1, article2 = rng.sample(articles, 2)

        if article1["event_id"] != article2["event_id"]:

            different_pairs.append([article1, article2])

    return same_pairs, different_pairs


def calculate_scores(same_pairs, different_pairs):

    # Collect unique articles so each embedding is generated once
    unique_articles = {}

    for pair in same_pairs + different_pairs:
        for article in pair:
            unique_articles[article["id"]] = article

    article_list = list(unique_articles.values())

    texts = [build_text(article) for article in article_list]

    print("\nGenerating embeddings for", len(texts), "articles...")

    embeddings = generate_embeddings(texts)

    # Map article IDs to their embedding positions
    positions = {
        article["id"]: index
        for index, article in enumerate(article_list)
    }

    def get_score(pair):

        index1 = positions[pair[0]["id"]]
        index2 = positions[pair[1]["id"]]

        return float(
            np.dot(embeddings[index1], embeddings[index2])
        )

    same_scores = [
        get_score(pair) for pair in same_pairs
    ]

    different_scores = [
        get_score(pair) for pair in different_pairs
    ]

    return same_scores, different_scores


def print_pairs(pairs, scores, label):

    print(f"\n========== {label} ==========")

    for i, (pair, score) in enumerate(zip(pairs, scores), 1):

        article1, article2 = pair

        print(f"\nPair {i}")
        print(
            f"Article 1: [{article1['id']}] "
            f"{article1['title']}"
        )
        print(
            f"Article 2: [{article2['id']}] "
            f"{article2['title']}"
        )
        print("Similarity:", round(score, 4))


def print_statistics(same_scores, different_scores):

    print("\n========== SUMMARY ==========")

    if same_scores:
        print("\nSame-event pairs:")
        print("Count:", len(same_scores))
        print("Average:", round(np.mean(same_scores), 4))
        print("Minimum:", round(np.min(same_scores), 4))
        print("Maximum:", round(np.max(same_scores), 4))

    if different_scores:
        print("\nDifferent-event pairs:")
        print("Count:", len(different_scores))
        print("Average:", round(np.mean(different_scores), 4))
        print("Minimum:", round(np.min(different_scores), 4))
        print("Maximum:", round(np.max(different_scores), 4))

    if same_scores and different_scores:

        # Compare all same-event scores against all
        # different-event scores.
        comparisons = [
            same > different
            for same in same_scores
            for different in different_scores
        ]

        separation = np.mean(comparisons) * 100

        print(
            "\nSame-event scores higher than different-event scores:",
            f"{separation:.2f}%"
        )


def run_evaluation():

    print("Loading articles from Supabase...")

    articles = get_articles()

    print("Total articles:", len(articles))

    same_pairs, different_pairs = create_test_pairs(articles)

    print("\nSame-event pairs selected:", len(same_pairs))
    print("Different-event pairs selected:", len(different_pairs))

    if not same_pairs or not different_pairs:
        print("Not enough articles to perform the evaluation.")
        return

    same_scores, different_scores = calculate_scores(
        same_pairs,
        different_pairs
    )

    print_pairs(
        same_pairs,
        same_scores,
        "SAME-EVENT PAIRS"
    )

    print_pairs(
        different_pairs,
        different_scores,
        "DIFFERENT-EVENT PAIRS"
    )

    print_statistics(same_scores, different_scores)

    print("\nEVALUATION COMPLETED!")


if __name__ == "__main__":
    run_evaluation()
