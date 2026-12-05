# VoiceGuard - every target needs only Docker (no local Python/Node).
IMAGE      ?= voiceguard:local
TEST_IMAGE ?= voiceguard-test:local
PORT       ?= 8000
BENCH_ARGS ?=

.PHONY: run build test test-pg test-local bench bench-full up-full down-full clean

## run: build the single image (frontend + API) and start it on :$(PORT) - default mode
run: build
	docker run --rm -p $(PORT):8000 --name voiceguard $(IMAGE)

build:
	docker build -t $(IMAGE) .

## test: full suite in a container (SQLite variants; PostgreSQL variants skip)
test:
	docker build --target test -t $(TEST_IMAGE) .
	docker run --rm $(TEST_IMAGE)

## test-pg: full suite incl. the PostgreSQL variants against a throwaway pinned postgres
test-pg:
	docker compose --profile test run --rm --build tests
	docker compose --profile test rm -sf postgres-test

## test-local: run pytest with the local venv (pip install -r requirements-dev.txt)
test-local:
	python -m pytest -q

## bench: fresh default-mode container + Locust burst workload; results in load_tests/results/
bench: build
	docker build --target test -t $(TEST_IMAGE) .
	-docker rm -f vg-bench >/dev/null 2>&1
	-docker network create vg-bench-net >/dev/null 2>&1
	docker run -d --rm --name vg-bench --network vg-bench-net -e SEED_ON_START=false $(IMAGE)
	docker run --rm --network vg-bench-net -u root -v "$(CURDIR)/load_tests/results:/app/load_tests/results" \
	  $(TEST_IMAGE) python scripts/run_benchmark.py --host http://vg-bench:8000 --label default-sqlite $(BENCH_ARGS)
	docker rm -f vg-bench

## bench-full: same workload against full mode (make up-full first)
bench-full:
	docker build --target test -t $(TEST_IMAGE) .
	docker run --rm --network voiceguard_default -u root -v "$(CURDIR)/load_tests/results:/app/load_tests/results" \
	  $(TEST_IMAGE) python scripts/run_benchmark.py --host http://api:8000 --label full-postgres $(BENCH_ARGS)

## up-full: PostgreSQL + Redis + API + 2 separate worker containers
up-full:
	docker compose up --build -d
	@echo "VoiceGuard (full mode) on http://localhost:8000 - scale workers: docker compose up -d --scale worker=4"

down-full:
	docker compose down

## clean: remove containers, compose volumes, images, local DB and build output
clean:
	-docker rm -f voiceguard vg-bench
	-docker compose --profile test down -v --remove-orphans
	-docker network rm vg-bench-net
	-docker image rm $(IMAGE) $(TEST_IMAGE)
	rm -rf var src/frontend/dist
