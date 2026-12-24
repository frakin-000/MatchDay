FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MATCHDAY_DEMO=0
COPY infra/requirements.functions.txt infra/requirements.container.txt /tmp/dependencies/
RUN pip install --no-cache-dir -r /tmp/dependencies/requirements.container.txt
COPY backend ./backend
COPY db ./db
COPY data ./data
COPY frontend ./frontend
RUN useradd --uid 10001 --create-home matchday
USER 10001
EXPOSE 8080
CMD ["sh", "-c", "exec python -m uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8080} --no-access-log"]
