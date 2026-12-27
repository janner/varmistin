# varmistin-runner:1 — browser/HTTP driver container (design 13 §2).
# Built by `varmistin env build` from the varmistin package source (context: src/);
# no repository code is copied into the runner image.
FROM python:3.13-slim-bookworm

RUN apt-get update \
  && apt-get install -y --no-install-recommends ffmpeg libatomic1 \
  && rm -rf /var/lib/apt/lists/*

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN pip install --no-cache-dir playwright==1.66.1 'PyYAML>=6' 'jsonschema>=4.22' \
  && python -m playwright install --with-deps chromium

COPY varmistin /opt/varmistin/varmistin
ENV PYTHONPATH=/opt/varmistin \
    HOME=/tmp
