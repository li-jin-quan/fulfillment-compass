# 履约罗盘 · 生产镜像
FROM python:3.11-slim

WORKDIR /app

# 系统依赖: pdfplumber / Pillow 需要 libjpeg; 本地 OCR（opencv）需要 libgl1 / libglib2.0
RUN apt-get update && apt-get install -y --no-install-recommends \
    libjpeg62-turbo zlib1g libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements-ocr.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-ocr.txt

COPY src/ ./src/
COPY web/ ./web/
# 只打包公开数据; 私有知识库（data/private）和运行时数据库通过挂载提供, 不进镜像
COPY data/channels.json data/hs_samples.json data/fx_snapshot.json data/customs_docs.json ./data/
# 示例发票（合成数据）, 页面上可下载试导入
COPY data/test_invoice.* ./data/

ENV PYTHONUNBUFFERED=1 \
    DECISIONS_DB=/app/var/decisions.db \
    SESSIONS_DB=/app/var/sessions.db \
    AUDIT_LOG=/app/var/audit.log \
    INTEL_SNAPSHOT=/app/var/intel_snapshot.json \
    PRIVATE_KB_DIR=/app/private

RUN mkdir -p /app/var /app/private

EXPOSE 8000

CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
