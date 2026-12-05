
import os
import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv

from embeddings.model import MODEL_NAME, generate_embedding


load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise ValueError("DATABASE_URL not found in .env file")


def format_vector(embedding):
    """Convert embedding into pgvector format."""

    return "[" + ",".join(
        str(float(value)) for value in embedding
    ) + "]"


def search_similar_articles(text, limit=5):

    # Generate embedding for the input text
    query_embedding = generate_embedding(text)
    vector_string = format_vector(query_embedding)

    print("\nSearching for similar articles...")

    with psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row
    ) as conn:

        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT
                    a.id,
                    a.title,
                    a.description,
                    a.source,
                    a.event_id,
                    1 - (e.embedding OPERATOR(extensions.<=>) %s::extensions.vector(384))
                        AS similarity
                FROM public.article_embeddings e
                JOIN public.articles a
                    ON a.id = e.article_id
                WHERE e.model_name = %s
                ORDER BY
                    e.embedding OPERATOR(extensions.<=>) %s::extensions.vector(384)
                LIMIT %s
                """,
                (
                    vector_string,
                    MODEL_NAME,
                    vector_string,
                    limit
                )
            )

            results = cur.fetchall()

    print("\n========== SIMILAR ARTICLES ==========")

    if not results:
        print("No articles found.")
        return []

    for article in results:

        print("\n----------------------------------")
        print("Article ID:", article["id"])
        print("Title:", article["title"])
        print("Source:", article["source"])
        print("Event ID:", article["event_id"])
        print(
            "Similarity:",
            round(float(article["similarity"]), 4)
        )

    return results


if __name__ == "__main__":

    test_article = (
        "India's space agency successfully launches "
        "a new spacecraft towards the Moon."
    )

    search_similar_articles(test_article, limit=5)
