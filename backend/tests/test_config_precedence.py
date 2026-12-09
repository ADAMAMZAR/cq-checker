from app.config import Settings


def test_env_file_wins_over_os_environment(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=key-from-dotenv\n", encoding="utf-8")
    monkeypatch.setenv("GEMINI_API_KEY", "key-from-shell")
    assert Settings(_env_file=env_file).gemini_api_key == "key-from-dotenv"


def test_os_environment_applies_when_there_is_no_env_file_entry(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("ENVIRONMENT=test\n", encoding="utf-8")
    monkeypatch.setenv("GEMINI_API_KEY", "key-from-deploy")
    assert Settings(_env_file=env_file).gemini_api_key == "key-from-deploy"
