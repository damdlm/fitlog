# Serviço de imagens do FitLog (Chromium headless). Ver render_service/README.md.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

# Fontes usadas pela arte: Inter (texto) e DejaVu Sans Mono (tema Tech)
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-inter fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

COPY app.py .

CMD ["python", "app.py"]
