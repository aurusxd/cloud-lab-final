import time

from services import BUCKET, DEPENDENCY_ERRORS, QUEUE, db, log, queue, s3


def process(entry_id):
    with db() as cursor:
        cursor.execute(
            "SELECT poster_key FROM entries WHERE id = %s AND processed_at IS NULL FOR UPDATE",
            (entry_id,),
        )
        entry = cursor.fetchone()
        if entry is None:
            return
        size = s3.head_object(Bucket=BUCKET, Key=entry["poster_key"])["ContentLength"]
        cursor.execute(
            "UPDATE entries SET size_bytes = %s, processed_at = now() WHERE id = %s",
            (size, entry_id),
        )
    log.info("file_processed", extra={"fields": {"entry_id": entry_id, "size_bytes": size}})


def reconcile():
    # PostgreSQL keeps pending jobs even if Redis or the worker restarts.
    with db() as cursor:
        cursor.execute("SELECT id FROM entries WHERE processed_at IS NULL ORDER BY id LIMIT 20")
        pending = cursor.fetchall()
    for row in pending:
        try:
            process(row["id"])
        except DEPENDENCY_ERRORS as error:
            log.warning(
                "file_processing_failed",
                extra={"fields": {"entry_id": row["id"], "error_type": type(error).__name__}},
            )


def run():
    log.info("worker_started")
    next_scan = time.monotonic() + 10
    while True:
        try:
            if time.monotonic() >= next_scan:
                reconcile()
                next_scan = time.monotonic() + 10
            job = queue.brpop(QUEUE, timeout=2)
            if job:
                process(int(job[1]))
        except DEPENDENCY_ERRORS as error:
            log.warning("worker_retry", extra={"fields": {"error_type": type(error).__name__}})
            time.sleep(2)


if __name__ == "__main__":
    run()
