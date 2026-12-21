import json
import logging
import os
import socket
import sys
from contextlib import closing, contextmanager
from datetime import datetime, timezone

import boto3
import psycopg2
import redis
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from psycopg2.extras import RealDictCursor
from redis.exceptions import RedisError

INSTANCE_ID = os.getenv("INSTANCE_ID", socket.gethostname())
BUCKET = os.getenv("MINIO_BUCKET", "posters")
QUEUE = os.getenv("REDIS_QUEUE", "poster_jobs")
DEPENDENCY_ERRORS = (psycopg2.Error, RedisError, ClientError, BotoCoreError)

s3 = boto3.client(
    "s3",
    endpoint_url=os.getenv("MINIO_ENDPOINT", "http://minio:9000"),
    aws_access_key_id=os.environ["MINIO_ROOT_USER"],
    aws_secret_access_key=os.environ["MINIO_ROOT_PASSWORD"],
    region_name="us-east-1",
    config=Config(
        connect_timeout=2,
        read_timeout=3,
        retries={"total_max_attempts": 1},
        s3={"addressing_style": "path"},
    ),
)
queue = redis.Redis(
    host=os.getenv("REDIS_HOST", "redis"),
    port=int(os.getenv("REDIS_PORT", "6379")),
    socket_connect_timeout=2,
    socket_timeout=5,
    decode_responses=True,
)


class JsonFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps(
            {
                "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                "level": record.levelname,
                "instance": INSTANCE_ID,
                "msg": record.getMessage(),
                **getattr(record, "fields", {}),
            },
            ensure_ascii=False,
        )


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
log = logging.getLogger("festival")
log.setLevel(logging.INFO)
log.addHandler(handler)
log.propagate = False


@contextmanager
def db():
    with closing(
        psycopg2.connect(
            dbname=os.environ["POSTGRES_DB"],
            user=os.environ["POSTGRES_USER"],
            password=os.environ["POSTGRES_PASSWORD"],
            host=os.getenv("POSTGRES_HOST", "db"),
            port=os.getenv("POSTGRES_PORT", "5432"),
            connect_timeout=2,
            options="-c statement_timeout=3000",
        )
    ) as connection:
        with connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
            yield cursor
