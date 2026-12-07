FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /srv
COPY requirements.txt .
RUN uv pip install --system --no-cache -r requirements.txt
COPY app app
COPY bots bots
ENV PYTHONUNBUFFERED=1
CMD ["sh", "-c", "uvicorn --factory app.main:get_app --host 0.0.0.0 --port ${PORT:-8000}"]
