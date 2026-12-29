FROM python:3.14-slim

ARG ARDUINO_CLI_VERSION=1.6.1
# Board toolchains to install. ESP32 is by far the largest (several GB).
ARG ARDUINO_CORES="arduino:avr esp32:esp32 esp8266:esp8266"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ARDUINO_DIRECTORIES_DATA=/opt/arduino/data \
    ARDUINO_DIRECTORIES_DOWNLOADS=/tmp/arduino-downloads \
    ARDUINO_DIRECTORIES_USER=/opt/arduino/user

# arduino-cli, for compiling in the studio.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && case "$(dpkg --print-architecture)" in amd64) arch=64bit ;; arm64) arch=ARM64 ;; *) exit 1 ;; esac \
    && curl -fsSL "https://github.com/arduino/arduino-cli/releases/download/v${ARDUINO_CLI_VERSION}/arduino-cli_${ARDUINO_CLI_VERSION}_Linux_${arch}.tar.gz" \
        | tar -xz -C /usr/local/bin arduino-cli \
    && export ARDUINO_BOARD_MANAGER_ADDITIONAL_URLS="https://espressif.github.io/arduino-esp32/package_esp32_index.json https://arduino.esp8266.com/stable/package_esp8266com_index.json" \
    && arduino-cli core update-index \
    && arduino-cli core install ${ARDUINO_CORES} \
    && case "${ARDUINO_CORES}" in *esp8266:*) \
        mkdir /tmp/blank && echo 'void setup(){} void loop(){}' > /tmp/blank/blank.ino \
        && arduino-cli compile --fqbn esp8266:esp8266:nodemcuv2 /tmp/blank && rm -rf /tmp/blank ;; esac \
    && rm -rf "${ARDUINO_DIRECTORIES_DOWNLOADS}" /var/lib/apt/lists/* \
    && useradd --system --no-create-home compiler

# Production by default: no demo accounts, and SECRET_KEY and DATABASE_URL must be
# passed in when the container starts. There is no serial port to upload to.
ENV ENVIRONMENT=production \
    ARDUINO_COMPILE_USER=compiler \
    ENABLE_DEVICE_UPLOAD=false

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
