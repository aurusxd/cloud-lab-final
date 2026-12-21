from uuid import uuid4

from flask import Flask, jsonify, request
from redis.exceptions import RedisError
from werkzeug.utils import secure_filename

from services import BUCKET, DEPENDENCY_ERRORS, INSTANCE_ID, QUEUE, db, log, queue, s3

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024


@app.after_request
def log_response(response):
    log.info(
        "http_request",
        extra={
            "fields": {
                "method": request.method,
                "route": request.url_rule.rule if request.url_rule else None,
                "status": response.status_code,
            }
        },
    )
    return response


@app.errorhandler(413)
def request_too_large(_error):
    return jsonify(error="Размер запроса превышает 10 МиБ"), 413


@app.get("/live")
def live():
    return jsonify(status="ok")


@app.get("/health")
def health():
    try:
        with db() as cursor:
            cursor.execute("SELECT id FROM entries LIMIT 1")
        s3.head_bucket(Bucket=BUCKET)
        queue.ping()
    except DEPENDENCY_ERRORS as error:
        log.warning("healthcheck_failed", extra={"fields": {"error_type": type(error).__name__}})
        return jsonify(status="degraded", instance=INSTANCE_ID), 503
    return jsonify(status="ok", instance=INSTANCE_ID)


@app.get("/<any(entries,films,routes):collection>")
def list_entries(collection):
    try:
        with db() as cursor:
            cursor.execute(
                """
                SELECT id, title, poster_key, size_bytes, processed_at IS NOT NULL AS processed
                FROM entries WHERE kind = %s ORDER BY id DESC
                """,
                (collection,),
            )
            rows = cursor.fetchall()
    except DEPENDENCY_ERRORS as error:
        log.error("list_failed", extra={"fields": {"error_type": type(error).__name__}})
        return jsonify(error="Хранилище записей недоступно"), 503
    return jsonify({collection: rows, "handled_by": INSTANCE_ID})


@app.post("/<any(entries,films,routes):collection>")
def create_entry(collection):
    title = request.form.get("title", "Без названия").strip()
    field = "attachment" if collection == "routes" else "poster"
    upload = request.files.get(field)
    if not upload or not upload.filename:
        return jsonify(error=f"Передайте файл в поле {field}"), 400
    if not title or len(title) > 200 or "\x00" in title:
        return jsonify(error="Длина названия должна быть от 1 до 200 символов"), 400

    filename = (secure_filename(upload.filename) or "file")[-160:]
    object_key = f"{collection}/{uuid4().hex}/{filename}"

    try:
        with db() as cursor:
            cursor.execute(
                "INSERT INTO entries (kind, title, poster_key) VALUES (%s, %s, %s) RETURNING id",
                (collection, title, object_key),
            )
            entry_id = cursor.fetchone()["id"]
            s3.put_object(
                Bucket=BUCKET,
                Key=object_key,
                Body=upload.stream,
                ContentType="application/octet-stream",
            )
    except DEPENDENCY_ERRORS as error:
        log.error("upload_failed", extra={"fields": {"error_type": type(error).__name__}})
        return jsonify(error="Не удалось сохранить запись и файл"), 503

    try:
        queue.lpush(QUEUE, entry_id)
    except RedisError:
        log.warning("queue_unavailable", extra={"fields": {"entry_id": entry_id}})

    log.info("entry_created", extra={"fields": {"entry_id": entry_id, "collection": collection}})
    payload = {"id": entry_id, "title": title, "poster_key": object_key, "handled_by": INSTANCE_ID}
    if collection == "films":
        payload["film_id"] = entry_id
    return jsonify(payload), 201
