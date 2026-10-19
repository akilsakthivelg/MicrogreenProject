import os
from dotenv import load_dotenv
from openai import OpenAI
load_dotenv()
key = os.getenv("MODEL_API_KEY")
if not key or key == "put_your_Meta_Model_API_key_here":
    raise SystemExit("Set MODEL_API_KEY in backend/.env first.")
client = OpenAI(api_key=key, base_url=os.getenv("META_BASE_URL", "https://api.meta.ai/v1"))
response = client.chat.completions.create(
    model=os.getenv("AI_MODEL", "muse-spark-1.3"),
    messages=[{"role":"user","content":"Reply with exactly: Muse API connection successful."}],
    max_tokens=40,
)
print(response.choices[0].message.content)
