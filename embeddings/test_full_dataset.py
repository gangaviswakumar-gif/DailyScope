
import csv
from pathlib import Path
from collections import Counter

from database.db import (
    get_connection,
    build_idf,
    has_action_conflict,
    is_same_event
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent

INPUT_FILE = PROJECT_ROOT / "review_dataset_final.csv"

OUTPUT_FILE = (
    PROJECT_ROOT
    / "embeddings"
    / "Really final.csv"
)


def safe_divide(a, b):
    return a / b if b else 0.0


def diagnose_conditions(article1, article2, details):
    """
    Reproduce all five matching routes and both conflict safeguards
    from the current database/db.py.
    """

    development_conflict = details.get(
        "development_conflict", False
    )

    action_conflict = has_action_conflict(
        article1,
        article2
    )

    title_score = details.get("title_score", 0)
    title_overlap = details.get("title_overlap", 0)

    description_score = details.get("description_score", 0)
    description_overlap = details.get("description_overlap", 0)

    combined_score = details.get("combined_score", 0)
    weighted_overlap = details.get("weighted_overlap", 0)

    shared_anchors = len(
        details.get("shared_anchors", [])
    )

    shared_title_anchors = len(
        details.get("shared_title_anchors", [])
    )

    shared_description_anchors = len(
        details.get("shared_description_anchors", [])
    )

    # Rule 1: Standard matching
    standard_match = (
        details.get("score", 0) >= 40
        and weighted_overlap >= 0.28
        and combined_score >= 45
        and shared_anchors >= 1
    )

    # Rule 2: Strong headline evidence
    headline_match = (
        title_score >= 60
        and title_overlap >= 0.45
        and combined_score >= 50
        and shared_title_anchors >= 3
    )

    # Rule 3: Paraphrase matching
    paraphrase_match = (
        title_score >= 40
        and weighted_overlap >= 0.30
        and combined_score >= 50
        and shared_anchors >= 4
        and shared_title_anchors >= 4
    )

    # Rule 4: Description matching
    description_match = (
        title_score >= 55
        and title_overlap >= 0.25
        and description_score >= 50
        and description_overlap >= 0.30
        and combined_score >= 50
        and shared_description_anchors >= 3
        and shared_title_anchors >= 2
    )

    # Rule 5: Entity-development matching
    entity_development_match = (
        title_score >= 45
        and title_overlap >= 0.18
        and description_score >= 50
        and combined_score >= 50
        and shared_anchors >= 6
        and shared_title_anchors >= 3
    )

    # Follow the same decision order as is_same_event()
    if development_conflict:
        decision = "BLOCKED_BY_DEVELOPMENT_CONFLICT"

    elif action_conflict:
        decision = "BLOCKED_BY_ACTION_CONFLICT"

    elif standard_match:
        decision = "MATCHED_BY_STANDARD"

    elif headline_match:
        decision = "MATCHED_BY_HEADLINE"

    elif paraphrase_match:
        decision = "MATCHED_BY_PARAPHRASE"

    elif description_match:
        decision = "MATCHED_BY_DESCRIPTION"

    elif entity_development_match:
        decision = "MATCHED_BY_ENTITY_DEVELOPMENT"

    else:
        decision = "REJECTED"

    diagnostic_match = decision.startswith("MATCHED_BY_")

    return {
        "standard_match": standard_match,
        "headline_match": headline_match,
        "paraphrase_match": paraphrase_match,
        "description_match": description_match,
        "entity_development_match": entity_development_match,

        "development_conflict": development_conflict,
        "action_conflict": action_conflict,

        "decision_path": decision,
        "diagnostic_match": diagnostic_match
    }


def evaluate_dataset():

    print("\n========== FULL DATASET DIAGNOSTICS ==========\n")

    if not INPUT_FILE.exists():
        raise FileNotFoundError(
            f"Dataset not found: {INPUT_FILE}"
        )

    with open(
        INPUT_FILE,
        "r",
        encoding="utf-8-sig"
    ) as file:

        dataset = list(csv.DictReader(file))

    print("Total labelled pairs:", len(dataset))

    article_ids = set()

    for row in dataset:
        article_ids.add(int(row["article_1_id"]))
        article_ids.add(int(row["article_2_id"]))

    conn = get_connection()

    try:

        rows = conn.execute(
            """
            SELECT *
            FROM public.articles
            WHERE id = ANY(%s)
            """,
            (list(article_ids),)
        ).fetchall()

        articles = {
            article["id"]: article
            for article in rows
        }

        print("Unique article IDs:", len(article_ids))
        print("Articles retrieved:", len(articles))

        TP = FP = FN = TN = 0

        results = []
        decision_counts = Counter()

        diagnostic_mismatches = 0

        for index, row in enumerate(dataset, start=1):

            id1 = int(row["article_1_id"])
            id2 = int(row["article_2_id"])

            label = row["review_label"]

            expected = label == "same_event"

            article1 = articles.get(id1)
            article2 = articles.get(id2)

            if article1 is None or article2 is None:
                print(
                    f"Skipping pair {id1}-{id2}: article missing"
                )
                continue

            # Pair-level IDF calculation
            idf = build_idf([
                article1,
                article2
            ])

            # Actual matcher decision
            actual, details = is_same_event(
                article1,
                article2,
                idf=idf
            )

            # Explain the decision using all five routes
            diagnostic = diagnose_conditions(
                article1,
                article2,
                details
            )

            # Verify that diagnostic logic agrees with the matcher
            diagnostic_matches_actual = (
                diagnostic["diagnostic_match"] == actual
            )

            if not diagnostic_matches_actual:
                diagnostic_mismatches += 1

            # Confusion matrix
            if expected and actual:
                TP += 1
                status = "TP"

            elif not expected and actual:
                FP += 1
                status = "FP"

            elif expected and not actual:
                FN += 1
                status = "FN"

            else:
                TN += 1
                status = "TN"

            decision_counts[
                diagnostic["decision_path"]
            ] += 1

            # Complete diagnostic result
            result = {

                "pair_number": index,

                "article_1_id": id1,
                "article_1_title": article1["title"],

                "article_2_id": id2,
                "article_2_title": article2["title"],

                "review_label": label,
                "expected": expected,
                "actual": actual,
                "result": status,

                "decision_path":
                    diagnostic["decision_path"],

                "diagnostic_matches_actual":
                    diagnostic_matches_actual,

                # All five matching routes
                "standard_match":
                    diagnostic["standard_match"],

                "headline_match":
                    diagnostic["headline_match"],

                "paraphrase_match":
                    diagnostic["paraphrase_match"],

                "description_match":
                    diagnostic["description_match"],

                "entity_development_match":
                    diagnostic["entity_development_match"],

                # Conflict safeguards
                "development_conflict":
                    diagnostic["development_conflict"],

                "action_conflict":
                    diagnostic["action_conflict"],

                # Similarity measurements
                "score":
                    details.get("score", 0),

                "title_score":
                    details.get("title_score", 0),

                "title_overlap":
                    details.get("title_overlap", 0),

                "description_score":
                    details.get("description_score", 0),

                "description_overlap":
                    details.get("description_overlap", 0),

                "combined_score":
                    details.get("combined_score", 0),

                "weighted_overlap":
                    details.get("weighted_overlap", 0),

                # Shared words and anchors
                "shared_anchors":
                    ", ".join(map(
                        str,
                        details.get("shared_anchors", [])
                    )),

                "shared_title_anchors":
                    ", ".join(map(
                        str,
                        details.get("shared_title_anchors", [])
                    )),

                "shared_description_anchors":
                    ", ".join(map(
                        str,
                        details.get("shared_description_anchors", [])
                    ))
            }

            results.append(result)

        # Calculate metrics
        total = TP + FP + FN + TN

        accuracy = safe_divide(
            TP + TN,
            total
        )

        precision = safe_divide(
            TP,
            TP + FP
        )

        recall = safe_divide(
            TP,
            TP + FN
        )

        specificity = safe_divide(
            TN,
            TN + FP
        )

        f1 = safe_divide(
            2 * precision * recall,
            precision + recall
        )

        # Save diagnostic CSV
        if results:

            with open(
                OUTPUT_FILE,
                "w",
                newline="",
                encoding="utf-8-sig"
            ) as file:

                writer = csv.DictWriter(
                    file,
                    fieldnames=results[0].keys()
                )

                writer.writeheader()
                writer.writerows(results)

        # Print confusion matrix
        print("\n========== CONFUSION MATRIX ==========")

        print("TP:", TP)
        print("FP:", FP)
        print("FN:", FN)
        print("TN:", TN)
        print("Total evaluated:", total)

        # Print performance
        print("\n========== PERFORMANCE ==========")

        print(f"Accuracy:    {accuracy * 100:.2f}%")
        print(f"Precision:   {precision * 100:.2f}%")
        print(f"Recall:      {recall * 100:.2f}%")
        print(f"Specificity: {specificity * 100:.2f}%")
        print(f"F1-score:    {f1 * 100:.2f}%")

        # Decision route counts
        print("\n========== DECISION PATH COUNTS ==========")

        for name, count in decision_counts.items():
            print(f"{name}: {count}")

        # Diagnostic consistency
        print("\n========== DIAGNOSTIC CONSISTENCY ==========")

        print(
            "Diagnostic/matcher mismatches:",
            diagnostic_mismatches
        )

        # False negatives
        print("\n========== FALSE NEGATIVES ==========")

        for result in results:

            if result["result"] == "FN":

                print("\n----------------------------------")

                print(
                    f"Pair: {result['article_1_id']}"
                    f" - {result['article_2_id']}"
                )

                print("Article 1:", result["article_1_title"])
                print("Article 2:", result["article_2_title"])

                print("Decision:", result["decision_path"])

                print(
                    "Development conflict:",
                    result["development_conflict"]
                )

                print(
                    "Action conflict:",
                    result["action_conflict"]
                )

                print(
                    "Shared title anchors:",
                    result["shared_title_anchors"]
                )

                print(
                    "Shared description anchors:",
                    result["shared_description_anchors"]
                )

        # False positives
        print("\n========== FALSE POSITIVES ==========")

        for result in results:

            if result["result"] == "FP":

                print("\n----------------------------------")

                print(
                    f"Pair: {result['article_1_id']}"
                    f" - {result['article_2_id']}"
                )

                print("Article 1:", result["article_1_title"])
                print("Article 2:", result["article_2_title"])

                print("Decision:", result["decision_path"])

                print(
                    "Standard match:",
                    result["standard_match"]
                )

                print(
                    "Headline match:",
                    result["headline_match"]
                )

                print(
                    "Paraphrase match:",
                    result["paraphrase_match"]
                )

                print(
                    "Description match:",
                    result["description_match"]
                )

                print(
                    "Entity-development match:",
                    result["entity_development_match"]
                )

                print(
                    "Development conflict:",
                    result["development_conflict"]
                )

                print(
                    "Action conflict:",
                    result["action_conflict"]
                )

        print("\nDiagnostic CSV saved to:")
        print(OUTPUT_FILE)

    finally:
        conn.close()


if __name__ == "__main__":
    evaluate_dataset()
