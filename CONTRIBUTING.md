# Contributing

Thanks for helping. Keep changes small, tested, and free of personal data.

By submitting a pull request, you agree that your contribution is licensed under the same [FSL-1.1-ALv2](LICENSE) terms as the rest of the project. See [COMMERCIAL.md](COMMERCIAL.md) for what counts as permitted vs competing commercial use.

## Setup

Python 3.11+. From the repo root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pre-commit install
```

On macOS or Linux:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pre-commit install
```

Copy `.env.example` to `.env` and fill in your project values. Never commit `.env`.

VS Code / Cursor users can open the repo in the Dev Container (`.devcontainer/devcontainer.json`) instead of installing tools by hand.

## Checks

Run these before you open a PR:

```powershell
ruff check .
pytest --cov=src --cov-report=term-missing
mypy src
```

Or: `make lint` and `make test`.

Pre-commit runs `ruff check --fix` on staged Python files. If a hook changes a file, stage it and commit again.

## Pull requests

1. One concern per PR. Do not mix lint cleanup with feature work unless the lint is required for the change.
2. Add or update tests for behavior you change.
3. Do not include secrets, HMAC keys, service-account JSON, real email addresses, client names, or local machine paths.
4. Use placeholders in docs and examples: `your-project-id`, `my-ingest`, `your-email@example.com`. No personal vault paths, client names, or private phase numbers. Docs describe the product, not one operator's setup.
5. Follow the existing package layout under `src/`. Register new content or adapters the same way the voice ingest path works.
6. PRs never deploy. Push to `main` deploys only after tests pass and the GitHub `production` environment is approved.

## Reporting issues

Use the GitHub issue templates. For security problems, see [SECURITY.md](SECURITY.md). Do not file public issues that include credentials or private recordings.
