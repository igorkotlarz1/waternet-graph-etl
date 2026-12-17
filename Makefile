# HDiSED shortcuts. Every target is a thin wrapper around uv / docker compose.
.DEFAULT_GOAL := help
.PHONY: help install up down reset doctor lint format test check

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*## "}{printf "  %-10s %s\n", $$1, $$2}'

install: ## Install Python dependencies (uv sync)
	uv sync

up: ## Start PostGIS and Neo4j and wait until healthy
	docker compose up -d --wait

down: ## Stop the containers (data is kept)
	docker compose down

reset: ## Stop the containers and wipe the database volumes
	docker compose down -v

doctor: ## Check connectivity to PostGIS and Neo4j
	uv run hdised doctor

lint: ## Ruff lint and format check
	uv run ruff check .
	uv run ruff format --check .

format: ## Auto-format and fix with ruff
	uv run ruff format .
	uv run ruff check --fix .

test: ## Unit tests (without e2e)
	uv run pytest -q -m "not e2e"

check: lint test ## Lint and tests
