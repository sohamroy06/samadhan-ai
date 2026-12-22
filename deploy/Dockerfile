# Build from the project root:  docker build -f deploy/Dockerfile -t samadhan-service .
FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin tesseract-ocr-pan \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY data ./data
RUN useradd -m svc && mkdir -p /var/lib/samadhan && chown -R svc /srv /var/lib/samadhan
USER svc
# the model folder is mounted, never baked into the image
ENV SAMADHAN_MODEL_DIR=/models/status_onnx SAMADHAN_DB_PATH=/var/lib/samadhan/samadhan.sqlite3 SAMADHAN_UI=0
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health').status==200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
