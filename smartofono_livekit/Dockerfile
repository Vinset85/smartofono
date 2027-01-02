FROM livekit/livekit-server:v1.14.1 AS lk-server
FROM caddy:2.11-alpine AS lk-caddy
FROM livekit/egress:v1.16.0

USER root

RUN apt-get update && apt-get install -y --no-install-recommends \
      redis-server \
      python3 \
      python3-pip \
      python3-venv \
      jq \
      curl \
      ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=lk-server /livekit-server /usr/local/bin/livekit-server
COPY --from=lk-caddy /usr/bin/caddy /usr/local/bin/caddy

WORKDIR /app
COPY token_issuer/requirements.txt /app/requirements.txt
RUN python3 -m venv /app/venv \
    && /app/venv/bin/pip install --no-cache-dir -r /app/requirements.txt

COPY token_issuer/issuer.py /app/issuer.py
COPY templates/ /app/templates/
COPY run.sh /app/run.sh
RUN chmod +x /app/run.sh

ENTRYPOINT ["/app/run.sh"]
