"""Sobe a API: uv run python -m esteira"""

import uvicorn

from esteira.config import API_HOST, API_PORTA


def main() -> None:
    uvicorn.run("esteira.api:app", host=API_HOST, port=API_PORTA)


if __name__ == "__main__":
    main()
