FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

# libatomic1 is required by the Playwright node driver, it is missing on slim images
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Chromium is only used by the local Turnstile solver. If it cannot be installed
# the bot still runs fine (external solver fallback), so never fail the build here.
RUN playwright install --with-deps chromium \
    || echo "WARN: chromium install skipped, local solver disabled"

COPY . .

RUN mkdir -p /app/data

EXPOSE 8080

CMD ["python", "main.py"]
