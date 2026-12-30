import os

from dotenv import load_dotenv

load_dotenv()


def read_bool(value: str) -> bool:
    return value.lower() in ("1", "true")


APP_ENV = os.environ["APP_ENV"]
APP_HOST = os.environ["APP_HOST"]
APP_PORT = int(os.environ["APP_PORT"])
APP_API_KEY = os.environ["APP_API_KEY"]

CODE_HOTRELOAD = read_bool(os.environ["CODE_HOTRELOAD"])

AWS_S3_REGION = os.environ["AWS_S3_REGION"]
AWS_S3_ACCESS_KEY_ID = os.environ["AWS_S3_ACCESS_KEY_ID"]
AWS_S3_SECRET_ACCESS_KEY = os.environ["AWS_S3_SECRET_ACCESS_KEY"]
AWS_S3_ENDPOINT_URL = os.environ["AWS_S3_ENDPOINT_URL"]
AWS_S3_BUCKET_NAME = os.environ["AWS_S3_BUCKET_NAME"]

# Has the pictures of the uploads table
R2_ACCESS_KEY_ID = os.environ["R2_ACCESS_KEY_ID"]
R2_SECRET_ACCESS_KEY = os.environ["R2_SECRET_ACCESS_KEY"]
R2_ENDPOINT_URL = os.environ["R2_ENDPOINT_URL"]
# Cloudflare serves these to players.
R2_BUCKET_NAME = os.environ["R2_BUCKET_NAME"]
# The files as players sent them, only for reports of abuse. They can tell where somebody lives, so this bucket must never
# be public.
R2_ORIGINALS_BUCKET_NAME = os.environ["R2_ORIGINALS_BUCKET_NAME"]

# For clearing the cache when a player's picture changes. The token can't do anything else.
CLOUDFLARE_ZONE_ID = os.environ["CLOUDFLARE_ZONE_ID"]
CLOUDFLARE_CACHE_TOKEN = os.environ["CLOUDFLARE_CACHE_TOKEN"]

DB_USER = os.environ["DB_USER"]
DB_PASS = os.environ["DB_PASS"]
DB_HOST = os.environ["DB_HOST"]
DB_PORT = int(os.environ["DB_PORT"])
DB_NAME = os.environ["DB_NAME"]

DEFAULT_AVATAR_FILENAME = os.environ["DEFAULT_AVATAR_FILENAME"]
