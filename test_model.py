import json
import os
import urllib.error
import urllib.request

MODEL = "openai/gpt-oss-120b"  # change this to the model name your code uses
key = os.getenv("GROQ_API_KEY")
url = "https://api.groq.com/openai/v1/chat/completions"
body = json.dumps({"model": MODEL, "messages": [{"role": "user", "content": "hi"}]}).encode()
req = urllib.request.Request(
    url,
    data=body,
    headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
        "User-Agent": "curl/8.0",
    },
)

try:
    print(urllib.request.urlopen(req).status)
except urllib.error.HTTPError as e:
    print(e.code, e.read().decode()[:400])
except Exception as e:
    print("network error:", e)
