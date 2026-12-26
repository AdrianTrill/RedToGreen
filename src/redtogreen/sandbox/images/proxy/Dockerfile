FROM debian:trixie-slim

RUN apt-get update \
    && apt-get install --yes --no-install-recommends squid \
    && rm -rf /var/lib/apt/lists/*
COPY squid.conf /etc/squid/squid.conf

USER proxy
CMD ["squid", "--foreground"]
