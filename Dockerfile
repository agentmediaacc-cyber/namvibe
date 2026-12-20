FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    SESSION_COOKIE_SECURE=1 DB_POOL_MIN=1 DB_POOL_MAX=3 \
    MALLOC_ARENA_MAX=2
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /usr/bin/ffmpeg /usr/local/bin/ffmpeg \
    && ln -s /usr/bin/ffprobe /usr/local/bin/ffprobe \
    && useradd --uid 10001 --create-home namvibe \
    && install -d -m 0700 -o namvibe -g namvibe /app/instance /app/instance/private
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && pip check
COPY app.py extensions.py ./
COPY api_routes/ api_routes/
COPY services/ services/
COPY scripts/ scripts/
COPY sql/ sql/
COPY downloads/android/ downloads/android/
COPY static/ static/
COPY templates/ templates/
USER namvibe
RUN test -s downloads/android/NamVibe-1.0.3.apk && ffmpeg -version >/dev/null && ffprobe -version >/dev/null \
    && python -c "import bcrypt, certifi, simple_websocket, supabase, livekit.api, psycopg, flask_socketio" \
    && test -w /app/instance/private && test -f scripts/gunicorn_config.py
EXPOSE 8080
CMD ["gunicorn", "-c", "scripts/gunicorn_config.py", "--bind", "0.0.0.0:8080", "--worker-class", "gthread", "--workers", "1", "--threads", "8", "--timeout", "120", "app:app"]
