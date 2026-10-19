"""Minimal local ChromaDB retrieval over Markdown knowledge files."""
import os
from pathlib import Path
import chromadb
from dotenv import load_dotenv

load_dotenv()
BASE_DIR = Path(__file__).resolve().parent
KNOWLEDGE_DIR = BASE_DIR / os.getenv("KNOWLEDGE_DIR", "knowledge")
CHROMA_PATH = BASE_DIR / os.getenv("CHROMA_PATH", "data/chroma_db")
COLLECTION_NAME = "red_amaranthus_knowledge"

def chunks(text, max_chars=1800, overlap=250):
    paragraphs = [p.strip() for p in text.replace("\\r\\n", "\\n").split("\\n\\n") if p.strip()]
    out, current = [], ""
    for para in paragraphs:
        if len(para) > max_chars:
            if current:
                out.append(current); current = ""
            start = 0
            while start < len(para):
                end = min(len(para), start + max_chars)
                out.append(para[start:end])
                if end == len(para): break
                start = max(0, end - overlap)
            continue
        candidate = f"{current}\\n\\n{para}" if current else para
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current: out.append(current)
            current = (current[-overlap:] + "\\n\\n" + para).strip() if current else para
    if current: out.append(current)
    return out

def build_index():
    if not KNOWLEDGE_DIR.exists():
        raise FileNotFoundError(f"Knowledge folder not found: {KNOWLEDGE_DIR}")
    client = chromadb.PersistentClient(path=str(CHROMA_PATH))
    collection = client.get_or_create_collection(COLLECTION_NAME, metadata={"hnsw:space": "cosine"})
    existing = collection.get()
    if existing.get("ids"): collection.delete(ids=existing["ids"])
    ids, docs, metas = [], [], []
    for path in sorted(KNOWLEDGE_DIR.glob("*.md")):
        for i, chunk in enumerate(chunks(path.read_text(encoding="utf-8"))):
            ids.append(f"{path.stem}-{i:04d}")
            docs.append(chunk)
            metas.append({"source_file": path.name, "chunk_index": i, "title": path.stem.replace("_", " ")})
    if not docs: raise ValueError(f"No Markdown documents found in {KNOWLEDGE_DIR}")
    for start in range(0, len(docs), 100):
        collection.add(ids=ids[start:start+100], documents=docs[start:start+100], metadatas=metas[start:start+100])
    return len(docs)

def retrieve(query, top_k=4):
    if not query.strip(): return []
    client = chromadb.PersistentClient(path=str(CHROMA_PATH))
    collection = client.get_or_create_collection(COLLECTION_NAME, metadata={"hnsw:space": "cosine"})
    if collection.count() == 0: raise RuntimeError("RAG index is empty. Run python ingest_knowledge.py")
    result = collection.query(query_texts=[query], n_results=max(1, min(int(top_k), collection.count())), include=["documents", "metadatas", "distances"])
    docs = result.get("documents", [[]])[0]
    metas = result.get("metadatas", [[]])[0]
    distances = result.get("distances", [[]])[0]
    return [{"text": d, "source_file": (m or {}).get("source_file", "unknown"), "distance": float(dist) if dist is not None else None}
            for d, m, dist in zip(docs, metas, distances)]
