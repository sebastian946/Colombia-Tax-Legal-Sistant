# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

A legal/tax assistant for Colombian law. The project is in an early stage: the backend is building a pipeline that parses Colombian legal PDFs into per-article chunks for embedding (RAG). The frontend is still the unmodified `bun init` React template. The root `README.md`, `backend/README.md` and `Dockerfile` are empty. There are no tests or linters configured yet.

## Layout

- `backend/` is the Python 3.13 project, managed with **uv** (`pyproject.toml`, `uv.lock`, `.venv`).
  - `docs/` holds the source corpus PDFs: Estatuto Tributario (laws since 1992 with their validity and constitutional-review notes), Código Sustantivo del Trabajo (Decreto-Ley 2663 de 1950), DIAN concepts, and a DIAN oficio. The content is in Spanish.
  - `embeddings/chunks_docs.py` parses PDFs/HTML (both opened with `pymupdf`) into article-level chunks and writes `data/chunks.jsonl`. Each source file is registered in `SOURCES` with a parser kind: `articles` (codes split on `ARTICULO N.` headers, tracking LIBRO/TITULO/CAPITULO headings as `section`), `concept_index` (the DIAN PDF is an index of numbered summaries, each ending in a `Concepto/Oficio NNN de <fecha>` line) and `single` (one document, split only by size). Unregistered files fall back to `articles`, then `single`. A new source usually needs a `SOURCES` entry with its page header/footer `noise` regexes and an `end_marker`.
  - The CST quotes earlier wording of articles after `Texto anterior:` / `Texto original de ...:` lines, including `ARTICULO N.` headers. `is_new_article` rejects those (header right after a history line, numbers that go backwards or jump more than `MAX_ARTICLE_GAP`), and the quoted text goes to `historical_text`. The script prints `missing_numbers` and `rejected_headers` for each run: check them after changing the parsing rules.
  - `models/models.py`: `ArticleData` is one chunk (id, doc_type, law, article, title, section, text, historical_text, date, source, page, chunk_index/chunk_count); `DocData` groups the chunks of one file. Articles longer than `MAX_CHARS` are split into parts that share the metadata.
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
```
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
