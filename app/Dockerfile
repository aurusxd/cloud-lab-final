FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

RUN groupadd --gid 10001 appuser && useradd --uid 10001 --gid 10001 --no-create-home appuser
COPY app/requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore -r requirements.txt
COPY app/app.py app/bootstrap.py app/services.py app/worker.py app/wsgi.py ./
COPY app/templates/ ./templates/
COPY app/static/ ./static/
COPY part-1/app/app.py ./smart_home/
COPY part-1/app/templates/ ./smart_home/templates/
COPY part-1/app/static/ ./smart_home/static/

USER 10001:10001
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--threads", "4", "--log-level", "error", "wsgi:application"]
