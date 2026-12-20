ARG BUILD_ARCH=amd64
FROM ghcr.io/home-assistant/${BUILD_ARCH}-base-debian:bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /opt/boodschappen

# Pure-Python dependencies only (see the authoring guide §4).
# pip needs --break-system-packages on Debian.
COPY requirements.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-pip jq ca-certificates \
    && pip3 install --no-cache-dir --break-system-packages -r requirements.txt \
    && apt-get purge -y --auto-remove python3-pip \
    && rm -rf /var/lib/apt/lists/*

COPY app/ ./app/

COPY run.sh /run.sh
RUN chmod a+x /run.sh

LABEL io.hass.name="Boodschappen" \
      io.hass.description="Lidl Plus receipts tick off the shopping list" \
      io.hass.type="addon" \
      io.hass.arch="aarch64|amd64|armv7"

CMD [ "/run.sh" ]
