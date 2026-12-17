
from database.db import get_connection


def create_report_job():

    with get_connection() as conn:

        # Serialize report job creation.
        conn.execute("""
            LOCK TABLE public.report_jobs
            IN SHARE ROW EXCLUSIVE MODE
        """)

        # Check whether a report is already active.
        active_job = conn.execute("""
            SELECT id, status
            FROM public.report_jobs
            WHERE status IN ('queued', 'processing')
            ORDER BY id DESC
            LIMIT 1
        """).fetchone()

        if active_job:
            print("An active report job already exists.")
            print("Job ID:", active_job["id"])
            print("Status:", active_job["status"])

            return active_job["id"]

        # Find the latest successful report cutoff.
        previous_job = conn.execute("""
            SELECT id, cutoff_at
            FROM public.report_jobs
            WHERE status = 'completed'
            ORDER BY cutoff_at DESC
            LIMIT 1
        """).fetchone()

        window_start = (
            previous_job["cutoff_at"]
            if previous_job else None
        )

        # Prevent article writes during snapshot creation.
        conn.execute("""
            LOCK TABLE public.articles IN SHARE MODE
        """)

        # Use the database clock.
        cutoff_at = conn.execute("""
            SELECT clock_timestamp() AS cutoff_at
        """).fetchone()["cutoff_at"]

        # Determine the eligible article window.
        article_count = conn.execute("""
            SELECT COUNT(*) AS total
            FROM public.articles
            WHERE fetched_at <= %s
            AND (
                %s::timestamptz IS NULL
                OR fetched_at > %s
            )
        """, (
            cutoff_at,
            window_start,
            window_start
        )).fetchone()["total"]

        if article_count == 0:
            print("No new articles available.")
            return None

        # Create the report job.
        job = conn.execute("""
            INSERT INTO public.report_jobs (
                window_start,
                cutoff_at,
                status
            )
            VALUES (%s, %s, 'queued')
            RETURNING id
        """, (
            window_start,
            cutoff_at
        )).fetchone()

        job_id = job["id"]

        # Freeze eligible articles for this job.
        result = conn.execute("""
            INSERT INTO public.report_job_articles (
                job_id,
                article_id
            )
            SELECT %s, id
            FROM public.articles
            WHERE fetched_at <= %s
            AND (
                %s::timestamptz IS NULL
                OR fetched_at > %s
            )
        """, (
            job_id,
            cutoff_at,
            window_start,
            window_start
        ))

        snapshot_count = result.rowcount

        if snapshot_count != article_count:
            raise RuntimeError(
                "Article snapshot count mismatch."
            )

    # The transaction has now committed.
    print("\n========== REPORT JOB CREATED ==========")
    print("Job ID:", job_id)
    print("Window Start:", window_start)
    print("Cutoff:", cutoff_at)
    print("Articles in snapshot:", snapshot_count)
    print("Status: queued")
    print("========================================")

    return job_id


def inspect_report_job(job_id):

    with get_connection() as conn:

        job = conn.execute("""
            SELECT *
            FROM public.report_jobs
            WHERE id = %s
        """, (job_id,)).fetchone()

        if job is None:
            raise ValueError("Report job not found.")

        stats = conn.execute("""
            SELECT
                COUNT(*) AS total_articles,

                COUNT(a.event_id)
                    AS assigned_articles,

                COUNT(DISTINCT a.event_id)
                    AS unique_events,

                COUNT(*) FILTER (
                    WHERE EXISTS (
                        SELECT 1
                        FROM public.article_embeddings e
                        WHERE e.article_id = a.id
                        AND e.model_name =
                            'BAAI/bge-small-en-v1.5'
                    )
                ) AS embedded_articles

            FROM public.report_job_articles rja

            JOIN public.articles a
                ON a.id = rja.article_id

            WHERE rja.job_id = %s
        """, (job_id,)).fetchone()

        print("\n========== SNAPSHOT VERIFICATION ==========")

        print("Job ID:", job_id)
        print("Status:", job["status"])
        print("Total articles:", stats["total_articles"])
        print("Assigned articles:", stats["assigned_articles"])
        print("Unique events:", stats["unique_events"])
        print("Embedded articles:", stats["embedded_articles"])

        print(
            "Unassigned articles:",
            stats["total_articles"]
            - stats["assigned_articles"]
        )

        print(
            "Missing embeddings:",
            stats["total_articles"]
            - stats["embedded_articles"]
        )

        print("===========================================")

        return stats


if __name__ == "__main__":

    job_id = create_report_job()

    if job_id is not None:
        inspect_report_job(job_id)
