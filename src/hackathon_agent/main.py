from fastapi import FastAPI
from pydantic import BaseModel

from hackathon_agent.graph import app as graph_app


app = FastAPI()


class ChatRequest(BaseModel):
    message: str


@app.get("/")
def health():
    return {"status": "ok"}


@app.post("/chat")
def chat(request: ChatRequest):
    result = graph_app.invoke({
        "message": request.message,
        "response": None,
    })

    return {
        "response": result["response"]
    }