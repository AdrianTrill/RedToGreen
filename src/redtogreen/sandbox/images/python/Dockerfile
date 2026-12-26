ARG PYTHON_VERSION=3.12
FROM python:${PYTHON_VERSION}-slim

RUN apt-get update \
    && apt-get install --yes --no-install-recommends build-essential curl git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --root-user-action=ignore uv==0.14.0

# The same user ID as GitHub's Linux runners.
RUN useradd --create-home --uid 1001 runner \
    && install --directory --owner=runner --group=runner /workspace

USER runner
RUN python -m venv /home/runner/venv
ENV PATH=/home/runner/venv/bin:$PATH \
    VIRTUAL_ENV=/home/runner/venv
WORKDIR /workspace
