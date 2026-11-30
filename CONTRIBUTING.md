# Contributing to VoxFlow AI Studio

Thank you for contributing! Please follow these guidelines to keep the codebase clean and reliable.

## Branch Naming
- `feat/<short-description>` — new features
- `fix/<short-description>` — bug fixes
- `docs/<short-description>` — documentation updates
- `refactor/<short-description>` — code structure improvements

## Local Setup & Running Checks
```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements-dev.txt
alembic upgrade head
```

Run linting, formatting, and all tests before opening a PR:
```bash
ruff check .
ruff format --check .
pytest -v
```

## Pull Request Checklist
- [ ] All tests pass (`pytest -v`)
- [ ] Code passes `ruff check .` and `ruff format --check .`
- [ ] Database schema changes include an Alembic migration (`migrations/versions/`)
- [ ] Documentation (`README.md`, `docs/`) updated if API or config changed
