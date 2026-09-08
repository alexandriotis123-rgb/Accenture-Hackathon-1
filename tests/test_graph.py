from hackathon_agent.graph import app


def test_graph_returns_response():
    result = app.invoke({
        "message": "Hello",
        "response": None,
    })

    assert "response" in result
    assert result["response"]