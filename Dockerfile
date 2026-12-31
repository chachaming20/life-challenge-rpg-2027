# 2027년 인생 챌린지 RPG — 독립 웹앱(PWA) 컨테이너
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    DATA_DIR=/data

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py index.html sw.js ./
COPY static ./static

# SQLite DB(challenge.db)와 .secret_key가 여기에 저장됩니다.
# 영구 볼륨을 붙이지 않으면 컨테이너 재생성 시 데이터가 사라질 수 있습니다.
RUN mkdir -p /data
VOLUME ["/data"]

EXPOSE 8000

# SQLite 파일 DB라서 worker는 1개 + 스레드로 처리합니다.
CMD ["sh", "-c", "gunicorn --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 8 --timeout 60 app:app"]
