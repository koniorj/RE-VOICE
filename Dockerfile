# syntax=docker/dockerfile:1
FROM python:3.11-slim AS app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src

# ffmpeg: konwersja nagrań (np. webm z przeglądarki) do WAV
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Zależności osobno, żeby cache warstw działał przy zmianach w kodzie
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY src ./src
COPY web ./web

# Konfiguracja (.env) NIE jest kopiowana do obrazu, trafia przez env_file / -e
RUN useradd --create-home --uid 1000 app && chown -R app:app /app
USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/', timeout=4).status == 200 else 1)"

CMD ["uvicorn", "revoice.server:app", "--host", "0.0.0.0", "--port", "8000"]

# Oddzielny obraz narzędziowy; zależności testowe nie trafiają do obrazu aplikacji.
FROM app AS test
HEALTHCHECK NONE
USER root
COPY requirements-dev.txt ./requirements-dev.txt
RUN pip install -r requirements-dev.txt
COPY --chown=app:app tests ./tests
USER app
CMD ["python", "-m", "pytest", "-q"]
