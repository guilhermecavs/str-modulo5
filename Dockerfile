FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
COPY pyproject.toml README.md ./
COPY src ./src
COPY config ./config
RUN pip install --no-deps pyyaml==6.0.2 && pip install --no-deps -e .
EXPOSE 5500 5300
