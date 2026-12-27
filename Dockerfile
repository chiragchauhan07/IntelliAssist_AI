FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_PATH=/models OMP_THREAD_LIMIT=1 OPENBLAS_NUM_THREADS=1
WORKDIR /desk
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-eng libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/retrieval/embedder.py app/retrieval/
RUN python -c "from app.retrieval.embedder import FastEmbedder; FastEmbedder()"
ENV HF_HUB_OFFLINE=1

COPY app/ app/
COPY web/ web/
EXPOSE 10000
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-10000}\""]
