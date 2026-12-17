# AGENTS.md

Rules for changing this app. See `README.md` for the layout and how to run it.

- `07_Datasets` is read-only. Never write, move, or delete anything there. New columns go in the views in `src/baseball_query/data.py`.
- Keep the one-`SELECT` check in `Database.check`. DuckDB's `allowed_directories` also permits writes, so this check is what protects the raw files.
- Model input is the question, the schema, `knowledge/*.md`, and query results. Never put exam answers or exam SQL in `knowledge/`.
- Add a note to `knowledge/` only for a failure seen in an evaluation. Prefer a view column or a check in code when one can settle it.
- Settle the expected answers before running the model, and do not change them afterward unless they are wrong. Check for ties in rankings.
- After changing a prompt, `knowledge/`, a view, or the model: run `pytest`, every evaluation set, and `verify_grounding.py`. A changed question set or grader makes older scores not comparable.
- Once a failure on a question has been used to improve the app, that question is no longer unseen. Add new questions to measure real accuracy.
- Call Ollama only at `127.0.0.1:11434`. Do not send questions or data to an outside service.
- The app is English only. Do not add Korean text or a second prompt language.
- Keep the Retrosheet notice in the window and the README.
- Do not commit `.venv/`, caches, data files, or secrets.
