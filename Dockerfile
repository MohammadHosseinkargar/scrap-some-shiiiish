# Chromium and every system library it needs come from Playwright's own image,
# pinned to the same version as requirements.txt (playwright==1.56.0).
FROM mcr.microsoft.com/playwright/python:v1.56.0-jammy

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # A container has no display, so the browser always runs headless.
    HEADLESS=true

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY docker/entrypoint.sh /usr/local/bin/dubicars-entrypoint
RUN chmod +x /usr/local/bin/dubicars-entrypoint \
    && mkdir -p /app/logs /app/blocked_pages

# entrypoint: wait for PostgreSQL -> migrate the schema -> run the command.
ENTRYPOINT ["dubicars-entrypoint"]
CMD ["python", "-m", "app.scraper"]
