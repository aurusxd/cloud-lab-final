FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore -r requirements.txt
COPY app.py .
COPY templates/ ./templates/
COPY static/ ./static/

EXPOSE 8000
CMD ["python", "app.py"]
