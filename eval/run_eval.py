"""Run python -m eval.run_eval with PostgreSQL's bin directory on PATH."""

import csv
import json
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import psycopg

from app.api import get_embedder, model_client
from app.ingest.service import ingest_document
from app.llm import service
from app.retrieval import search

HERE = Path(__file__).parent
OUT = HERE.parent / "data" / "eval" / "after"
USER = str(uuid4())
METHODS = {"TF-IDF": "tfidf_rank", "Semantic": "semantic_rank", "Hybrid": "fused_rank"}


@contextmanager
def local_database() -> Iterator[psycopg.Connection]:
    # A disposable local cluster. Never read the application's database URL.
    with TemporaryDirectory() as directory:
        db = Path(directory) / "pg"
        ctl = ["pg_ctl", "-D", str(db)]
        password = uuid4().hex
        pwfile = Path(directory) / "password"
        pwfile.write_text(password)
        init = ["initdb", "-D", db, "-U", "evaluator", "-E", "UTF8", "--no-locale"]
        init.extend(["-A", "scram-sha-256", f"--pwfile={pwfile}", "--no-sync"])
        subprocess.run(init, check=True, stdout=subprocess.DEVNULL)
        options = ["-l", db / "server.log", "-o", "-h 127.0.0.1 -p 55438"]
        subprocess.run([*ctl, *options, "start"], check=True)
        try:
            with psycopg.connect(
                host="127.0.0.1",
                port=55438,
                user="evaluator",
                dbname="postgres",
                password=password,
                autocommit=True,
            ) as conn:
                schema = (HERE.parent / "supabase/schema.sql").read_text()
                conn.execute("CREATE TABLE test_users(id uuid PRIMARY KEY)")
                conn.execute(schema.replace("auth.users", "test_users"))
                conn.execute("INSERT INTO test_users VALUES (%s)", (USER,))
                yield conn
        finally:
            subprocess.run([*ctl, "stop"], check=True)


def compare(app: service.AnswerService, questions: list[dict]) -> None:
    db = app.connection
    count = db.execute(
        "SELECT count(*) FROM chunks WHERE user_id=%s", (USER,)
    ).fetchone()[0]
    print(count, "chunks")
    scores = {method: [] for method in METHODS}
    for q in questions:
        if not q["expected"]:
            continue
        # See every rank before truncation, only for this offline measurement.
        with patch.object(search, "MAX_RETRIEVAL_RESULTS", count):
            rows = search.retrieve(db, USER, q["question"], app.embedder)
        for method, field in METHODS.items():
            ranks = [
                min(
                    (
                        getattr(r, field)
                        for r in rows
                        if quote in r.text
                        and (field != "tfidf_rank" or r.tfidf_score > 0)
                    ),
                    default=float("inf"),
                )
                for quote in q["expected"]
            ]
            scores[method].append(ranks)
            if max(ranks) > 4:
                print(q["id"], method, ranks)

    with (OUT / "retrieval.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["Method", "Hit@1", "Hit@4", "MRR", "Both@4"])
        for method, ranks in scores.items():
            first = [min(pair) for pair in ranks]
            metrics = [
                mean(r == 1 for r in first),
                mean(r <= 4 for r in first),
                mean(1 / r for r in first),
                mean(max(pair) <= 4 for pair in ranks if len(pair) == 2),
            ]
            writer.writerow([method, *(round(m, 4) for m in metrics)])
            print(method, metrics)


def answer(app: service.AnswerService, q: dict) -> dict:
    with patch.object(service, "small_document", wraps=service.small_document) as whole:
        start = time.perf_counter()
        final = list(app.stream(USER, q["question"]))[-1]
        seconds = round(time.perf_counter() - start, 3)
    if final.event != "final":
        raise RuntimeError(final.text)
    refused = final.text in (
        service.NOT_FOUND,
        "I couldn't find that in your documents.",
    )
    return dict(
        id=q["id"],
        question=q["question"],
        type=q["type"],
        path="whole document" if whole.called else "retrieval",
        model=final.model or "gate",
        seconds=seconds,
        refused=refused,
        answer=final.text,
        sources=json.dumps(final.sources, ensure_ascii=False),
        citation_support="",
    )


def report(rows: list[dict]) -> None:
    for path in ("whole document", "retrieval"):
        group = [r for r in rows if r["path"] == path]
        if not group:
            continue
        missing = [r for r in group if r["type"] == "unanswerable"]
        correct = sum(r["refused"] == "True" for r in missing)
        wrong = sum(r["refused"] == "True" for r in group) - correct
        citations = sum(len(json.loads(r["sources"])) for r in group)
        seconds = [float(r["seconds"]) for r in group]
        print(
            f"{path}: {correct}/{len(missing)} correct refusals, "
            f"{wrong}/{len(group) - len(missing)} wrong refusals, "
            f"{citations} citations for manual review, "
            f"mean {mean(seconds):.3f}s, median {median(seconds):.3f}s"
        )


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    questions = [
        json.loads(line)
        for line in (HERE / "questions.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    docs = {
        p.name: p.read_text(encoding="utf-8")
        for p in (HERE / "documents").glob("*.txt")
    }
    for q in questions:
        for quote in q["expected"]:
            assert docs[q["document"]].count(quote) == 1, q["id"]
            assert sum(text.count(quote) for text in docs.values()) == 1, q["id"]
    results = OUT / "answers.csv"
    with results.open("a+", newline="", encoding="utf-8-sig") as file:
        file.seek(0)
        saved = list(csv.DictReader(file))
        done = {int(row["id"]) for row in saved}
        pending = [q for q in questions if q["id"] not in done]
        if not pending:
            report(saved)
            return
        # Reset the UTF-8 encoder at EOF so a resume cannot insert another BOM.
        file.seek(0, 2)
        embedder = get_embedder()
        with local_database() as db:
            for name, text in sorted(docs.items()):
                ingest_document(db, name, text.encode(), USER, embedder)
            app = service.AnswerService(db, embedder, model_client)
            if not done:
                compare(app, questions)
            for i, q in enumerate(pending):
                if i:
                    time.sleep(13)
                print("Question", q["id"], flush=True)
                row = answer(app, q)
                writer = csv.DictWriter(file, fieldnames=list(row))
                if not done and not i:
                    writer.writeheader()
                writer.writerow(row)
                file.flush()
                print(row["path"], row["model"], row["seconds"], row["refused"])
        file.seek(0)
        report(list(csv.DictReader(file)))


if __name__ == "__main__":
    main()
