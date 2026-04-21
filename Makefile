.PHONY: setup index run-backend run-frontend

setup:
	poetry install

index:
	poetry run python scripts/build_tag_index.py

run-backend:
	poetry run uvicorn src.api.app:api --reload --port 8000

run-frontend:
	poetry run streamlit run frontend/app.py --server.port 8501
