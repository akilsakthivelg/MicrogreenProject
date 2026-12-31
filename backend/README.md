# Red Amaranthus RAG analysis

This is advisory analysis, not a validated cultivation recipe. It retrieves context from the versioned knowledge files, calls Gemini through its OpenAI-compatible API, and stores results privately in Supabase. Scheduled analysis never sends relay commands. Optional structured proposals can be sent only by a signed-in admin after explicit approval and a separately enabled safety gate.

## Install
Activate the project environment and install the canonical dependencies from `backend/`:
`python -m pip install -r requirements-rag.txt`

Set `MODEL_API_KEY`, `AI_MODEL`, and `AI_BASE_URL` only in your private local environment or hosting secret store. Never put the key in source control, frontend JavaScript, or firmware.

## Build index and optional live smoke tests
`python ingest_knowledge.py`

The following scripts make live requests to Gemini and are not offline tests:
`python muse_test.py`
`python ai_rag_example.py`

Chroma's embedding model may download during index creation. The index is stored under `data/chroma_db/`; Markdown files in `knowledge/` remain the source of truth. Render must run `python backend/ingest_knowledge.py` during the build.

Before deploying, confirm the seed packet's exact cultivar/species. Numeric environmental targets and moisture thresholds are intentionally not invented; calibrate them for your lamp, substrate, sensor and box. AI recommendations are advisory until deterministic backend safety checks and human review are in place.

See `knowledge/09_sources_and_evidence.md` for references and limitations.
