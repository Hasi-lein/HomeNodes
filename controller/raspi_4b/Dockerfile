FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py client_discovery.py credential_store.py device_client.py \
     status_service.py ./
COPY templates ./templates
COPY static ./static

EXPOSE 8000

CMD ["python", "app.py"]
