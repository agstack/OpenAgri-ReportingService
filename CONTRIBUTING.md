# Contributing to the Reporting service

The service makes the PDF reports of OpenAgri (irrigation, fertilisation, crop protection, compost, animals and the
field notebook), so changes are kept small, tested and easy to review, and must not change a report by accident.

## Where

Open issues and pull requests at `openagri-eu/OpenAgri-ReportingService`, against `main`. Work from there is passed
on to the long-term copy at `agstack/OpenAgri-ReportingService` through pull requests.

Please report security problems privately as described in [SECURITY.md](SECURITY.md), never in a public issue.
Everyone taking part is expected to follow the [code of conduct](CODE_OF_CONDUCT.md).

## Setting up

You need Python 3.12 and, for psycopg2, the PostgreSQL client headers (`libpq-dev` on Debian and Ubuntu).

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
pre-commit install
```

The README explains the settings and how to run the service.

## Before you open a pull request

GitHub runs these checks on every push and pull request (`.github/workflows/tests.yml`); run them first:

```bash
ruff check .
cd app && python -m pytest
```

- Add or change tests with the behaviour you change, in `app/tests/unit`. The tests replace GateKeeper, Farm
  Calendar and the map services with fakes, so they need nothing running.
- A change to how a report is drawn should be checked by looking at the PDFs it makes before and after; the
  drawing tests in `test_report_drawings.py` make every report kind from full and from sparse records.
- A model change needs its migration in `alembic/versions`, made with `alembic revision --autogenerate`.
- Keep settings in the environment (`app/core/config.py` reads them) and document a new one in the README.
- Write commit messages as one short line that says what changes and why.

## Licence

The service is licensed under the Apache License 2.0. By contributing you agree that your contribution is
licensed under the same terms.
