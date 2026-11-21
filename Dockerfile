# syntax=docker/dockerfile:1

FROM python:3.11-slim

RUN apt-get update && apt-get install -y \
    ffmpeg \
    git \
    openssh-client \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .

RUN pip install --upgrade pip setuptools wheel \
    && pip install --no-cache-dir -r requirements.txt

COPY . .

ARG COMMIT_SHA
ENV COMMIT_SHA=$COMMIT_SHA

ENV PORT=8080
EXPOSE 8080

CMD exec uvicorn src.main:app --host 0.0.0.0 --port $PORT
