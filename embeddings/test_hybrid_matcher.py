
from database.db import (
    get_connection,
    build_idf,
    is_same_event
)

from database.hybrid_matcher import assign_event_hybrid

import uuid


# Manually verified labels
TEST_PAIRS = [
    (61, 102, True, "Sooryavanshi"),
    (61, 103, True, "Sooryavanshi"),
    (61, 104, True, "Sooryavanshi"),
    (6, 33, True, "Delhi cafe"),
    (4, 73, False, "Nvidia"),
    (86, 87, False, "Apple"),
    (63, 69, False, "Real Madrid"),
]


def test_known_pairs():

    print("\n========== PAIR EVALUATION ==========")

    conn = get_connection()

    passed = 0
    failed = 0

    try:

        for id1, id2, expected, name in TEST_PAIRS:

            print("\n-----------------------------------")
            print(f"{name}: Articles {id1} and {id2}")

            rows = conn.execute(
                """
                SELECT *
                FROM public.articles
                WHERE id IN (%s, %s)
                ORDER BY id
                """,
                (id1, id2)
            ).fetchall()

            if len(rows) != 2:
                print("SKIP: One or both articles are missing.")
                failed += 1
                continue

            article1 = rows[0]
            article2 = rows[1]

            # Rule-based evaluation
            idf = build_idf([article1, article2])

            actual, details = is_same_event(
                article1,
                article2,
                idf=idf
            )

            # Embedding similarity
            similarity_result = conn.execute(
                """
                SELECT
                    1 - (
                        e1.embedding
                        OPERATOR(extensions.<=>)
                        e2.embedding
                    ) AS similarity

                FROM public.article_embeddings e1

                JOIN public.article_embeddings e2
                    ON e1.model_name = e2.model_name

                WHERE
                    e1.article_id = %s
                    AND e2.article_id = %s
                """,
                (id1, id2)
            ).fetchone()

            similarity = (
                similarity_result["similarity"]
                if similarity_result else None
            )

            print("Expected:", "SAME" if expected else "DIFFERENT")
            print("Rule result:", "SAME" if actual else "DIFFERENT")

            if similarity is not None:
                print(f"Embedding similarity: {similarity:.4f}")
            else:
                print("Embedding similarity: Missing")

            print("\n--- Matching details ---")
            print("Final score:", details["score"])
            print("Title score:", details["title_score"])
            print("Title overlap:", details["title_overlap"])
            print("Combined score:", details["combined_score"])
            print("Weighted overlap:", details["weighted_overlap"])
            print("Shared anchors:", details["shared_anchors"])
            print("Shared title anchors:", details["shared_title_anchors"])
            print("Development conflict:", details["development_conflict"])
            print("Description score:", details["description_score"])
            print("Description overlap:", details["description_overlap"])
            print("Shared description anchors:",details["shared_description_anchors"]
)

            if actual == expected:
                print("\nPASS")
                passed += 1
            else:
                print("\nFAIL")
                failed += 1

    except Exception as error:
        print("\nPAIR TEST ERROR:", repr(error))
        raise

    finally:
        conn.close()

    print("\n========== PAIR RESULTS ==========")
    print("Passed:", passed)
    print("Failed:", failed)

    return passed, failed


def test_hybrid_assignment():

    print("\n========== HYBRID ASSIGNMENT TEST ==========")

    conn = get_connection()

    test_id = None
    expected_event = None

    try:

        # Find an existing article belonging to event 56
        original = conn.execute(
            """
            SELECT *
            FROM public.articles
            WHERE event_id = %s
            ORDER BY id
            LIMIT 1
            """,
            (56,)
        ).fetchone()

        if original is None:
            print("No article found for event 56.")
            return 0, 1

        expected_event = original["event_id"]

        print("Original:", original["title"])
        print("Expected event:", expected_event)

        # End the transaction started by the SELECT
        conn.commit()

        # Create a temporary duplicate
        unique_url = (
            "https://hybrid-test.local/"
            + str(uuid.uuid4())
        )

        result = conn.execute(
            """
            INSERT INTO public.articles
            (
                title,
                description,
                source,
                url,
                published_at,
                fetched_at,
                category
            )
            VALUES (%s, %s, %s, %s, %s, NOW(), %s)
            RETURNING id
            """,
            (
                original["title"],
                original["description"],
                original["source"],
                unique_url,
                original["published_at"],
                original["category"]
            )
        ).fetchone()

        test_id = result["id"]

        # IMPORTANT: Make the temporary article visible
        # to the separate connection used by the matcher.
        conn.commit()

        print("Temporary article:", test_id)

        # Run the actual hybrid matcher
        actual_event = assign_event_hybrid(test_id)

        print("\nExpected event:", expected_event)
        print("Actual event:", actual_event)

        if actual_event == expected_event:
            print("\nPASS: Hybrid assignment")
            return 1, 0

        print("\nFAIL: Hybrid assignment")
        return 0, 1

    except Exception as error:
        print("\nHYBRID TEST ERROR:", repr(error))
        return 0, 1

    finally:

        # Delete temporary data using a fresh connection
        if test_id is not None:

            cleanup_conn = get_connection()

            try:

                result = cleanup_conn.execute(
                    """
                    SELECT event_id
                    FROM public.articles
                    WHERE id = %s
                    """,
                    (test_id,)
                ).fetchone()

                assigned_event = (
                    result["event_id"] if result else None
                )

                cleanup_conn.execute(
                    """
                    DELETE FROM public.articles
                    WHERE id = %s
                    """,
                    (test_id,)
                )

                # Delete only a newly created, unreferenced event
                if (
                    assigned_event is not None
                    and assigned_event != expected_event
                ):

                    cleanup_conn.execute(
                        """
                        DELETE FROM public.events e
                        WHERE e.id = %s

                        AND NOT EXISTS (
                            SELECT 1
                            FROM public.articles a
                            WHERE a.event_id = e.id
                        )

                        AND NOT EXISTS (
                            SELECT 1
                            FROM public.reports r
                            WHERE r.event_id = e.id
                        )

                        AND NOT EXISTS (
                            SELECT 1
                            FROM public.selected_news s
                            WHERE s.event_id = e.id
                        )
                        """,
                        (assigned_event,)
                    )

                cleanup_conn.commit()

                print("\nTemporary data cleaned successfully.")

            except Exception as error:
                cleanup_conn.rollback()
                print("\nCLEANUP ERROR:", repr(error))

            finally:
                cleanup_conn.close()

        conn.close()


def main():

    pair_passed, pair_failed = test_known_pairs()

    hybrid_passed, hybrid_failed = test_hybrid_assignment()

    total_passed = pair_passed + hybrid_passed
    total_failed = pair_failed + hybrid_failed

    print("\n========== FINAL RESULTS ==========")
    print("Total passed:", total_passed)
    print("Total failed:", total_failed)

    if total_failed == 0:
        print("\nALL TESTS PASSED!")
    else:
        print("\nSOME TESTS FAILED. Review the output.")


if __name__ == "__main__":
    main()
