# IMDX Incident Response Agent - Dockerfile
FROM python:3.10-slim

WORKDIR /app

# Install system dependencies including make
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    make \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements and install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source code - ops_sim.py is in agent/ directory
COPY agent/ ./agent/
COPY Makefile .
COPY tests/ ./tests/

# Create directories for outputs
RUN mkdir -p replays logs reports eval_results

# Set environment
ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1

# Default command
CMD ["make", "eval"]