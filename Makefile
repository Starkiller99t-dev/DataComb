.PHONY: setup dev test lint eval bench e2e

setup:
	bash scripts/setup.sh

dev:
	bash scripts/dev.sh

lint:
	ruff check backend evaluation frontend/tests scripts

test:
	pytest backend/tests
	cd frontend && npm test

eval:
	python -m evaluation.run_evaluation

bench:
	python -m evaluation.benchmark_batch evaluation/benchmark_data/batch1 --min-accuracy 99.8

e2e:
	python -m playwright install --with-deps chromium
	cd frontend && npm run build
	pytest frontend/tests/e2e -p no:cacheprovider
