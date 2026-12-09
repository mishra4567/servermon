# servermon

Windows testing: use `-f docker-compose.windows.yml` with every docker compose command.

## Run (Docker, Linux)
    cp .env.example .env        # then set a long random SERVERMON_API_KEY
                                # e.g. openssl rand -hex 32
    docker compose up -d --build

## Use the CLI (inside the container)
    docker compose exec servermon servermon status
    docker compose exec servermon servermon ps --sort cpu --top 10
    docker compose exec servermon servermon disks --json
(the container already has SERVERMON_API_KEY from .env)

## Storage: what uses the space
    servermon storage                  # biggest top-level folders
    servermon storage /var --top 10    # drill into a folder
    servermon storage --programs       # total per program (Docker, MySQL, logs...)
    servermon storage --scan           # scan now (otherwise hourly, in the background)
Settings (env vars): SERVERMON_SCAN_PATHS, SERVERMON_SCAN_INTERVAL (seconds),
SERVERMON_SCAN_DEPTH. Add your own folder-to-program rules in app/scanner.py (RULES).

## Call the API
    curl -H "X-API-Key: $KEY" http://127.0.0.1:8080/api/overview
    # interactive docs: http://127.0.0.1:8080/docs

## Develop
    docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
    pip install -e . pytest && pytest

## Install on a Linux server
    sudo bash install.sh              # Docker if it is running, otherwise native
    sudo bash install.sh --native     # Python venv + systemd or OpenRC, no Docker
    sudo bash install.sh --docker     # force Docker (needed for --domain HTTPS)
    sudo servermon status
    sudo bash /opt/servermon/uninstall.sh
History is not moved when you switch between Docker and native.
