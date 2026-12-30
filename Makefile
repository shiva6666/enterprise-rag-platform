COMPOSE = docker compose --env-file .env -f infra/docker/docker-compose.yml -f infra/docker/docker-compose.app.yml

.PHONY: up down logs ps

.env:
	cp .env.example .env

up: .env
	$(COMPOSE) up -d --build

down: .env
	$(COMPOSE) down

logs: .env
	$(COMPOSE) logs -f api ingest-worker web

ps: .env
	$(COMPOSE) ps -a
