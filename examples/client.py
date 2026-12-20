"""Optional example. Install the openai client in your own Python environment."""
import subprocess
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8765/v1",
    api_key=subprocess.check_output(["gemini-gateway", "token"], text=True).strip(),
    max_retries=0,
    timeout=360,
)
print([model.id for model in client.models.list()])
answer = client.chat.completions.create(
    model="neon-medium",
    messages=[{"role": "user", "content": "What is 16 times 7? Reply with the number."}],
)
print(answer.choices[0].message.content)
