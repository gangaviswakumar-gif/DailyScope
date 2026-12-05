
import os
import psycopg

from dotenv import load_dotenv

from embeddings.generate_embeddings import (
    generate_and_store_batch
)

from embeddings.model import MODEL_NAME


# ---------------------------------------
# SETTINGS
# ---------------------------------------

BATCH_SIZE = 32

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")


# ---------------------------------------
# MAIN BACKFILL PROCESS
# ---------------------------------------

def backfill_embeddings():

    if not DATABASE_URL:
        raise ValueError("DATABASE_URL not found in .env")

    print("\nConnecting to Supabase...")

    with psycopg.connect(DATABASE_URL) as conn:

        # Count articles currently missing embeddings
        with conn.cursor() as cur:

            cur.execute("""
                SELECT COUNT(*)
                FROM public.articles a
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM public.article_embeddings e
                    WHERE e.article_id = a.id
                      AND e.model_name = %s
                );
            """, (MODEL_NAME,))

            total_missing = cur.fetchone()[0]

        print("Articles missing embeddings:", total_missing)

        if total_missing == 0:
            print("\nAll articles already have embeddings!")
            return

        processed = 0
        batch_number = 1

        while True:

            print(f"\nProcessing batch {batch_number}...")

            count = generate_and_store_batch(
                conn,
                batch_size=BATCH_SIZE
            )

            if count == 0:
                break

            processed += count

            print(f"Processed: {processed}/{total_missing}")

            batch_number += 1

    print("\n================================")
    print("BACKFILL COMPLETED")
    print("================================")

    print("New embeddings generated:", processed)


# ---------------------------------------
# RUN
# ---------------------------------------

if __name__ == "__main__":
    backfill_embeddings()
