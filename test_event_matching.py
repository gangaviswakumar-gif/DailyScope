
import os
import tempfile
from datetime import datetime, timezone

from database import db


def add_article(title, description):
    conn = db.get_connection()

    cursor = conn.execute("""
        INSERT INTO articles
        (title, description, source, url, published_at, fetched_at)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        title,
        description,
        "Test Source",
        f"https://example.com/{os.urandom(4).hex()}",
        datetime.now(timezone.utc).isoformat(),
        datetime.now(timezone.utc).isoformat()
    ))

    article_id = cursor.lastrowid
    conn.commit()
    conn.close()

    return article_id


def run_tests():
    original_db = db.DB_NAME
    passed = 0
    total = 3

    try:
        with tempfile.TemporaryDirectory() as folder:
            db.DB_NAME = os.path.join(folder, "test.db")
            db.create_table()

            # TEST 1: Same news should get the same event ID
            article1 = add_article(
                "Police arrest suspect in Palakkad school shooting",
                "Police investigate the Palakkad school shooting incident."
            )

            event1 = db.assign_event(article1)

            article2 = add_article(
                "Palakkad school shooting: police arrest another suspect",
                "Police continue investigation into the Palakkad school shooting."
            )

            event2 = db.assign_event(article2)

            print("\nTEST 1: Same event")
            print("Event IDs:", event1, event2)

            if event1 == event2:
                print("PASS")
                passed += 1
            else:
                print("FAIL")

            # TEST 2: Different developments should get separate events
            article3 = add_article(
                "Real Madrid announce starting lineup against PSV",
                "Real Madrid reveal their starting squad before the match."
            )

            event3 = db.assign_event(article3)

            article4 = add_article(
                "Real Madrid beat PSV 5-1 in Champions League",
                "Real Madrid defeat PSV and secure a major victory."
            )

            event4 = db.assign_event(article4)

            print("\nTEST 2: Different developments")
            print("Event IDs:", event3, event4)

            if event3 != event4:
                print("PASS")
                passed += 1
            else:
                print("FAIL")

            # TEST 3: Already assigned articles should not be reassigned
            previous_event = db.assign_event(article1)

            print("\nTEST 3: Existing assignment")
            print("Original:", event1)
            print("After reassignment:", previous_event)

            if previous_event == event1:
                print("PASS")
                passed += 1
            else:
                print("FAIL")

            print("\n==============================")
            print(f"RESULT: {passed}/{total} tests passed")
            print("==============================")

    finally:
        db.DB_NAME = original_db


if __name__ == "__main__":
    run_tests()
