# ------------------------------------------------------------------
# Dockerfile — HTTP server (Flask + gunicorn) around render pipeline
# Pango/PangoCairo added for Hindi/Odia text shaping (text.py)
# ------------------------------------------------------------------
FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8080

# Build deps (cairo, pango, gobject-introspection) are needed to build
# pycairo + PyGObject from pip. Runtime libs (libpangocairo, gir1.2-pango)
# stay in the image. Fonts: Noto core covers Devanagari + Odia (Oriya).
RUN apt-get update && apt-get install -y --no-install-recommends \
        libcairo2 \
        libcairo2-dev \
        libpango1.0-dev \
        libpangocairo-1.0-0 \
        gir1.2-pango-1.0 \
        libgirepository1.0-dev \
        libffi-dev \
        pkg-config \
        build-essential \
        ffmpeg \
        fontconfig \
        fonts-dejavu-core \
        fonts-noto-core \
    && fc-cache -f \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip \
 && pip install -r /app/requirements.txt

COPY . /app

EXPOSE 8080

# gunicorn: 1 worker (in-memory render lock), 4 threads so /health
# responds while a render is running, 300s timeout for slow uploads.
CMD ["sh", "-c", "exec gunicorn -b 0.0.0.0:${PORT:-8080} -w 1 --threads 4 -t 300 app:app"]
