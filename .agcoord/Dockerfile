FROM python:3.12-slim

WORKDIR /workspace

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements-check.txt /tmp/requirements-check.txt
RUN python -m pip install --no-cache-dir -r /tmp/requirements-check.txt \
    && rm -f /tmp/requirements-check.txt

RUN curl -fsSL https://claude.ai/install.sh | bash \
    && install -m 0755 "$(readlink -f /root/.local/bin/claude)" /usr/local/bin/claude \
    && curl -fsSL https://antigravity.google/cli/install.sh | bash \
    && install -m 0755 "$(readlink -f /root/.local/bin/agy)" /usr/local/bin/agy \
    && rm -rf /root/.local /root/.cache
