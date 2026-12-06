
from datetime import timedelta

from database.db import (
    get_connection,
    get_article_datetime,
    build_idf,
    is_same_event,
    TIME_WINDOW_HOURS,
    AMBIGUOUS_SCORE_GAP
)

from embeddings.model import (
    MODEL_NAME,
    generate_embedding
)


def assign_event_hybrid(article_id, top_k=20):

    conn = get_connection()

    try:
        with conn.transaction():

            # 1. Fetch the new article
            article = conn.execute(
                """
                SELECT *
                FROM public.articles
                WHERE id = %s
                """,
                (article_id,)
            ).fetchone()

            if article is None:
                raise ValueError(
                    f"Article {article_id} not found."
                )

            # Preserve existing assignments
            if article["event_id"] is not None:
                print(
                    f"Article already belongs to event "
                    f"{article['event_id']}."
                )
                return article["event_id"]

            print("\nProcessing:", article["title"])

            # 2. Generate embedding
            text = (
                (article["title"] or "") + ". " +
                (article["description"] or "")
            ).strip()

            if not text.strip(". "):
                raise ValueError(
                    "Article has no text for embedding."
                )

            embedding = generate_embedding(text)
            embedding_string = str(embedding.tolist())

            # 3. Store embedding
            conn.execute(
                """
                INSERT INTO public.article_embeddings
                    (article_id, embedding, model_name)
                VALUES
                    (%s, %s::extensions.vector(384), %s)
                ON CONFLICT (article_id, model_name)
                DO NOTHING
                """,
                (
                    article_id,
                    embedding_string,
                    MODEL_NAME
                )
            )

            # 4. Calculate time window
            article_date = get_article_datetime(article)

            if article_date is None:
                raise ValueError(
                    "Article has no valid date."
                )

            lower_date = article_date - timedelta(
                hours=TIME_WINDOW_HOURS
            )

            upper_date = article_date + timedelta(
                hours=TIME_WINDOW_HOURS
            )

            # 5. Retrieve similar candidate articles
            candidates = conn.execute(
                """
                SELECT
                    a.id,
                    a.title,
                    a.description,
                    a.source,
                    a.published_at,
                    a.fetched_at,
                    a.event_id,

                    1 - (
                        e.embedding
                        OPERATOR(extensions.<=>)
                        %s::extensions.vector(384)
                    ) AS similarity

                FROM public.article_embeddings e

                JOIN public.articles a
                    ON a.id = e.article_id

                WHERE
                    e.model_name = %s
                    AND a.id <> %s
                    AND a.event_id IS NOT NULL
                    AND COALESCE(
                        a.published_at,
                        a.fetched_at
                    ) BETWEEN %s AND %s

                ORDER BY
                    e.embedding
                    OPERATOR(extensions.<=>)
                    %s::extensions.vector(384)

                LIMIT %s
                """,
                (
                    embedding_string,
                    MODEL_NAME,
                    article_id,
                    lower_date,
                    upper_date,
                    embedding_string,
                    top_k
                )
            ).fetchall()

            print(
                f"\nRetrieved {len(candidates)} candidates."
            )

            # 6. Apply existing rule-based safeguards
            event_scores = {}

            if candidates:

                idf = build_idf(
                    [article] + candidates
                )

                for candidate in candidates:

                    matched, details = is_same_event(
                        article,
                        candidate,
                        idf=idf
                    )

                    print(
                        f"Candidate {candidate['id']} | "
                        f"Event {candidate['event_id']} | "
                        f"Embedding: "
                        f"{candidate['similarity']:.4f} | "
                        f"Rule match: {matched}"
                    )

                    if not matched:
                        continue

                    score = details["score"]
                    candidate_event = candidate["event_id"]

                    # Keep the strongest match per event
                    if (
                        candidate_event not in event_scores
                        or score > event_scores[candidate_event]
                    ):
                        event_scores[candidate_event] = score

            # 7. Rank matching event groups
            ranked_events = sorted(
                event_scores.items(),
                key=lambda item: item[1],
                reverse=True
            )

            event_id = None

            if len(ranked_events) == 1:

                event_id = ranked_events[0][0]

            elif len(ranked_events) > 1:

                best_event, best_score = ranked_events[0]
                second_event, second_score = ranked_events[1]

                gap = best_score - second_score

                print("\nEvent comparison:")
                print("Best event:", best_event)
                print("Best score:", round(best_score, 2))
                print("Second event:", second_event)
                print("Second score:", round(second_score, 2))
                print("Score gap:", round(gap, 2))

                if gap >= AMBIGUOUS_SCORE_GAP:

                    event_id = best_event

                else:

                    print(
                        "AMBIGUOUS: Creating a new event."
                    )

            # 8. Create a new event if no safe match
            if event_id is None:

                result = conn.execute(
                    """
                    INSERT INTO public.events
                        (canonical_title, created_at)
                    VALUES (%s, NOW())
                    RETURNING id
                    """,
                    (article["title"],)
                ).fetchone()

                event_id = result["id"]

                print(
                    "Created new event:", event_id
                )

            # 9. Assign article to selected event
            conn.execute(
                """
                UPDATE public.articles
                SET event_id = %s
                WHERE id = %s
                """,
                (event_id, article_id)
            )

            print(
                f"\nArticle {article_id} assigned "
                f"to event {event_id}."
            )

            return event_id

    except Exception as error:

        print(
            "\nHYBRID MATCHING FAILED:",
            repr(error)
        )

        raise

    finally:
        conn.close()
