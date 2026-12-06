
import csv
from pathlib import Path
from collections import Counter

from database.db import (
    get_connection,
    build_idf,
    is_same_event
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent

INPUT_FILE = PROJECT_ROOT / "review_dataset_final.csv"

OUTPUT_FILE = (
    PROJECT_ROOT
    / "embeddings"
    / "full_dataset_diagnostics.csv"
)


def safe_divide(a, b):
    return a / b if b else 0.0


def diagnose_conditions(details):
    """
    Reproduces the current is_same_event() conditions
    so we can see which conditions pass or fail.
    """

    development_conflict = details.get(
        "development_conflict", False
    )

    # Current standard matching conditions
    standard_checks = {
        "score >= 40": details.get("score", 0) >= 40,
        "weighted_overlap >= 0.28":
            details.get("weighted_overlap", 0) >= 0.28,
        "combined_score >= 45":
            details.get("combined_score", 0) >= 45,
        "shared_anchors >= 1":
            len(details.get("shared_anchors", [])) >= 1,
    }

    # Current description-led matching conditions
    description_checks = {
        "description_score >= 50":
            details.get("description_score", 0) >= 50,
        "description_overlap >= 0.30":
            details.get("description_overlap", 0) >= 0.30,
        "description_anchors >= 4":
            len(details.get("shared_description_anchors", [])) >= 4,
        "combined_score >= 50":
            details.get("combined_score", 0) >= 50,
        "shared_anchors >= 4":
            len(details.get("shared_anchors", [])) >= 4,
    }

    standard_match = all(standard_checks.values())
    description_match = all(description_checks.values())

    if development_conflict:
        decision = "BLOCKED_BY_DEVELOPMENT_CONFLICT"
    elif standard_match:
        decision = "MATCHED_BY_STANDARD"
    elif description_match:
        decision = "MATCHED_BY_DESCRIPTION"
    else:
        decision = "REJECTED"

    failed_standard = [
        name for name, passed in standard_checks.items()
        if not passed
    ]

    failed_description = [
        name for name, passed in description_checks.items()
        if not passed
    ]

    return {
        "standard_match": standard_match,
        "description_match": description_match,
        "development_conflict": development_conflict,
        "decision_path": decision,
        "failed_standard_checks": failed_standard,
        "failed_description_checks": failed_description,
    }


def evaluate_dataset():

    print("\n========== FULL DATASET DIAGNOSTICS ==========\n")

    if not INPUT_FILE.exists():
        raise FileNotFoundError(
            f"Dataset not found: {INPUT_FILE}"
        )

    with open(INPUT_FILE, "r", encoding="utf-8-sig") as file:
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

        for index, row in enumerate(dataset, start=1):

            id1 = int(row["article_1_id"])
            id2 = int(row["article_2_id"])

            label = row["review_label"]

            expected = label == "same_event"

            article1 = articles.get(id1)
            article2 = articles.get(id2)

            if article1 is None or article2 is None:
                print(f"Skipping pair {id1}-{id2}: article missing")
                continue

            # Keep the same pair-level IDF approach
            idf = build_idf([article1, article2])

            actual, details = is_same_event(
                article1,
                article2,
                idf=idf
            )

            diagnostic = diagnose_conditions(details)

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

            decision_counts[diagnostic["decision_path"]] += 1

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

                "decision_path": diagnostic["decision_path"],
                "development_conflict":
                    diagnostic["development_conflict"],

                "standard_match":
                    diagnostic["standard_match"],
                "description_match":
                    diagnostic["description_match"],

                "score": details.get("score", 0),
                "title_score": details.get("title_score", 0),
                "title_overlap": details.get("title_overlap", 0),
                "description_score":
                    details.get("description_score", 0),
                "description_overlap":
                    details.get("description_overlap", 0),
                "combined_score":
                    details.get("combined_score", 0),
                "weighted_overlap":
                    details.get("weighted_overlap", 0),

                "shared_anchors":
                    ", ".join(map(str, details.get("shared_anchors", []))),

                "shared_description_anchors":
                    ", ".join(map(
                        str,
                        details.get("shared_description_anchors", [])
                    )),

                "failed_standard_checks":
                    " | ".join(diagnostic["failed_standard_checks"]),

                "failed_description_checks":
                    " | ".join(diagnostic["failed_description_checks"]),
            }

            results.append(result)

        # Metrics
        total = TP + FP + FN + TN

        accuracy = safe_divide(TP + TN, total)
        precision = safe_divide(TP, TP + FP)
        recall = safe_divide(TP, TP + FN)
        specificity = safe_divide(TN, TN + FP)
        f1 = safe_divide(
            2 * precision * recall,
            precision + recall
        )

        # Save detailed diagnostic CSV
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

        print("\n========== CONFUSION MATRIX ==========")
        print("TP:", TP)
        print("FP:", FP)
        print("FN:", FN)
        print("TN:", TN)

        print("\n========== PERFORMANCE ==========")
        print(f"Accuracy:    {accuracy * 100:.2f}%")
        print(f"Precision:   {precision * 100:.2f}%")
        print(f"Recall:      {recall * 100:.2f}%")
        print(f"Specificity: {specificity * 100:.2f}%")
        print(f"F1-score:    {f1 * 100:.2f}%")

        print("\n========== DECISION PATH COUNTS ==========")

        for name, count in decision_counts.items():
            print(f"{name}: {count}")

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
                print("Standard failures:",
                      result["failed_standard_checks"])
                print("Description failures:",
                      result["failed_description_checks"])
                print("Development conflict:",
                      result["development_conflict"])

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
                print("Standard match:", result["standard_match"])
                print("Description match:",
                      result["description_match"])
                print("Development conflict:",
                      result["development_conflict"])

        print("\nDiagnostic CSV saved to:")
        print(OUTPUT_FILE)

    finally:
        conn.close()


if __name__ == "__main__":
    evaluate_dataset()
