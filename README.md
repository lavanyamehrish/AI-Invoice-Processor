# Invoice Desk

A local-first invoice processing system for turning PDFs and images into reviewable financial records. The default pipeline is deterministic, runs offline after setup, and requires no API keys.

website demo live link: https://lavanya-invoice-desk.streamlit.app/

## Quick start

With Docker Compose, set `POSTGRES_PASSWORD` in a local `.env` file before the first start. Use a URL-safe password (hex works without escaping) and keep it unchanged while reusing the database volume.

```sh
(umask 077; set -C; printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)" > .env)
docker compose up --build
```

Open the [dashboard](http://127.0.0.1:8501) or the [interactive API docs](http://127.0.0.1:8000/docs). Compose starts PostgreSQL, applies the migration, and binds the two web services to loopback.

To run natively, install Python 3.11+, PostgreSQL, and Tesseract (with English language data). Create a PostgreSQL database and a user with schema creation privileges, then run:

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
export DATABASE_URL='postgresql+psycopg://YOUR_USER:YOUR_URL_ENCODED_PASSWORD@localhost:5432/YOUR_DB'
alembic upgrade head
uvicorn invoice.api:app --host 127.0.0.1 --port 8000
```

In a separate terminal with the virtual environment active, run `streamlit run dashboard.py --server.address=127.0.0.1`. For a quick local demo without PostgreSQL, set `DATABASE_URL=sqlite:///invoices.db` before running the migration and API.

![Invoice Desk overview with synthetic processing results](docs/screenshots/overview.png)

## Public demo on Streamlit Community Cloud

Deploy **`streamlit_demo.py`**, not `dashboard.py`. The public demo generates fixed synthetic invoices and does not accept uploads. Results are stored in a separate in-memory SQLite database for each browser session. It does not connect to FastAPI, PostgreSQL or Ollama, and needs no secrets. Use the Docker or native setup above for the full upload and review workflow.

1. Push the repository to GitHub, then create an app in [Streamlit Community Cloud](https://share.streamlit.io/).
2. Select the repository and branch, set **Main file path** to `streamlit_demo.py`, and select **Python 3.11** in Advanced settings. Community Cloud installs Python dependencies from `requirements.txt` and Tesseract with English data from `packages.txt`. See the [Community Cloud deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy).
3. Deploy and process both the text PDF and the scanned PDF. The text PDF should show **Approved** and the scanned PDF **Needs review** with a total mismatch.

To preview locally, install the project requirements and Tesseract as above, then run:

```sh
python -m streamlit run streamlit_demo.py --server.address=127.0.0.1
```

## Try the review workflow

1. Generate synthetic data from the repository root with `python -m scripts.synthetic`. Use the native virtual environment above, or install just `PyMuPDF` in a host Python virtual environment if the app runs in Compose.
2. In **Upload**, select all three generated files. The text PDF should approve automatically; the scan and PNG should be flagged because they use OCR.
3. In **Invoices**, select the scanned invoice. Compare the source excerpts and download the original if needed. Correct the total from 1200 to 1180, enter a reviewer name, and approve.
4. Check the audit history, filter the invoice list and download CSV. Reupload the text invoice to see duplicate detection and the failure count on **Overview**.

## Architecture

```mermaid
flowchart LR
    UI["Streamlit"] --> API["FastAPI"]
    API --> OCR["PyMuPDF / Tesseract"]
    OCR --> Extract["Deterministic field extraction"]
    Extract -. "Missing core fields, opt-in" .-> Model["Local Ollama"]
    Extract --> Validate["Pydantic + business rules"]
    Validate --> DB["SQLAlchemy / PostgreSQL"]
    API --> DB
```

The pipeline chooses text or OCR **per page**, then extracts labelled fields with evidence containing the page, source and excerpt. Evidence scores are heuristic rankings, **not calibrated probabilities**: native text starts at 0.94, OCR at 0.74, conflicting candidates at 0.45, and optional model suggestions at 0.50. An original field below 0.80 requires review. Missing core fields, mismatched totals, suspicious dates, malformed GSTINs and duplicate uploads also trigger review. Due date and GSTIN are optional. Amounts use decimal arithmetic and serialize as strings.

Originals, current fields, status, extraction evidence and processing/review audit snapshots are stored together. Exact bytes and normalized vendor plus invoice number identify duplicates. The first qualifying invoice can still be approved when later copies are flagged; a known duplicate cannot be approved. Review writes are transactional and version-checked to reject stale edits.

For the optional fallback, run Ollama locally with a model you have already installed and set `INVOICE_OLLAMA_MODEL` for the native API process. Only missing fields are considered, excerpts must occur on the supplied page, and suggestions always require review. The default Compose setup does not use Ollama.

## HTTP API

| Endpoint | Purpose |
| --- | --- |
| `POST /invoices` | Submit 1–5 multipart parts named `files`; returns per-file results. |
| `GET /invoices` | Search by `q` (vendor, number, filename), filter by `status`, paginate by `limit` and `offset`. |
| `GET /invoices/{id}` | Current fields, original evidence and audit snapshots. |
| `GET /invoices/{id}/original` | Download original bytes as an attachment. |
| `POST /invoices/{id}/review` | Send full `fields`, `reviewer`, current `version`, and `approve`. |
| `GET /invoices/export` | Export all matches for `q` and `status`. |
| `GET /stats` | Counts by current status and validation issue. |

```sh
curl -F 'files=@samples/text-invoice.pdf' -F 'files=@samples/review-invoice.pdf' \
  http://127.0.0.1:8000/invoices
```

Statuses are `approved`, `needs_review`, and `failed`. A review returns HTTP 409 for stale versions or failed invoices and 422 if approval would leave unresolved validation errors.

## Testing and scope

```sh
python -m pytest -q
```

Tests cover deterministic extraction, real OCR when Tesseract is installed, financial validation, migration-backed persistence, review, deduplication, search and export. GitHub Actions runs the suite with PostgreSQL and real OCR. To do the same locally, set `TEST_DATABASE_URL` to a **disposable empty database**; tests apply and roll back the application schema.

The MVP targets labelled English invoices. It does not infer ambiguous dates or dollar currencies, parse line items or tax breakdowns, check GSTIN registration, or provide invoice matching across vendor aliases. Uploads are synchronous, at most 12 MiB per file and 26 MiB per request; PDFs are limited to 12 pages, and images to one frame and 16 megapixels. Deployment is intended for a trusted local user: reviewer names are self-reported. Add authentication, access controls, retention, isolated document workers, and operational monitoring before handling live invoices in a shared deployment.
