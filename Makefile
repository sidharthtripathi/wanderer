.PHONY: infra-up infra-down migrate seed run-core-api run-ai-orchestrator lint test

UV ?= uv

infra-up:
	docker compose -f infra/docker/docker-compose.yml up -d

infra-down:
	docker compose -f infra/docker/docker-compose.yml down

migrate:
	cd backend/ai-orchestrator && PYTHONPATH=. $(UV) run --locked python ../../scripts/migrate.py

seed:
	cd backend/ai-orchestrator && PYTHONPATH=. $(UV) run --locked python ../../scripts/migrate.py --seed

run-core-api:
	cd backend/core-api && $(UV) run --locked uvicorn app.main:app --reload --port 8080

run-ai-orchestrator:
	cd backend/ai-orchestrator && $(UV) run --locked uvicorn app.main:app --reload --port 8081

lint:
	cd backend/core-api && $(UV) run --locked ruff check .
	cd backend/ai-orchestrator && $(UV) run --locked ruff check . ../../scripts

test:
	cd backend/core-api && $(UV) run --locked python -m pytest
	cd backend/ai-orchestrator && $(UV) run --locked python -m pytest
