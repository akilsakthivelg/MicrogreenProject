# Red Amaranthus Muse Spark RAG starter kit

This is a conservative starter, not a validated crop-control recipe. It includes a sourced knowledge base, local ChromaDB retrieval, a Muse API smoke test, and a read-only RAG example. It does not send MQTT commands or control hardware.

## Install
Copy this folder's contents into `B:\MicrogreenSystem\backend` without overwriting your working app files. Activate your existing venv and run:
`python -m pip install -r requirements-rag.txt`

Copy `.env.example` to `.env` and add your key locally:
`MODEL_API_KEY=your_key_here`
`AI_MODEL=muse-spark-1.3`
`META_BASE_URL=https://api.meta.ai/v1`

Keep `.env` private and add it to `.gitignore`. Never put the API key in frontend JS or ESP32 firmware.

## Build index and test
`python ingest_knowledge.py`
`python muse_test.py`
`python ai_rag_example.py`

Chroma's default embedding model may download on first use. The index is stored under `data/chroma_db/`; Markdown files in `knowledge/` remain the source of truth.

Before deploying, confirm the seed packet's exact cultivar/species. Numeric environmental targets and moisture thresholds are intentionally not invented; calibrate them for your lamp, substrate, sensor and box. AI recommendations are advisory until deterministic backend safety checks and human review are in place.

See `knowledge/09_sources_and_evidence.md` for references and limitations.
