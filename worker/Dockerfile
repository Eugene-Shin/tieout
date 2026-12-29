# 저장소의 맨 위에서 짓는다: docker build -f worker/Dockerfile .
FROM python:3.13-slim
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project --no-cache
COPY worker worker
COPY rules rules
COPY taxonomies taxonomies
# 규칙은 테스트 사례가 있어야 읽힌다.
COPY tests/fixtures tests/fixtures
RUN uv sync --locked --no-dev --no-cache && useradd --system --no-create-home tieout && install -d -o tieout /data
USER tieout
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
CMD ["python", "-m", "worker.service.main"]
