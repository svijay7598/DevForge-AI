# DevForge AI — developer entry points.
# Windows users without `make` can use the identical make.ps1 / make.cmd.

PY := backend/.venv/Scripts/python.exe
VENV_BIN := backend/.venv/Scripts

.DEFAULT_GOAL := help

.PHONY: help
help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

# ---------------------------------------------------------------- environment
.PHONY: setup
setup:  ## Install backend and frontend dependencies
	cd backend && uv sync --extra dev
	cd frontend && npm install

.PHONY: check-tools
check-tools:  ## Verify Node, uv and Docker meet the project requirements
	@node -e "const [M,m]=process.versions.node.split('.').map(Number); const ok=(M===22&&m>=22)||(M===24&&m>=15)||M>=26; if(!ok){console.error('Node '+process.versions.node+' is too old; Angular 22 needs ^22.22.3 || ^24.15.0 || >=26');process.exit(1)} console.log('node ok: '+process.versions.node)"
	@uv --version
	@docker info --format 'docker ok: {{.ServerVersion}}'

# ---------------------------------------------------------------- stack
.PHONY: dev
dev:  ## Start the full stack in Docker
	docker compose up -d --build
	@echo "api  -> http://localhost:8000/docs"
	@echo "web  -> http://localhost:4200"

.PHONY: infra
infra:  ## Start only Postgres and Redis (for running the API on the host)
	docker compose up -d postgres redis

.PHONY: down
down:  ## Stop the stack
	docker compose down

.PHONY: clean
clean:  ## Stop the stack and delete its volumes (DESTROYS LOCAL DATA)
	docker compose down -v

.PHONY: logs
logs:  ## Tail logs from all services
	docker compose logs -f

.PHONY: ps
ps:  ## Show service status
	docker compose ps

# ---------------------------------------------------------------- database
.PHONY: migrate
migrate:  ## Apply database migrations
	cd backend && $(CURDIR)/$(PY) -m alembic upgrade head

.PHONY: migration
migration:  ## Create a migration:  make migration m="add projects"
	cd backend && $(CURDIR)/$(PY) -m alembic revision --autogenerate -m "$(m)"
	cd backend && $(CURDIR)/$(VENV_BIN)/ruff.exe format migrations/versions

.PHONY: db-shell
db-shell:  ## Open psql against the dev database
	docker compose exec postgres psql -U devforge -d devforge

# ---------------------------------------------------------------- quality
.PHONY: test
test: test-backend test-frontend  ## Run every test suite

.PHONY: test-backend
test-backend:  ## Backend unit tests
	cd backend && $(CURDIR)/$(PY) -m pytest tests/unit -q

.PHONY: test-integration
test-integration:  ## Backend integration tests (needs the stack running)
	cd backend && $(CURDIR)/$(PY) -m pytest tests/integration -q

.PHONY: test-frontend
test-frontend:  ## Frontend unit tests
	cd frontend && npm run test:ci

.PHONY: lint
lint:  ## Lint and type-check everything
	cd backend && $(CURDIR)/$(VENV_BIN)/ruff.exe check app tests migrations
	cd backend && $(CURDIR)/$(VENV_BIN)/ruff.exe format --check app tests migrations
	cd backend && $(CURDIR)/$(VENV_BIN)/lint-imports.exe pyproject.toml
	cd backend && $(CURDIR)/$(VENV_BIN)/mypy.exe
	cd frontend && npm run typecheck
	cd frontend && npm run lint

.PHONY: format
format:  ## Auto-format the backend
	cd backend && $(CURDIR)/$(VENV_BIN)/ruff.exe check --fix app tests migrations
	cd backend && $(CURDIR)/$(VENV_BIN)/ruff.exe format app tests migrations
