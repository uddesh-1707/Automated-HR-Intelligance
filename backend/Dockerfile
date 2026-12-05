# FastAPI backend. Python 3.12+ is required (the code uses 3.12 f-string syntax).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY scripts ./scripts

# Private files (resumes, employee documents) live on a volume, never in the image.
RUN useradd --create-home --uid 10001 hrms \
    && mkdir -p /data/private_uploads /data/private_documents \
    && chown -R hrms:hrms /data
USER hrms

ENV RESUME_STORAGE_DIR=/data/private_uploads \
    DOCUMENT_STORAGE_DIR=/data/private_documents

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

# One worker: the background jobs and live notifications run inside the process.
# To scale out, run more containers; jobs are claimed in MongoDB, so only one container runs each job.
# Port 8000 is only reachable from the nginx container (compose does not publish it), which is why forwarded
# headers are trusted from any peer. Never publish it directly. WebSocket messages are tiny: cap their size.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--ws-max-size", "16384"]
