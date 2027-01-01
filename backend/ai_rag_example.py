"""Standalone text RAG + Muse example. Read-only; does not control hardware."""
import os, json
from dotenv import load_dotenv
from openai import OpenAI
from rag_engine import retrieve
load_dotenv()

def analyse_microgreens(sensor_data, crop_stage, question="Assess current growing conditions."):
    key = os.getenv("MODEL_API_KEY")
    if not key or key == "put_your_Meta_Model_API_key_here":
        raise RuntimeError("Set MODEL_API_KEY in backend/.env first.")
    query = f"Red amaranthus microgreens. Stage: {crop_stage}. Question: {question}. Sensors: {json.dumps(sensor_data)}"
    passages = retrieve(query, top_k=int(os.getenv("RAG_TOP_K", "4")))
    context = "\n\n".join(f"[Source: {p['source_file']}]\n{p['text']}" for p in passages)
    base_url = os.getenv(
        "AI_BASE_URL",
        os.getenv("META_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
    )
    client = OpenAI(api_key=key, base_url=base_url)
    response = client.chat.completions.create(
        model=os.getenv("AI_MODEL", "gemini-3.8-flash"),
        messages=[
            {"role":"system","content":(
                "You are a cautious red-amaranthus microgreen assistant. Ground advice in supplied passages; "
                "separate facts from hypotheses. If evidence is missing, say so. Moisture is raw sensor data "
                "unless calibration is provided. Do not diagnose pathogens or certify food safety from a photo. "
                "You are advisory only: do not issue hardware commands or claim any device was operated. "
                "Structure: observations, interpretation, evidence/source files, checks, uncertainty."
            )},
            {"role":"user","content":(
                f"Crop: red amaranthus microgreens\nStage: {crop_stage}\n"
                f"Sensor JSON: {json.dumps(sensor_data)}\nQuestion: {question}\n\n"
                f"Retrieved knowledge:\n{context}"
            )}
        ],
        max_tokens=700,
    )
    answer = response.choices[0].message.content or ""
    sources = ", ".join(sorted({p["source_file"] for p in passages}))
    return f"{answer}\n\nRetrieved source files: {sources or 'none'}"

if __name__ == "__main__":
    example = {"temperature": 28.0, "humidity": 75.0, "moisture": 0.0}
    print(analyse_microgreens(example, "LIGHT_GROWTH", "What should I inspect next? Do not propose automatic hardware control."))
