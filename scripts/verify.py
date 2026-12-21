import json
import subprocess
import time
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4


def compose(*args):
    return subprocess.check_output(
        ["docker", "compose", *args], encoding="utf-8"
    ).strip()


def wait_for(probe, description, timeout=45):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = probe()
        except (URLError, TimeoutError):
            pass
        else:
            if result:
                return result
        time.sleep(1)
    raise RuntimeError(f"Проверка не прошла — {description}")


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def multipart(field, title, sample):
    boundary = uuid4().hex
    data = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="title"\r\n\r\n'
        f'{title}\r\n--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
        f'filename="sample-poster.txt"\r\nContent-Type: text/plain\r\n\r\n'
    ).encode() + sample + f"\r\n--{boundary}--\r\n".encode()
    return data, f"multipart/form-data; boundary={boundary}"


def verify_home(base):
    headers = {"Accept": "text/html"}

    def page(path):
        with urlopen(Request(base + path, headers=headers), timeout=8) as response:
            check(response.headers.get_content_type() == "text/html", f"{path} должен возвращать HTML")
            return response.read().decode()

    home = page("/")
    paths = (
        "/entries", "/films", "/routes", "/health",
        "/smart-home/sensors", "/smart-home/energy", "/smart-home/health",
    )
    for path in paths:
        check(f'href="{path}"' in home, f"На главной нет ссылки на {path}")
        page(path)
    energy = page("/smart-home/energy?power_w=1500&hours=3")
    check('action="/smart-home/energy"' in energy and "4,5" in energy,
          "Форма энергии должна работать через общий адрес")
    print("Главная страница — все локальные разделы открываются с одного адреса", flush=True)


def main():
    base = "http://" + compose("port", "nginx", "80")
    sample = b"cloud lab sample file\n"

    def get(path):
        with urlopen(base + path, timeout=8) as response:
            return json.load(response)

    wait_for(lambda: get("/health"), "готовность API")
    verify_home(base)

    def both_replicas():
        instances = [get("/health")["instance"] for _ in range(6)]
        return instances if set(instances) == {"api-1", "api-2"} else None

    replicas = wait_for(both_replicas, "доступность обеих реплик через Nginx")
    check(all(a != b for a, b in zip(replicas, replicas[1:])), f"Нет чередования: {replicas}")
    print("Ответы через Nginx — " + ", ".join(replicas), flush=True)

    records = {}
    for collection, field, title in (
        ("films", "poster", "Ночной трамвай"),
        ("routes", "attachment", "Прогулка по набережной"),
        ("entries", "poster", "Фестиваль на площади"),
    ):
        data, content_type = multipart(field, title, sample)
        request = Request(
            base + "/" + collection,
            data=data,
            headers={"Content-Type": content_type},
        )
        with urlopen(request, timeout=10) as response:
            check(response.status == 201, f"POST /{collection} должен вернуть 201")
            records[collection] = json.load(response)

    form_title = "Заявка через форму"
    data, content_type = multipart("poster", form_title, sample)
    form = Request(base + "/entries", data=data, headers={"Content-Type": content_type, "Accept": "text/html"})
    with urlopen(form, timeout=10) as response:
        page = response.read().decode()
        check(response.headers.get_content_type() == "text/html", "Форма должна открывать список заявок")
        query = parse_qs(urlsplit(response.geturl()).query)
        check("created" in query and form_title in page, "Новая заявка отсутствует в HTML-списке")
    form_id = int(query["created"][0])
    with urlopen(f"{base}/entries/{form_id}/file", timeout=10) as response:
        check(response.read() == sample, "Загруженное через форму вложение отличается")
        check(response.headers["Content-Disposition"].startswith("attachment;"), "Файл должен скачиваться")
    print("HTML-форма — заявка создана, вложение скачивается", flush=True)

    def processed(collection, entry_id):
        rows = get("/" + collection)[collection]
        return next((row for row in rows if row["id"] == entry_id and row["processed"]), None)

    storage_check = (
        "import sys; from services import BUCKET, s3; "
        "print(s3.get_object(Bucket=BUCKET, Key=sys.argv[1])['Body'].read().hex())"
    )
    for collection, entry in records.items():
        row = wait_for(lambda: processed(collection, entry["id"]), f"обработка /{collection}")
        check(row["size_bytes"] == len(sample), f"Неверный размер файла для /{collection}")
        content = compose("exec", "-T", "api-1", "python", "-c", storage_check, entry["poster_key"])
        check(bytes.fromhex(content) == sample, f"Содержимое MinIO для /{collection} отличается")
        print(f"/{collection} — запись {entry['id']}, файл в MinIO, обработка завершена", flush=True)

    db_before = compose("ps", "-q", "db")
    compose("up", "-d", "--force-recreate", "--wait", "db")
    check(compose("ps", "-q", "db") != db_before, "Контейнер PostgreSQL должен смениться")
    wait_for(lambda: get("/health"), "восстановление соединения с PostgreSQL")
    for collection, entry in records.items():
        row = processed(collection, entry["id"])
        check(row and row["title"] == entry["title"], f"Запись /{collection} потеряна")
    print("PostgreSQL — контейнер пересоздан, все три записи сохранились", flush=True)

    for replica in ("api-1", "api-2", "poster-worker"):
        uid = compose("exec", "-T", replica, "id", "-u")
        check(uid == "10001", f"{replica} работает с UID {uid}")
    logs = compose("logs", "--no-log-prefix", "api-1", "api-2", "poster-worker", "minio-init")
    environment = json.loads(compose("config", "--format", "json"))["services"]["api-1"]["environment"]
    for name in ("POSTGRES_PASSWORD", "MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD"):
        check(environment[name] not in logs, f"В журнале присутствует значение {name}")
    events = [json.loads(line) for line in logs.splitlines() if line.strip()]
    for event in events:
        check({"ts", "level", "instance", "msg"} <= event.keys(), "Неполная строка JSON-журнала")
    completed = {event["entry_id"] for event in events if event["msg"] == "file_processed"}
    check(all(entry["id"] in completed for entry in records.values()), "Нет событий воркера")
    print("Контейнеры приложения — UID 10001, JSON-журналы без учётных данных", flush=True)


if __name__ == "__main__":
    main()
