FROM python:3.12-slim-bullseye

WORKDIR /app

VOLUME /app/static

COPY requirements.txt /app/requirements.txt
RUN pip install -r requirements.txt
RUN python -m playwright install --with-deps chromium

COPY . /app
CMD sh -lc ' \
    if [ "${MBVIN_PLAYWRIGHT_HEADFUL:-0}" = "1" ] || [ "${MBVIN_PLAYWRIGHT_HEADFUL:-0}" = "true" ] || [ "${MBVIN_PLAYWRIGHT_HEADFUL:-0}" = "yes" ]; then \
      export DISPLAY="${DISPLAY:-:99}"; \
      Xvfb "$DISPLAY" -screen 0 1365x768x24 -nolisten tcp -ac >/tmp/xvfb.log 2>&1 & \
    fi; \
    exec gunicorn main:app \
      --workers ${MBVIN_GUNICORN_WORKERS:-1} \
      --bind 0.0.0.0:8015 \
      --max-requests 1000 \
      --timeout 30 \
      --graceful-timeout 30 \
      --keep-alive 75 \
      --worker-class uvicorn.workers.UvicornWorker \
  '
