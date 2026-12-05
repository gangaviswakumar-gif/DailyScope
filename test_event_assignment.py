
import os
import tempfile
from datetime import datetime, timezone

import database.db as db


# Use a separate temporary database
with tempfile.TemporaryDirectory() as temp_folder:

    db.DB_NAME = os.path.join(temp_folder, "test.db")

    db.create_table()

    now = datetime.now(timezone.utc).isoformat()

    # Helper function to insert a test article
    def insert_article(title, description):

        conn = db.get_connection()

        cursor = conn.execute("""
            INSERT INTO articles (
                title,
                description,
                source,
                url,
                published_at,
                category,
                fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            title,
            description,
            "Test Source",
            "https://example.com/" + str(abs(hash(title))),
            now,
            "Kerala",
            now
        ))

        article_id = cursor.lastrowid

        conn.commit()
        conn.close()

        return article_id


    # --------------------------------
    # TEST 1: Same event
    # --------------------------------

    description = (
        "The Kerala High Court ordered schools in Kozhikode "
        "to close following heavy rainfall."
    )

    article1 = insert_article(
        "Kerala High Court orders school closure after heavy rainfall in Kozhikode",
        description
    )

    event1 = db.assign_event(article1)

    article2 = insert_article(
        "Kozhikode schools to remain closed after Kerala High Court order due to heavy rainfall",
        description
    )

    event2 = db.assign_event(article2)

    assert event1 == event2, "Same-event articles received different IDs"

    print("TEST 1 PASSED: Same event assigned the same event ID")


    # --------------------------------
    # TEST 2: Different event
    # --------------------------------

    article3 = insert_article(
        "ISRO successfully launches weather observation satellite from Sriharikota",
        "The Indian Space Research Organisation launched a new weather satellite."
    )

    event3 = db.assign_event(article3)

    assert event3 != event1, "Different events received the same ID"

    print("TEST 2 PASSED: Different event received a new event ID")


    # --------------------------------
    # TEST 3: Repeated assignment
    # --------------------------------

    repeated_event = db.assign_event(article1)

    assert repeated_event == event1, "Existing event assignment changed"

    print("TEST 3 PASSED: Existing assignment remained unchanged")


    # --------------------------------
    # TEST 4: Invalid article ID
    # --------------------------------

    result = db.assign_event(999999)

    assert result is None, "Invalid article ID should return None"

    print("TEST 4 PASSED: Invalid article handled correctly")

    # --------------------------------
    # TEST 5: Multiple collection cycles
    # --------------------------------

    cycle1 = insert_article(
        "India launches new lunar exploration mission",
        "ISRO announced a new lunar exploration mission from Sriharikota."
    )

    event_cycle1 = db.assign_event(cycle1)

    # Simulate a later collection cycle
    cycle2 = insert_article(
        "ISRO announces details of India's new lunar exploration mission",
        "India's space agency shared more information about its lunar exploration mission."
    )

    event_cycle2 = db.assign_event(cycle2)

    # Simulate another collection cycle
    cycle3 = insert_article(
        "India's lunar mission: ISRO reveals further mission details",
        "ISRO provided additional details about the upcoming lunar exploration mission."
    )

    event_cycle3 = db.assign_event(cycle3)

    assert event_cycle1 == event_cycle2 == event_cycle3, (
        "Articles from different collection cycles were not grouped correctly"
    )

    print("TEST 5 PASSED: Same event grouped across collection cycles")


    # --------------------------------
    # TEST 6: Unrelated development
    # --------------------------------

    unrelated = insert_article(
        "ISRO launches communication satellite for television services",
        "A communication satellite was launched to improve television broadcasting services."
    )

    unrelated_event = db.assign_event(unrelated)

    assert unrelated_event != event_cycle1, (
        "Unrelated development was incorrectly grouped"
    )

    print("TEST 6 PASSED: Unrelated development kept separate")


    print("\n========== ALL TESTS PASSED ==========")
