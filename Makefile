.PHONY: up down logs test lint migrate revision shell-db

up:            ## start Postgres + API (applies migrations on boot)
	docker compose up --build

down:
	docker compose down

logs:
	docker compose logs -f api

test:          ## run the test-suite inside the container
	docker compose run --rm api pytest

lint:
	docker compose run --rm api ruff check .

migrate:       ## apply migrations
	docker compose run --rm api alembic upgrade head

revision:      ## make revision m="add something"
	docker compose run --rm api alembic revision --autogenerate -m "$(m)"

shell-db:
	docker compose exec db psql -U agent -d agent_platform
