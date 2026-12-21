# Облачный практикум

В первой части сервис умного дома отдаёт данные датчиков и рассчитывает энергопотребление. Во второй части фильмы и маршруты хранят метаданные в PostgreSQL, а файлы в MinIO. Третья часть добавляет фестивальные заявки, настройки безопасности, GitHub Actions и запуск в Kubernetes.

Для локального запуска нужны Docker с Compose v2 и Python 3 для сценария проверки. Команды ниже предназначены для PowerShell.

Запустите итоговый стек из корня репозитория и откройте [главную страницу](http://127.0.0.1:8080/). С неё доступны заявки, фильмы, маршруты, датчики, калькулятор энергии и материалы для защиты. В итоговом стеке «Умный дом» доступен по пути `/smart-home/` на том же адресе.

## Часть 1. Телеметрия и энергопотребление

```powershell
cd part-1
Copy-Item .env.example .env
docker build -t telemetry-app:w1 ./app
docker run -d --name telemetry-test -p 127.0.0.1:18000:8000 -e APP_ENV=dev telemetry-app:w1
curl.exe --fail --retry 5 --retry-all-errors http://127.0.0.1:18000/health
curl.exe --fail http://127.0.0.1:18000/sensors
docker rm -f telemetry-test

docker compose up -d --build
docker compose ps -a
docker compose logs sensor-checker
curl.exe --fail http://127.0.0.1:8081/sensors
curl.exe --fail "http://127.0.0.1:8081/energy?power_w=1500&hours=3"
docker compose down
cd ..
```

Запрос к `/energy` рассчитывает кВт·ч по формуле `power_w × hours / 1000`. Для этого примера ответ содержит `energy_kwh: 4.5` и `over_limit: true` при лимите 3 кВт·ч. Лимит, имя сервиса, среда и порты берутся из `.env`. Контейнер `sensor-checker` обращается к `telemetry-api` по внутреннему DNS Compose и выводит оба результата в журнал.

В браузере доступны [показания датчиков](http://127.0.0.1:8081/sensors), [форма расчёта энергии](http://127.0.0.1:8081/energy) и [состояние сервиса](http://127.0.0.1:8081/health).

## Части 2 и 3. Афиша и заявки фестиваля

Выполняйте из корня репозитория. При первом запуске скопируйте шаблон и задайте свои значения `POSTGRES_PASSWORD` и `MINIO_ROOT_PASSWORD` в локальном `.env`.

```powershell
Copy-Item .env.example .env
docker compose up -d --build
docker compose ps -a
curl.exe --fail http://127.0.0.1:8080/health
curl.exe --fail http://127.0.0.1:8080/health
```

| Маршрут | GET | Поля multipart для POST |
| --- | --- | --- |
| `/films` | Фильмы практикума | `title`, `poster` |
| `/routes` | Самостоятельная работа с каталогом городских маршрутов | `title`, `attachment` |
| `/entries` | Заявки фестиваля | `title`, `poster` |

Откройте [заявки фестиваля](http://127.0.0.1:8080/entries), чтобы посмотреть список и загрузить афишу через форму. Фильмы и маршруты открываются из меню. В списках виден статус обработки, а приложенные файлы можно скачать.

Те же маршруты возвращают JSON при запросе из `curl` или с заголовком `Accept: application/json`. Браузерные формы запрашивают HTML, а после успешной отправки переходят обратно к списку.

При POST приложение сохраняет файл в бакет `posters`, записывает его ключ в PostgreSQL и передаёт идентификатор записи в Redis. Воркер проверяет объект, сохраняет размер и переводит запись в состояние `processed: true`. Если доставка через Redis прервалась, воркер найдёт ожидающую запись в PostgreSQL при следующей проверке.

Пример загрузки афиши. Укажите путь к своему файлу или создайте тестовый.

```powershell
$poster = New-TemporaryFile
Set-Content -LiteralPath $poster.FullName -Value 'Festival poster example'
curl.exe --fail -F "title=Фестиваль на площади" -F "poster=@$($poster.FullName);filename=poster.txt" http://127.0.0.1:8080/entries
curl.exe --fail http://127.0.0.1:8080/entries
docker compose logs --tail=10 poster-worker
```

Объект виден в [консоли MinIO](http://127.0.0.1:9001) по ключу `poster_key` из ответа. Для входа используйте `MINIO_ROOT_USER` и `MINIO_ROOT_PASSWORD` из `.env`. MinIO собирается из фиксированного релиза для amd64 или arm64 с проверкой SHA-256. [Бинарный релиз MinIO](https://github.com/minio/minio/releases/tag/RELEASE.2025-09-07T16-13-09Z)

### Сценарий защиты

```powershell
docker compose up -d --build
python scripts/verify.py
```

Сценарий проверяет чередование реплик за Nginx, загрузку файлов во все три раздела и байты объектов в MinIO. Он пересоздаёт контейнер PostgreSQL и повторно читает добавленные записи. В конце проверяет UID 10001, JSON-журналы API и воркера и отсутствие в них учётных данных. Проверочные записи остаются в локальной БД и MinIO.

Nginx принимает запросы на порту 8080. PostgreSQL, Redis и API работают во внутренней сети Compose. API и воркер запускаются от `appuser` с UID 10001, без Linux capabilities и с файловой системой только для чтения. `/live` проверяет процесс, `/health` проверяет PostgreSQL, MinIO и Redis и отвечает 503 при недоступности зависимости.

`docker compose down` останавливает стек с сохранением именованных томов. Проверки Compose, сборка образов и сценарии запуска выполняются в GitHub Actions при push и pull request.

## Часть 3. Локальный Kubernetes

Понадобятся [kind](https://kind.sigs.k8s.io/docs/user/quick-start/) и `kubectl`. Соберите образы и загрузите их в отдельный кластер.

```powershell
docker build --provenance=false -f app/Dockerfile -t festival-api:ci .
docker build --provenance=false -t festival-minio:local ./minio
kind create cluster --name cloud-lab-final
kind load docker-image festival-api:ci festival-minio:local --name cloud-lab-final

kubectl --context kind-cloud-lab-final create namespace festival
kubectl --context kind-cloud-lab-final -n festival create secret generic festival-secret --from-env-file=.env
kubectl --context kind-cloud-lab-final -n festival apply -f k8s/
kubectl --context kind-cloud-lab-final -n festival wait --for=condition=complete job/festival-bootstrap --timeout=180s
kubectl --context kind-cloud-lab-final -n festival rollout status deployment/festival-api
kubectl --context kind-cloud-lab-final -n festival get deployment,pods,svc,pvc
kubectl --context kind-cloud-lab-final -n festival port-forward svc/festival-api-svc 8082:80
```

Во втором терминале проверьте `curl.exe --fail http://127.0.0.1:8082/health` и откройте [главную страницу через Kubernetes](http://127.0.0.1:8082/).

Deployment задаёт две реплики из одного шаблона, восстанавливает удалённые Pod и обновляет их при изменении шаблона. Service `festival-api-svc` даёт единый адрес на порту 80 и направляет трафик только в Pod, прошедшие readiness-проверку. Увеличение `replicas` добавляет Pod без ручного создания сервисов или изменения адреса клиентов. PostgreSQL, MinIO и Redis получают отдельные PVC.
