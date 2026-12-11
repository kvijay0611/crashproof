.PHONY: setup test run

setup:
	python3 -m venv .venv
	.venv/bin/pip install -r backend/requirements.txt
	cd frontend && npm install && npm run build

test:
	cd backend && ../.venv/bin/pytest -q

run:
	.venv/bin/python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
