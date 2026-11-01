FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py app_cam.py camera_client.py sensor.py ./
COPY templates ./templates
COPY static ./static

EXPOSE 8000

CMD ["python", "app.py"]
