import os
from datetime import timedelta
from dotenv import load_dotenv

load_dotenv()

CAPCHA_APIKEY = os.getenv("CAPCHA_APIKEY", "205c7f4109b13564eebc33ec6f609daa")
SOLVECAPTCHA_API_KEY = os.getenv("SOLVECAPTCHA_API_KEY")
BASE_URL = os.getenv("BASE_URL", "https://mb.vin/")
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
REQUEST_TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "30"))
try:
    RECAPTCHA_MIN_SCORE = float(os.getenv("RECAPTCHA_MIN_SCORE", "0.3"))
except (TypeError, ValueError):
    RECAPTCHA_MIN_SCORE = 0.3

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379")

MAX_WORKERS = int(os.getenv("MAX_WORKERS", "1"))

DB_URL = os.getenv("DB_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/mbdecoder")
DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", 20))
DB_POOL_TIMEOUT = int(os.getenv("DB_POOL_TIMEOUT", 60))
DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", 5))

PROXY_URL = os.getenv("PROXY_URL")
PROXY_LOGIN = os.getenv("PROXY_LOGIN")
PROXY_PASSWORD = os.getenv("PROXY_PASSWORD")

MEDIA_DIR = os.getenv("MEDIA_DIR", "static/")

# Task lifecycle controls (prevent stuck "processing" forever).
# - TASK_TIMEOUT_SECONDS: hard timeout for a single VIN decode attempt.
# - TASK_TTL_SECONDS: Redis TTL for non-final task records (pending/queued/processing).
# - TASK_DONE_TTL_SECONDS: Redis TTL for final task records (completed/failed).
TASK_TIMEOUT_SECONDS = int(os.getenv("TASK_TIMEOUT_SECONDS", "600"))
TASK_TTL_SECONDS = int(os.getenv("TASK_TTL_SECONDS", str(60 * 30)))  # 30 minutes
TASK_DONE_TTL_SECONDS = int(os.getenv("TASK_DONE_TTL_SECONDS", str(60 * 60)))  # 1 hour

# When we observe /429/ blocks, apply a shared cooldown (stored in Redis) to
# reduce request frequency and avoid burning solver/browser attempts.
COOLDOWN_SECONDS_ON_429 = int(os.getenv("COOLDOWN_SECONDS_ON_429", "120"))

# Experimental: use a real browser (Playwright) to generate the Enterprise v3
# token and submit the form. This can help when solver-issued tokens are
# accepted but still lead to /429/ due to low score / anti-bot signals.
MBVIN_USE_PLAYWRIGHT = os.getenv("MBVIN_USE_PLAYWRIGHT", "0").lower() in {
    "1",
    "true",
    "yes",
}

# If enabled, run Playwright in headful mode (requires an X server, e.g. Xvfb).
# Headful sessions tend to produce a higher reCAPTCHA v3 score than headless.
MBVIN_PLAYWRIGHT_HEADFUL = os.getenv("MBVIN_PLAYWRIGHT_HEADFUL", "0").lower() in {
    "1",
    "true",
    "yes",
}
