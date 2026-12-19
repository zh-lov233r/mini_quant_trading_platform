ARG ENGINEERING_BASE_IMAGE=python:3.12-slim
FROM ${ENGINEERING_BASE_IMAGE}
RUN apt-get update && apt-get install --no-install-recommends -y g++ && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt setuptools wheel pybind11==3.1.0
COPY backend /opt/quant/backend
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/opt/quant/backend:/opt/quant
WORKDIR /tmp
