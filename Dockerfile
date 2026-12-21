FROM python:3.12-slim

WORKDIR /app

# Install dependencies first for better layer caching.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code.
COPY app/ ./app/

# SoCo uses UDP broadcast for speaker discovery, so the container should run
# with host networking (see docker-compose.yml). SONOS_IP can be used as a
# fallback if discovery fails.
ARG GIT_SHA=dev
ENV PYTHONUNBUFFERED=1 \
    PORT=3366 \
    GIT_SHA=${GIT_SHA}

EXPOSE 3366

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-3366}"]
