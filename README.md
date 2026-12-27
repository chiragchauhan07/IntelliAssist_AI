# IntelliAssist AI

Upload documents, ask a question and select a numbered citation to read the
highlighted passage. Each signed-in user has their own documents and saved
chats. The app also generates summaries and tone assessments.

Supported files include PDF, DOCX, PPTX, XLSX, TXT, Markdown, CSV, HTML,
PNG, JPEG, WebP, TIFF and ZIP archives of these formats.

## How it works

FastAPI serves a plain HTML, CSS and JavaScript interface. Supabase handles
sign-in. The server verifies the user ID and scopes database queries to it.
Postgres stores extracted text, passage offsets, embeddings and conversations.
English Tesseract reads scanned pages and images.

For a question about one identified document of up to 20,000 characters, the
app sends its passages in order. Otherwise, it combines TF-IDF keyword ranks
with MiniLM similarity ranks from FAISS and takes the top four passages.
If both searches score too low, the app declines to answer. Gemini receives
labelled passages through LangChain and streams the answer. Citations use
the saved offsets in the extracted text.

## Run locally

1. Create a Supabase project with ES256 signing keys. Run
   [schema.sql](supabase/schema.sql) once in a new project's SQL editor.
   Enable email sign-in and configure [Google sign-in](https://supabase.com/docs/guides/auth/social-login/auth-google).
   Allow `http://127.0.0.1:8793/` in Supabase Auth redirect URLs.
2. Copy `.env.example` to `.env` and fill in the five values below. Keep
   `.env` out of Git.
3. From the repository root, run these commands with Docker Desktop running.
   The build downloads the English OCR tools and MiniLM model.

```sh
docker build -t intelliassist .
docker run --rm --env-file .env -p 127.0.0.1:8793:10000 intelliassist
```

Open [the local app](http://127.0.0.1:8793/).

| Variable | Value |
|---|---|
| `GEMINI_API_KEY` | Server-side Gemini API key |
| `KEY_ENCRYPTION_SECRET` | A random 32-byte secret encoded as 64 hex characters |
| `SUPABASE_URL` | Supabase project URL |
| `SUPABASE_PUBLISHABLE_KEY` | Browser-safe publishable key |
| `DATABASE_URL` | Postgres session pooler URI, port 5432, with a URL-encoded password |

Generate the encryption secret once with Python's `secrets.token_hex(32)`.
Keep it private and backed up. Changing it makes saved keys unreadable.

Users can add a [Gemini key](https://aistudio.google.com/apikey) in Settings.
The server checks access to the primary model and encrypts the key with
AES-GCM bound to the signed-in user ID. It decrypts the key when building
that user's Gemini client. Removing the key restores shared access. Personal
usage counts against the user's Google project and may incur charges.

For development without Docker, use Python 3.12 in a virtual environment
and install Tesseract with English data on your PATH. Run
`python -m pip install -r requirements-dev.txt`, then
`python -m uvicorn app.main:app --port 8793`. Run `python -m pytest`,
`ruff check .` and `node --test tests/passage.test.mjs` to check changes.
Database tests create and remove a temporary schema.

## Evaluation

Run `python -m eval.run_eval` from the root with PostgreSQL's `bin` directory
on PATH and port 55438 free. The runner creates a temporary local database,
uses Gemini quota and resumes from saved answers in `data/eval/after/`.
Move that folder aside to start a fresh run.

Four fictional documents produced 52 passages. For 22 answerable questions,
a hit means at least one expected quote appeared in the first one or four
results. MRR averages the reciprocal rank of the first match.

| Search | Hit@1 | Hit@4 | MRR | Both passages in top four |
|---|---:|---:|---:|---:|
| TF-IDF | 54.55% | 81.82% | 0.6583 | 2/4 |
| MiniLM | 59.09% | 90.91% | 0.7540 | 3/4 |
| Hybrid | 63.64% | 81.82% | 0.7361 | 2/4 |

This comparison bypassed the whole-document shortcut. With normal answering,
the app refused all six unanswerable questions and three answerable ones.
One additional response was incomplete. This small set does not establish
general accuracy. A matching passage does not guarantee a correct answer.
Citation support still needs manual review.

## Limits

- Up to five documents per account and 10 MB per file. ZIP uploads allow
  five entries and 25 MB unpacked, with no nested archives.
- OCR is English only, with up to 20 reads per file, 12 megapixels per
  image and 10 seconds per read. OCR can misread text and tables.
- Questions are limited to 4,000 characters. Summary and tone analysis
  use at most 200,000 characters per document.
- Extracted content is stored in Postgres and relevant text is sent to
  Google Gemini. Do not upload confidential files.
