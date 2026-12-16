FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Dépendances système minimales pour le parsing PDF / santé réseau
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml LICENSE README.md ./
COPY schemas ./schemas
COPY src ./src

ARG INSTALL_FULL=false
RUN if [ "$INSTALL_FULL" = "true" ]; then \
        pip install ".[full]"; \
    else \
        pip install "."; \
    fi

RUN mkdir -p /data /output

ENTRYPOINT ["kit-prisma"]
CMD ["--help"]
