FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install curl & unzip for Xray-core download
RUN apt-get update && apt-get install -y --no-install-recommends curl unzip ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Download latest Xray-core Linux binary for Happ VPN tunnels
RUN mkdir -p /app/bin \
    && ARCH=$(uname -m) \
    && if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "arm64" ]; then ASSET="Xray-linux-arm64-v8a.zip"; else ASSET="Xray-linux-64.zip"; fi \
    && curl -fsSL "https://github.com/XTLS/Xray-core/releases/latest/download/${ASSET}" -o /tmp/xray.zip \
    && unzip -o /tmp/xray.zip xray -d /app/bin \
    && chmod +x /app/bin/xray \
    && rm -f /tmp/xray.zip

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8080

CMD ["python", "main.py"]
