
import sys
import os
import pandas as pd

from collections import Counter

# Ensure the project root is available for imports.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import database.db as db

# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

CSV_PATH = os.path.join(
    PROJECT_ROOT,
    "embeddings",
    "full_dataset_diagnostics.csv"
)

OUTPUT_PATH = os.path.join(
    PROJECT_ROOT,
    "embeddings",
    "matcher_diagnostics.csv"
)

ROUTE_COLUMNS = [
    "standard_match",
    "headline_match",
    "paraphrase_match",
    "description_match",
    "entity_development_match",
    "description_led_match"
]

# --------------------------------------------------
# LOAD DATA
# --------------------------------------------------

print("Loaded matcher from:", db.__file__)

df = pd.read_csv(CSV_PATH)

required_columns = [
    "article_1_id",
    "article_2_id",
    "expected"
]

missing = [
    column for column in required_columns
    if column not in df.columns
]

if missing:
    raise ValueError(
        f"Missing CSV columns: {missing}"
    )

# --------------------------------------------------
# LOAD ARTICLES
# --------------------------------------------------

conn = db.get_connection()

try:
    rows = conn.execute("""
        SELECT id, title, description, source,
               published_at, fetched_at, event_id, category
        FROM articles
    """).fetchall()

finally:
    conn.close()

articles = {
    row["id"]: row
    for row in rows
}

# Use one consistent IDF dictionary for the evaluation.
idf = db.build_idf(rows)

# --------------------------------------------------
# EVALUATE PAIRS
# --------------------------------------------------

results = []

for index, pair in df.iterrows():

    article_1_id = int(pair["article_1_id"])
    article_2_id = int(pair["article_2_id"])

    expected = str(pair["expected"]).strip().lower()

    article_1 = articles.get(article_1_id)
    article_2 = articles.get(article_2_id)

    if article_1 is None or article_2 is None:
        print(
            f"Skipping pair {article_1_id}, {article_2_id}: "
            "article not found"
        )
        continue

    matched, details = db.is_same_event(
        article_1,
        article_2,
        idf
    )

    actual = "same_event" if matched else "different_event"

    # Both different labels are negative for event matching.
    if expected in {"true", "1", "yes", "same_event"}:
        expected_same = True
    elif expected in {
        "false", "0", "no",
        "different_event",
        "same_topic_different_event"}:
        expected_same = False
    else:
        raise ValueError(f"Unknown expected label: {expected}")
    actual_same = matched

    if expected_same and actual_same:
        classification = "TP"
    elif not expected_same and actual_same:
        classification = "FP"
    elif expected_same and not actual_same:
        classification = "FN"
    else:
        classification = "TN"

    result = {
        "pair_number": index + 1,
        "article_1_id": article_1_id,
        "article_1_title": article_1["title"],
        "article_2_id": article_2_id,
        "article_2_title": article_2["title"],
        "expected": expected,
        "actual": actual,
        "classification": classification,
        "decision_path": details.get("decision_path", "UNKNOWN"),
        "score": details.get("score"),
        "title_score": details.get("title_score"),
        "title_overlap": details.get("title_overlap"),
        "description_score": details.get("description_score"),
        "description_overlap": details.get("description_overlap"),
        "combined_score": details.get("combined_score"),
        "weighted_overlap": details.get("weighted_overlap"),
        "shared_anchors": details.get("shared_anchors"),
        "shared_title_anchors": details.get(
            "shared_title_anchors"
        ),
        "shared_description_anchors": details.get(
            "shared_description_anchors"
        ),
        "distinctive_description_anchors": details.get(
            "distinctive_description_anchors"
        ),
        "development_conflict": details.get(
            "development_conflict"
        ),
        "action_conflict": details.get("action_conflict")
    }

    for route in ROUTE_COLUMNS:
        result[route] = details.get(route)

    results.append(result)

    # Print detailed diagnostics for the three problem pairs.
    if (article_1_id, article_2_id) in [
        (4, 73),
        (73, 4),
        (21, 224),  # Replace with the actual IDs if different.
        (61, 103),
        (103, 61)
    ]:
        print("\n" + "=" * 65)
        print("PAIR:", article_1_id, article_2_id)
        print("EXPECTED:", expected)
        print("ACTUAL:", actual)
        print("CLASSIFICATION:", classification)
        print("DECISION:", details.get("decision_path"))

        for route in ROUTE_COLUMNS:
            print(f"{route}: {details.get(route)}")

        print("Description score:", details.get("description_score"))
        print("Description overlap:", details.get("description_overlap"))
        print(
            "Shared description anchors:",
            details.get("shared_description_anchors")
        )
        print(
            "Distinctive description anchors:",
            details.get("distinctive_description_anchors")
        )

# --------------------------------------------------
# SAVE RESULTS
# --------------------------------------------------

result_df = pd.DataFrame(results)

result_df.to_csv(
    OUTPUT_PATH,
    index=False
)

# --------------------------------------------------
# METRICS
# --------------------------------------------------

counts = Counter(
    result["classification"]
    for result in results
)

tp = counts["TP"]
fp = counts["FP"]
fn = counts["FN"]
tn = counts["TN"]

total = tp + fp + fn + tn

accuracy = (tp + tn) / total if total else 0
precision = tp / (tp + fp) if (tp + fp) else 0
recall = tp / (tp + fn) if (tp + fn) else 0

f1 = (
    2 * precision * recall / (precision + recall)
    if precision + recall else 0
)

print("\n" + "=" * 65)
print("MATCHER EVALUATION")
print("=" * 65)

print("Total pairs:", total)
print("TP:", tp)
print("FP:", fp)
print("FN:", fn)
print("TN:", tn)

print(f"Accuracy:  {accuracy * 100:.2f}%")
print(f"Precision: {precision * 100:.2f}%")
print(f"Recall:    {recall * 100:.2f}%")
print(f"F1-score:  {f1 * 100:.2f}%")

print("\nDecision paths:")
print(
    result_df["decision_path"].value_counts().to_string()
)

print("\nSaved diagnostics to:")
print(OUTPUT_PATH)
