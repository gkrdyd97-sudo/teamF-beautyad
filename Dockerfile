FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /uvx /bin/
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --group postgres --group ui
COPY app ./app
COPY db ./db
COPY ui ./ui
COPY scripts ./scripts
RUN mkdir -p /app/data
ENV PATH="/app/.venv/bin:$PATH"
CMD ["uvicorn", "app.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
