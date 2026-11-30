# 履约罗盘 · 生产镜像
FROM python:3.11-slim

WORKDIR /app

# 系统依赖: pdfplumber 需要, Pillow 通常需要 libjpeg
RUN apt-get update && apt-get install -y --no-install-recommends \
    libjpeg62-turbo zlib1g \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY web/ ./web/
COPY data/ ./data/

ENV PYTHONUNBUFFERED=1 \
    DECISIONS_DB=/app/data/decisions.db

EXPOSE 8000

CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
