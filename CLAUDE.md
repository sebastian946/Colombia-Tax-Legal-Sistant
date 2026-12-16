# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

A legal/tax assistant for Colombian law. The project is in an early stage: the backend is building a pipeline that parses Colombian legal PDFs into per-article chunks for embedding (RAG). The frontend is still the unmodified `bun init` React template. The root `README.md`, `backend/README.md` and `Dockerfile` are empty. The backend has pytest tests (no linter yet), run in CI by `.github/workflows/backend-tests.yml`.

## Layout

- `backend/` is the Python 3.13 project, managed with **uv** (`pyproject.toml`, `uv.lock`, `.venv`).
  - `docs/` holds the source corpus PDFs: Estatuto Tributario (laws since 1992 with their validity and constitutional-review notes), Código Sustantivo del Trabajo (Decreto-Ley 2663 de 1950), DIAN concepts, and a DIAN oficio. The content is in Spanish.
  - `embeddings/chunks_docs.py` parses PDFs/HTML (both opened with `pymupdf`) into article-level chunks and writes `data/chunks.jsonl`. Each source file is registered in `SOURCES` with a parser kind: `articles` (codes split on `ARTICULO N.` headers, tracking LIBRO/TITULO/CAPITULO headings as `section`), `concept_index` (the DIAN PDF is an index of numbered summaries, each ending in a `Concepto/Oficio NNN de <fecha>` line) and `single` (one document, split only by size). Unregistered files fall back to `articles`, then `single`. A new source usually needs a `SOURCES` entry with its page header/footer `noise` regexes and an `end_marker`.
  - The CST quotes earlier wording of articles after `Texto anterior:` / `Texto original de ...:` lines, including `ARTICULO N.` headers. `is_new_article` rejects those (header right after a history line, numbers that go backwards or jump more than `MAX_ARTICLE_GAP`), and the quoted text goes to `historical_text`. The script prints `missing_numbers` and `rejected_headers` for each run: check them after changing the parsing rules.
  - `graph/references.py` reads `data/chunks.jsonl` and writes `data/edges.jsonl`: one `ReferenceEdge` per reference found in a chunk's text (`modificado_por`, `derogado_por`, `inexequible_por`, `fuente`, `ver`, `referencia`, ... see `RELATIONS`). Nodes are article ids (the chunk id without `-pN`, e.g. `cst-art-64`); `target_id` is set only when the cited article is in the corpus. Law names are normalized by `normalize_law` ("Decreto Nacional 089 de 2014" -> "Decreto 89 de 2014"), and laws of the corpus map to the exact `law` string their chunks use, so both ends of an edge name the same node. An article number with no law after it means the same code only for `codigo`/`estatuto` chunks; DIAN concepts need an explicit law.
  - `models/models.py`: `ArticleData` is one chunk (id, doc_type, law, article, title, section, text, historical_text, date, source, page, chunk_index/chunk_count); `ReferenceEdge` is one graph edge; `DocData` groups the chunks of one file. Articles longer than `MAX_CHARS` are split into parts that share the metadata.
  - `main.py` is a placeholder entry point.
- `frontend/` is a Bun and React 19 app. `src/index.ts` is a `Bun.serve` server that serves `index.html` with HMR and defines the sample `/api/hello` routes. Only env vars prefixed with `BUN_PUBLIC_*` are exposed to the browser (see `bunfig.toml`).

## Commands

Backend (run from `backend/`):
```bash
uv sync                                   # install deps into backend/.venv
uv add <pkg>                              # add a dependency
uv run python main.py
uv run python -m embeddings.chunks_docs                  # parse every file in docs/ -> data/chunks.jsonl
uv run python -m embeddings.chunks_docs docs/X.pdf --out /tmp/x.jsonl --max-chars 4000
uv run python -m graph.references                        # data/chunks.jsonl -> data/edges.jsonl
uv run pytest                                            # all tests (pythonpath and testpaths are set in pyproject.toml)
uv run pytest tests/test_references.py::test_see_reference   # a single test
uv run pytest -m "not corpus"                            # skip the tests that parse the real PDFs in docs/
```
Tests in `tests/` are built from real sentences of the corpus; when a parsing rule changes, add the sentence that motivated it as a test.
Imports are relative to `backend/` (`from models.models import ...`): run modules with `-m` from `backend/`. `chunks_docs.py` also adds `backend/` to `sys.path` so it can be run directly as a file.

Frontend (run from `frontend/`):
```bash
bun install
bun dev          # hot-reloading dev server
bun run build    # production bundle to dist/
bun start        # production server
bun check        # type check
bun fmt          # format
```

## Notes

- `.vscode/settings.json` sets the interpreter to `backend/.venv/Scripts/python.exe` (the Windows layout) and adds `backend/` to the analysis paths, so imports inside the backend are written relative to `backend/` (for example `from models.models import ...`).
- Branch naming seen so far: `BE/<Feature>` for backend work; `main` is the PR target.
