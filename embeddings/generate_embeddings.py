
from embeddings.model import (
    MODEL_NAME,
    generate_embeddings
)


def generate_and_store_batch(conn, batch_size=32):

    # Fetch articles that do not have embeddings yet
    with conn.cursor() as cur:

        cur.execute("""
            SELECT
                a.id,
                a.title,
                a.description
            FROM public.articles a
            WHERE NOT EXISTS (
                SELECT 1
                FROM public.article_embeddings e
                WHERE e.article_id = a.id
                  AND e.model_name = %s
            )
            ORDER BY a.id
            LIMIT %s;
        """, (MODEL_NAME, batch_size))

        articles = cur.fetchall()

    if not articles:
        return 0

    # Prepare article text
    article_ids = []
    texts = []

    for article_id, title, description in articles:

        text = title or ""

        if description:
            text += ". " + description

        article_ids.append(article_id)
        texts.append(text)

    # Generate embeddings
    embeddings = generate_embeddings(texts)

    # Prepare database records
    records = []

    for article_id, embedding in zip(article_ids, embeddings):

        vector_string = "[" + ",".join(
            str(float(value)) for value in embedding
        ) + "]"

        records.append((
            article_id,
            vector_string,
            MODEL_NAME
        ))

    # Store embeddings
    try:
        with conn.cursor() as cur:

            cur.executemany("""
                INSERT INTO public.article_embeddings
                (article_id, embedding, model_name)
                VALUES (
                    %s,
                    %s::extensions.vector(384),
                    %s
                )
                ON CONFLICT (article_id, model_name)
                DO NOTHING;
            """, records)

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    return len(records)
