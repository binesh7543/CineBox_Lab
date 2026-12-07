# ------------------------------------------------------------------
# Dockerfile — Python + Cairo + FFmpeg runtime for the render pipeline
# ------------------------------------------------------------------
FROM python:3.11-slim-bookworm

# ---- Runtime hygiene ------------------------------------------------
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# ---- System deps ----------------------------------------------------
#  libcairo2       : runtime library for pycairo
#  libcairo2-dev   : headers (only needed if wheel not found)
#  pkg-config      : pycairo build helper
#  build-essential : gcc for any extension that has no wheel
#  ffmpeg          : H.264 encoder
#  fonts-dejavu-core : DejaVu Sans font used by text.py
RUN apt-get update && apt-get install -y --no-install-recommends \
        libcairo2 \
        libcairo2-dev \
        pkg-config \
        build-essential \
        ffmpeg \
        fonts-dejavu-core \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# ---- Python deps ----------------------------------------------------
WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip \
 && pip install -r /app/requirements.txt

# ---- Application ----------------------------------------------------
COPY . /app

# ---- Runtime contract ----------------------------------------------
# Required ENV (injected at `docker run`):
#   TELEGRAM_BOT_TOKEN
#   TELEGRAM_CHAT_ID
# plan.json is baked in from the build context but may be overridden
#   -v ./my-plan.json:/app/plan.json
# ENTRYPOINT runs the pipeline; CMD supplies default args.

ENTRYPOINT ["python", "pipeline.py"]
CMD ["--json", "plan.json"]
