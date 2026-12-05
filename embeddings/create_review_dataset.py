
import os
import csv
import random
import re
from itertools import combinations

import numpy as np
import psycopg
from dotenv import load_dotenv

from embeddings.model import generate_embeddings, MODEL_NAME


# --------------------------------------------------
# SETTINGS
# --------------------------------------------------

OUTPUT_FILE = "embeddings/review_dataset.csv"

SAME_EVENT_LIMIT = 40
HIGH_SIMILARITY_LIMIT = 50
RANDOM_PAIR_LIMIT = 30

random.seed(42)

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")


# --------------------------------------------------
# FETCH ARTICLES
# --------------------------------------------------

print("\nConnecting to Supabase...")

with psycopg.connect(DATABASE_URL) as conn:
    with conn.cursor() as cur:
        cur.execute("""
            SELECT id, title, description, event_id
            FROM public.articles
            WHERE title IS NOT NULL
            ORDER BY id;
        """)

        articles = cur.fetchall()

print("Articles loaded:", len(articles))

if len(articles) < 2:
    raise ValueError("Not enough articles found.")


# --------------------------------------------------
# GENERATE EMBEDDINGS
# --------------------------------------------------

print("\nGenerating embeddings...")

texts = []

for article in articles:
    article_id, title, description, event_id = article

    text = title

    if description:
        text += ". " + description

    texts.append(text)

embeddings = generate_embeddings(texts)

print("Embeddings generated:", len(embeddings))


# --------------------------------------------------
# HELPER FUNCTIONS
# --------------------------------------------------

def normalize_title(title):
    title = title.lower()
    title = re.sub(r"[^a-z0-9 ]", "", title)
    return " ".join(title.split())


def make_pair(i, j, similarity, reason):
    a = articles[i]
    b = articles[j]

    return {
        "article_1_id": a[0],
        "article_1_title": a[1],
        "article_1_event_id": a[3],

        "article_2_id": b[0],
        "article_2_title": b[1],
        "article_2_event_id": b[3],

        "similarity": round(float(similarity), 4),
        "candidate_reason": reason,

        "review_label": "",
        "review_notes": ""
    }


# --------------------------------------------------
# FIND SAME EVENT ID PAIRS
# --------------------------------------------------

print("\nSelecting same-event candidates...")

event_groups = {}

for i, article in enumerate(articles):
    event_id = article[3]

    if event_id is not None:
        event_groups.setdefault(event_id, []).append(i)

same_event_pairs = []

for indices in event_groups.values():

    if len(indices) < 2:
        continue

    possible_pairs = list(combinations(indices, 2))

    # Avoid identical headlines dominating the evaluation.
    possible_pairs = [
        (i, j) for i, j in possible_pairs
        if normalize_title(articles[i][1])
        != normalize_title(articles[j][1])
    ]

    random.shuffle(possible_pairs)

    for i, j in possible_pairs:
        similarity = np.dot(embeddings[i], embeddings[j])

        same_event_pairs.append(
            make_pair(
                i, j, similarity,
                "same_existing_event_id"
            )
        )

random.shuffle(same_event_pairs)
same_event_pairs = same_event_pairs[:SAME_EVENT_LIMIT]


# --------------------------------------------------
# FIND DIFFERENT EVENT PAIRS
# --------------------------------------------------

print("Finding different-event candidates...")

different_pairs = []

for i, j in combinations(range(len(articles)), 2):

    event_1 = articles[i][3]
    event_2 = articles[j][3]

    if event_1 is None or event_2 is None:
        continue

    if event_1 == event_2:
        continue

    similarity = float(np.dot(embeddings[i], embeddings[j]))

    different_pairs.append((i, j, similarity))


# High-similarity different-event pairs
different_pairs.sort(key=lambda x: x[2], reverse=True)

high_pairs = different_pairs[:HIGH_SIMILARITY_LIMIT]

high_similarity_pairs = [
    make_pair(i, j, score, "high_similarity_different_event_ids")
    for i, j, score in high_pairs
]


# Random different-event pairs
remaining_pairs = different_pairs[HIGH_SIMILARITY_LIMIT:]

random.shuffle(remaining_pairs)

random_pairs = [
    make_pair(i, j, score, "random_different_event_ids")
    for i, j, score in remaining_pairs[:RANDOM_PAIR_LIMIT]
]


# --------------------------------------------------
# EXPORT CSV
# --------------------------------------------------

review_data = (
    same_event_pairs
    + high_similarity_pairs
    + random_pairs
)

random.shuffle(review_data)

os.makedirs("embeddings", exist_ok=True)

fieldnames = review_data[0].keys()

with open(OUTPUT_FILE, "w", newline="", encoding="utf-8-sig") as file:

    writer = csv.DictWriter(file, fieldnames=fieldnames)

    writer.writeheader()
    writer.writerows(review_data)


# --------------------------------------------------
# SUMMARY
# --------------------------------------------------

print("\n===================================")
print("REVIEW DATASET CREATED")
print("===================================")

print("Same-event candidates:", len(same_event_pairs))
print("High-similarity candidates:", len(high_similarity_pairs))
print("Random candidates:", len(random_pairs))

print("Total pairs:", len(review_data))

print("\nFile:", OUTPUT_FILE)
print("\nNext: Manually review the CSV.")
