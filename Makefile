.PHONY: install dev api web mcp test eval eval-local compare golden docker

install:        ## python + node deps
	pip install -r requirements-dev.txt && cd frontend && npm ci
golden:         ## rebuild the golden set and the sample PDF
	python scripts/build_golden_set.py && python scripts/make_sample_pdf.py
api:            ## backend on :8000
	uvicorn finagent.api:app --reload --port 8000
web:            ## frontend dev server on :5173 (proxies /api to :8000)
	cd frontend && npm run dev
mcp:            ## MCP server over stdio (for Claude Desktop / Cursor)
	python -m finagent.mcp_server
test:
	pytest -q
eval:           ## regression suite with the configured provider
	python evals/run_eval.py
eval-rules:
	python evals/run_eval.py --provider none
eval-local:
	python evals/run_eval.py --provider ollama
compare:        ## benchmark table for the README
	python evals/run_eval.py --compare
docker:
	docker compose up --build
