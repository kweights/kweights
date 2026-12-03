---
title: Contributing
description: How to work on kweights and on this website.
---

Contributions are welcome: bug reports, documentation fixes and code.
For a large change, please open an issue first.

## The application

The code is in [kweights/kweights](https://github.com/kweights/kweights).

| Path                    | What                                               |
| ----------------------- | -------------------------------------------------- |
| `backend/`              | Python (FastAPI) service: API, import jobs, checks |
| `frontend/`             | React + TypeScript + PatternFly web UI             |
| `deploy/helm/kweights/` | Helm chart                                         |
| `docs/`                 | Documentation sources                              |
| `brand/`                | Logo, icons and colours                            |

Run the backend tests:

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/ruff check kweights tests
```

Tests use moto for S3 and a fake Kubernetes API, so no cluster is needed.
`CONTRIBUTING.md` in the repository shows how to run the service locally.

## This website

The website is in [kweights/kweights.github.io](https://github.com/kweights/kweights.github.io).
It is built with Astro and Starlight. Its `README.md` explains how to run it and add a page.

## Rules

- Pin dependency versions. Choose releases that are at least two weeks old.
- Never commit secrets, kubeconfigs or `.env` files.
- Add a test for each bug fix and each feature.
- Write documentation in plain, short sentences, with real file names and commands.
- By contributing you agree that your work is licensed under the Apache License 2.0.
