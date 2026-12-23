FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .
COPY policies ./policies
RUN useradd --system --uid 10001 fde && mkdir /data && chown fde /data
USER fde
ENV FDE_DB=/data/fde.db FDE_POLICY_DIR=/app/policies FDE_ORDERS_CSV=/data/orders.csv
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=3 CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=2)"
# One process on purpose: ordering and the refund worker live in one process on one SQLite file.
CMD ["uvicorn", "fde.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
