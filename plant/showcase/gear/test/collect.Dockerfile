# 로컬 확인용 수집기: 앱 이미지에 psql 만 더한다(시연 서버의 앱 이미지에는 이미 있다)
FROM plant-showcase-app:dev
USER 0
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client && rm -rf /var/lib/apt/lists/*
USER 10500
