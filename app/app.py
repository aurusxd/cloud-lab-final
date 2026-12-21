from contextlib import closing
from io import BytesIO
from mimetypes import add_type
from pathlib import PurePosixPath
from uuid import uuid4

from botocore.exceptions import ClientError
from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, url_for
from redis.exceptions import RedisError
from werkzeug.utils import secure_filename

from services import BUCKET, DEPENDENCY_ERRORS, INSTANCE_ID, QUEUE, db, log, queue, s3

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
app.config["SMART_HOME_PREFIX"] = "/smart-home"
add_type("image/webp", ".webp")
COLLECTIONS = {
    "entries": {
        "name": "Заявки", "heading": "Заявки фестиваля", "form_heading": "Новая заявка",
        "description": "Собирайте заявки участников и афиши событий в одном месте.",
        "title_label": "Название события", "placeholder": "Например, Музыка в парке",
        "file_label": "Афиша", "field": "poster", "submit": "Отправить заявку",
    },
    "films": {
        "name": "Фильмы", "heading": "Программа показов", "form_heading": "Новый фильм",
        "description": "Добавляйте фильмы в программу и храните афиши показов.",
        "title_label": "Название фильма", "placeholder": "Например, Ночной трамвай",
        "file_label": "Афиша", "field": "poster", "submit": "Добавить фильм",
    },
    "routes": {
        "name": "Маршруты", "heading": "Городские маршруты", "form_heading": "Новый маршрут",
        "description": "Ведите каталог прогулок и прикладывайте схемы или описания.",
        "title_label": "Название маршрута", "placeholder": "Например, Прогулка по набережной",
        "file_label": "Вложение", "field": "attachment", "submit": "Добавить маршрут",
    },
}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".webp": "image/webp", ".gif": "image/gif"}


def wants_html():
    return request.accept_mimetypes.best_match(["application/json", "text/html"]) == "text/html"


def collection_page(collection, *, error=None, title="", status=200):
    rows = []
    available = True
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
    except DEPENDENCY_ERRORS as exc:
        log.error("list_failed", extra={"fields": {"error_type": type(exc).__name__}})
        status = 503
        error = "Хранилище записей недоступно"
        available = False

    if not wants_html():
        if error:
            return jsonify(error=error), status
        return jsonify({collection: rows, "handled_by": INSTANCE_ID})

    for row in rows:
        path = PurePosixPath(row["poster_key"])
        row["filename"] = path.name
        row["preview"] = path.suffix.lower() in IMAGE_TYPES

    return render_template(
        "collection.html", collections=COLLECTIONS, collection=collection,
        page=COLLECTIONS[collection], rows=rows, error=error, title=title,
        created=request.args.get("created", type=int), instance=INSTANCE_ID,
        available=available,
    ), status


@app.get("/")
def home():
    return render_template("home.html", collections=COLLECTIONS, instance=INSTANCE_ID)


@app.after_request
def log_response(response):
    if request.endpoint in {"list_entries", "create_entry", "health"}:
        response.vary.add("Accept")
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
    collection = (request.view_args or {}).get("collection")
    message = "Размер запроса превышает 10 МиБ"
    if collection in COLLECTIONS and wants_html():
        return collection_page(collection, error=message, status=413)
    return jsonify(error=message), 413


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
        if not wants_html():
            return jsonify(status="degraded", instance=INSTANCE_ID), 503
        return render_template(
            "health.html", collections=COLLECTIONS, instance=INSTANCE_ID, ready=False
        ), 503
    if wants_html():
        return render_template("health.html", collections=COLLECTIONS, instance=INSTANCE_ID, ready=True)
    return jsonify(status="ok", instance=INSTANCE_ID)


@app.get("/<any(entries,films,routes):collection>")
def list_entries(collection):
    return collection_page(collection)


@app.post("/<any(entries,films,routes):collection>")
def create_entry(collection):
    browser = wants_html()
    title = request.form.get("title", "" if browser else "Без названия").strip()
    field = COLLECTIONS[collection]["field"]
    upload = request.files.get(field)
    if not upload or not upload.filename:
        if not browser:
            return jsonify(error=f"Передайте файл в поле {field}"), 400
        return collection_page(collection, error="Выберите файл для загрузки.", title=title, status=400)
    if not title or len(title) > 200 or "\x00" in title:
        message = "Длина названия должна быть от 1 до 200 символов"
        if browser:
            return collection_page(collection, error=message, title=title, status=400)
        return jsonify(error=message), 400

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
        if browser:
            return collection_page(collection, error="Не удалось сохранить запись и файл.", title=title, status=503)
        return jsonify(error="Не удалось сохранить запись и файл"), 503

    try:
        queue.lpush(QUEUE, entry_id)
    except RedisError:
        log.warning("queue_unavailable", extra={"fields": {"entry_id": entry_id}})

    log.info("entry_created", extra={"fields": {"entry_id": entry_id, "collection": collection}})
    if browser:
        return redirect(url_for("list_entries", collection=collection, created=entry_id), code=303)
    payload = {"id": entry_id, "title": title, "poster_key": object_key, "handled_by": INSTANCE_ID}
    if collection == "films":
        payload["film_id"] = entry_id
    return jsonify(payload), 201


@app.get("/<any(entries,films,routes):collection>/<int:entry_id>/file")
def entry_file(collection, entry_id):
    try:
        with db() as cursor:
            cursor.execute(
                "SELECT poster_key FROM entries WHERE kind = %s AND id = %s", (collection, entry_id)
            )
            row = cursor.fetchone()
        if row is None:
            abort(404)
        key = row["poster_key"]
        path = PurePosixPath(key)
        image_type = IMAGE_TYPES.get(path.suffix.lower())
        preview = request.args.get("preview") == "1"
        if preview and not image_type:
            abort(404)
        with closing(s3.get_object(Bucket=BUCKET, Key=key)["Body"]) as body:
            data = BytesIO(body.read())
    except DEPENDENCY_ERRORS as error:
        if isinstance(error, ClientError) and error.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            abort(404)
        log.warning("file_unavailable", extra={"fields": {"entry_id": entry_id}})
        abort(503)
    response = send_file(
        data, mimetype=image_type if preview else "application/octet-stream",
        as_attachment=not preview, download_name=path.name if preview else secure_filename(path.name) or "file",
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
