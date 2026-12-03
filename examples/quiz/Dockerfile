# Sample image of the quiz activity service.
# Build: docker build -t quiz-activity .
# Run:   docker run --env-file .env -p 8000:8000 quiz-activity
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
# Readable by the service user whatever the umask the files were written with; owned by root,
# so the service cannot change its own code.
RUN chmod -R a+rX /app && useradd --create-home --uid 10001 activity
USER activity

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]

# serve checks manifest.json first and stops with the broken rules listed when it is wrong.
CMD ["evo-activity", "serve", "--host", "0.0.0.0", "--port", "8000"]
