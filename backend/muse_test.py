import os
from dotenv import load_dotenv
from openai import OpenAI
load_dotenv()
key = os.getenv("MODEL_API_KEY")
if not key or key == "put_your_Meta_Model_API_key_here":
    raise SystemExit("Set MODEL_API_KEY in backend/.env first.")
base_url = os.getenv(
    "AI_BASE_URL",
    os.getenv("META_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
)
client = OpenAI(api_key=key, base_url=base_url)
response = client.chat.completions.create(
    model=os.getenv("AI_MODEL", "gemini-3.8-flash"),
    messages=[{"role":"user","content":"Reply with exactly: Gemini API connection successful."}],
    max_tokens=40,
)
print(response.choices[0].message.content)
