FROM python:3.11-slim-bookworm AS app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py app_cam.py camera_client.py camera_yolo.py client_discovery.py \
     device_client.py sensor.py ./
COPY templates ./templates
COPY static ./static

EXPOSE 8000

CMD ["python", "app.py"]

FROM app AS yolo

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements-yolo.txt .
RUN pip install --no-cache-dir -r requirements-yolo.txt
