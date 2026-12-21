---
title: Pack Artwork Checker
colorFrom: green
colorTo: gray
sdk: docker
app_port: 7860
---

# Pack artwork checker

Upload a label artwork. In a few seconds it tells you what is wrong, where, and which rule it breaks.
Then it takes the version through five approvals, with a history nobody can quietly change.

Design decisions, test results and known gaps are in [BUILD_LOG.md](BUILD_LOG.md).
The required output is [output/check_results.csv](output/check_results.csv).

## Run it

With Docker:

```
cp .env.example .env        # fill in SESSION_SECRET, AUDIT_SECRET and DEMO_PASSWORD
docker build -t packcheck .
docker run --env-file .env -p 8000:7860 packcheck
```

Open http://localhost:8000. Without `DATABASE_URL`, data is kept in SQLite inside the container and is lost with it.

Without Docker (Python 3.11):

```
cd backend
pip install -r requirements-dev.txt
uvicorn app.main:app --port 8000
```

On first start it creates one login per role, all using `DEMO_PASSWORD`:

| Email | Can do |
|---|---|
| designer@example.com | Upload artwork and new versions |
| design.lead@example.com | Upload, and approve step 1 (not their own uploads) |
| brand.manager@example.com | Approve step 2 |
| regulatory@example.com | Approve step 3 |
| quality@example.com | Approve step 4 |
| print.vendor@example.com | Approve step 5 |

## Where things are

| File | What it does |
|---|---|
| `backend/app/templates/*.html` | The pages, in plain HTML. Every button is an ordinary form |
| `backend/app/static/style.css` | All the styling |
| `backend/app/pages.py` | Fills in the pages, and handles each form |
| `backend/app/views.py` | The actions behind the forms: upload, approve, reject, dismiss |
| `backend/app/workflow.py` | Whose turn it is, and who may do what |
| `backend/app/checker/` | Reading and checking a label: OCR, rules, and the Gemini second reader |
| `backend/app/main.py` | Starts the app, and a JSON API under `/api` for other tools |

There is no JavaScript. While a check runs, the page reloads itself every few seconds until it finishes.

## Commands

Run these from `backend/`:

```
pytest                                  # 65 tests, no OCR or network needed
python -m app.export                    # rebuild output/check_results.csv
python -m eval.run_eval --seed 7        # accuracy on 60 generated labels
TEST_DATABASE_URL=postgresql://... pytest tests/test_workflow.py   # wipes that database
```

## Deploy

Needs a host with at least 1 GB of memory, and a Postgres database. Set the variables from `.env.example`
as secrets on the host, with `COOKIE_SECURE=true` and `APP_URL` set to the public address.

**On AWS with the other four apps:** see [deploy/aws/README.md](../deploy/aws/README.md). It sets all of the above for you.
