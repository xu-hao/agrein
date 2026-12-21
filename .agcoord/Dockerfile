FROM python:3.12-slim

WORKDIR /workspace

COPY requirements-check.txt /tmp/requirements-check.txt
RUN python -m pip install --no-cache-dir -r /tmp/requirements-check.txt \
    && rm -f /tmp/requirements-check.txt
