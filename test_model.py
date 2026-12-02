import os, json, urllib.request, urllib.error
MODEL = "gemini-3.5-flash-lite"  # change this to the model name your code uses
key = os.getenv("GEMINI_API_KEY")
url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent?key={key}"
body = json.dumps({"contents": [{"parts": [{"text": "hi"}]}]}).encode()
req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})

try:
    print(urllib.request.urlopen(req).status)
except urllib.error.HTTPError as e:
    print(e.code, e.read().decode()[:400])
except Exception as e:
    print("network error:", e)