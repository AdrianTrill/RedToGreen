ARG PYTHON_VERSION=3.12
FROM python:${PYTHON_VERSION}-slim

RUN apt-get update \
    && apt-get install --yes --no-install-recommends build-essential curl git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --root-user-action=ignore uv==0.14.0

# GitHub's machines have Node.js as well. The type checker pyright needs it.
COPY --from=node:24-trixie-slim /usr/local/bin/node /usr/local/bin/node

# The same user ID as GitHub's Linux runners.
RUN useradd --create-home --uid 1001 runner \
    && install --directory --owner=runner --group=runner /workspace

COPY runner-files.sh /opt/runner-files.sh

USER runner
RUN python -m venv /home/runner/venv \
    && mkdir /home/runner/ci \
    && touch /home/runner/ci/env /home/runner/ci/path /home/runner/ci/output /home/runner/ci/summary
ENV PATH=/home/runner/venv/bin:$PATH \
    VIRTUAL_ENV=/home/runner/venv
WORKDIR /workspace
