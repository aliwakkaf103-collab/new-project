FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY bots bots
ENV PYTHONUNBUFFERED=1
CMD ["sh", "-c", "uvicorn --factory app.main:get_app --host 0.0.0.0 --port ${PORT:-8000}"]
