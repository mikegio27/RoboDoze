# Stage 1: build Python deps (needs gcc for PyNaCl C extension)
FROM python:3.12.16-slim-trixie AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc python3-dev libffi-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt


# Stage 2: lean runtime image
FROM python:3.12.16-slim-trixie

# CI passes the build date: the build cache would otherwise keep serving an old
# apt layer (and its ffmpeg CVEs) until the base image digest moves.
ARG APT_REFRESH
RUN echo "apt refresh: ${APT_REFRESH:-none}" \
    && apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local

RUN groupadd -r botuser && useradd -r -g botuser botuser

WORKDIR /app
COPY bot/ /app/bot/

RUN chown -R botuser:botuser /app

# deno (from requirements.txt, lands in /usr/local/bin) is the JS runtime yt-dlp
# uses to solve YouTube's player challenges; without it YouTube extraction falls
# back to a deprecated, format-limited path. botuser has no home directory, so
# point deno's and yt-dlp's caches somewhere writable.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/bot \
    XDG_CACHE_HOME=/tmp/.cache \
    DENO_DIR=/tmp/.cache/deno

EXPOSE 8080

USER botuser

CMD ["python3", "bot/main.py"]
