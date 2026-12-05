
import os
import psycopg

from dotenv import load_dotenv

from embeddings.model import (
    MODEL_NAME,
    generate_embedding
)


# ---------------------------------------
# SETTINGS
# ---------------------------------------

TOP_K = 5

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")


# ---------------------------------------
# SEARCH FUNCTION
# ---------------------------------------

def search_articles(conn, query, top_k=TOP_K):

    query_embedding = generate_embedding(query)

    vector_string = "[" + ",".join(
        str(float(value)) for value in query_embedding
    ) + "]"

    with conn.cursor() as cur:

        cur.execute("""
            SELECT
                a.id,
                a.title,
                a.source,
                a.event_id,

                1 - (
                    e.embedding OPERATOR(extensions.<=>)
                    %s::extensions.vector(384)
                ) AS similarity

            FROM public.article_embeddings e

            JOIN public.articles a
                ON a.id = e.article_id

            WHERE e.model_name = %s

            ORDER BY
                e.embedding OPERATOR(extensions.<=>)
                %s::extensions.vector(384)

            LIMIT %s;
        """, (
            vector_string,
            MODEL_NAME,
            vector_string,
            top_k
        ))

        return cur.fetchall()


# ---------------------------------------
# GET REAL TEST QUERIES
# ---------------------------------------

def get_test_articles(conn, limit=10):

    with conn.cursor() as cur:

        cur.execute("""
            SELECT
                a.id,
                a.title,
                a.event_id
            FROM public.articles a

            JOIN public.article_embeddings e
                ON e.article_id = a.id

            WHERE e.model_name = %s

            ORDER BY RANDOM()
            LIMIT %s;
        """, (MODEL_NAME, limit))

        return cur.fetchall()


# ---------------------------------------
# MAIN TEST
# ---------------------------------------

def main():

    if not DATABASE_URL:
        raise ValueError("DATABASE_URL missing from .env")

    print("\nConnecting to Supabase...")

    with psycopg.connect(DATABASE_URL) as conn:

        # Check database coverage
        with conn.cursor() as cur:

            cur.execute("""
                SELECT COUNT(*)
                FROM public.article_embeddings
                WHERE model_name = %s;
            """, (MODEL_NAME,))

            total = cur.fetchone()[0]

        print("Available embeddings:", total)

        if total == 0:
            print("No embeddings found!")
            return

        test_articles = get_test_articles(conn)

        if not test_articles:
            print("No test articles found!")
            return

        print("\n======================================")
        print("FULL DATABASE RETRIEVAL TEST")
        print("======================================")

        for number, article in enumerate(test_articles, 1):

            article_id, title, event_id = article

            print("\n--------------------------------------")
            print(f"TEST {number}")
            print("--------------------------------------")

            print("Original article ID:", article_id)
            print("Original event ID:", event_id)
            print("Headline:", title)

            results = search_articles(
                conn,
                title,
                top_k=TOP_K
            )

            print("\nTOP MATCHES:")

            for rank, result in enumerate(results, 1):

                result_id = result[0]
                result_title = result[1]
                result_source = result[2]
                result_event_id = result[3]
                similarity = float(result[4])

                is_same_article = result_id == article_id

                print(f"\n{rank}. Article ID: {result_id}")
                print("Title:", result_title)
                print("Source:", result_source)
                print("Event ID:", result_event_id)
                print(f"Similarity: {similarity:.4f}")

                if is_same_article:
                    print("NOTE: This is the original article.")

    print("\n======================================")
    print("RETRIEVAL TEST COMPLETED")
    print("======================================")


if __name__ == "__main__":
    main()
