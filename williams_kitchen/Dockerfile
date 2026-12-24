FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/*
WORKDIR /srv/kitchen
COPY src ./src
COPY book.py build.py server.py hq.py overlay.py book.json plan.json routes.json recipes_v2.json recipe_details.json ./
EXPOSE 8099
CMD ["python", "server.py"]
