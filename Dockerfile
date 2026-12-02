# Imagen de producción de la API de Tickets.
# Misma versión de Python que .python-version y render.yaml.
FROM python:3.13.5-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

WORKDIR /app

# Las dependencias se instalan primero para aprovechar la caché de capas.
COPY requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir -r requirements.txt

# Código de la aplicación, migraciones y script de arranque.
COPY alembic.ini ./
COPY app ./app
COPY migrations ./migrations
COPY scripts ./scripts

# La configuración se entrega por variables de entorno (DATABASE_URL, SECRET_KEY, ...);
# el .env local se excluye con .dockerignore.
RUN useradd --create-home --uid 10001 appuser \
 && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.getenv('PORT', '8000') + '/health', timeout=3)"

# scripts/start.sh aplica `alembic upgrade head` y luego lanza Uvicorn.
ENTRYPOINT ["bash", "scripts/start.sh"]
