.PHONY: setup check lint type test coverage-verifier format check-api check-web

setup:
	uv sync
	uv run pre-commit install

check: lint type test coverage-verifier

lint:
	uv run ruff check .
	uv run ruff format --check .

type:
	uv run mypy

test:
	uv run pytest -q

# 규칙 엔진은 커버리지 100%를 지킨다.
coverage-verifier:
	uv run pytest -q tests/verifier --cov=worker/verifier --cov-fail-under=100 --cov-report=term-missing

# PostgreSQL이 필요하다(api/README.md).
check-api:
	cd api && ./gradlew check

# Chromium이 필요하다(web/README.md).
check-web:
	cd web && pnpm lint && pnpm type && pnpm test && pnpm build && pnpm e2e

format:
	uv run ruff check --fix .
	uv run ruff format .
