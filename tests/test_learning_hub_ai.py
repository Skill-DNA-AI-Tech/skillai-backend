import os
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("MONGODB_URI", "mongodb://localhost:27017/test")
os.environ.setdefault("JWT_SECRET", "test-secret-key-for-learning-hub-tests-at-least-32-chars")

from fastapi.testclient import TestClient
from main import app
from auth_handler import get_current_user
from routes import admin_ops

client = TestClient(app)


def test_learning_assistant_uses_real_provider_context_and_response():
    app.dependency_overrides[get_current_user] = lambda: {
        "id": "65f1a2b3c4d5e6f7a8b9c0d1",
        "email": "learner@example.com",
        "role": "student",
    }
    provider_response = MagicMock(status_code=200)
    provider_response.text = ""
    provider_response.json.return_value = {
        "choices": [{"message": {"content": "Plain answer\n\nReal-world example: use a queue for bursty jobs."}}]
    }
    with patch.object(admin_ops, "get_authenticated_user_doc", AsyncMock(return_value={"_id": "student-1", "name": "Learner"})), \
         patch.object(admin_ops.profiles_collection, "find_one", AsyncMock(return_value={"activeSubject": "Python", "skillLevel": "beginner"})), \
         patch.object(admin_ops.career_twin_memories_collection, "find_one", AsyncMock(return_value=None)), \
         patch.object(admin_ops.settings, "groq_api_key", "test-key"), \
         patch("requests.post", return_value=provider_response) as provider:
        response = client.post(
            "/api/learning/chatbot/message",
            json={
                "message": "How does a queue help when many jobs arrive together?",
                "topic": "Python Programming & Automation",
                "domain": "Computer Science & Software Systems",
                "activeSubject": "Python",
            },
        )
    app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    assert response.json()["reply"].startswith("Plain answer")
    request_payload = provider.call_args.kwargs["json"]
    prompt = request_payload["messages"][1]["content"]
    assert request_payload["model"] == admin_ops.settings.groq_model
    assert "Python" in prompt
    assert "How does a queue help" in prompt
    assert "edge cases" in prompt
    assert "practice question" in prompt
