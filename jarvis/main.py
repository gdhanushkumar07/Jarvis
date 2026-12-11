from fastapi import FastAPI

app = FastAPI(title="JARVIS")


@app.get("/health")
def health():
    return {"status": "ok", "phase": 0}
