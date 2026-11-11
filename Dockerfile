FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/data

WORKDIR /app

# 비root 사용자 + 데이터 디렉터리 (SQLite DB, 아티팩트 저장소)
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data && chown app:app /data

COPY --chown=app:app . /app

USER app
VOLUME ["/data"]
EXPOSE 8000

CMD ["python", "main.py"]