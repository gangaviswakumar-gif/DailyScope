
from database.db import get_connection, create_table

try:
    create_table()

    conn = get_connection()

    print("\n========== POSTGRESQL TEST ==========")

    for table in [
        "events",
        "articles",
        "selected_news",
        "reports",
        "sources"
    ]:

        result = conn.execute(
            f"SELECT COUNT(*) AS total FROM {table}"
        ).fetchone()

        print(f"{table}: {result['total']}")

    conn.close()

    print("\nPOSTGRESQL INTEGRATION TEST PASSED!")

except Exception as error:
    print("\nTEST FAILED!")
    print(error)
