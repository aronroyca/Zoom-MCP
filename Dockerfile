FROM python:3.11-slim

WORKDIR /app

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Copy project files
COPY pyproject.toml .
COPY src/ src/

# Install dependencies (no dev extras, no editable install)
RUN uv pip install --system --no-cache .

# Cloud Run expects PORT env var; default 8080
ENV PORT=8080

EXPOSE 8080

CMD ["python", "-m", "zoom_mcp"]
