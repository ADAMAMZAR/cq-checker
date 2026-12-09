import os
import pytest

# Ensure backend root is in sys.path
import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Force pure Python protobuf before importing config
sys.modules['google._upb._message'] = None
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"


class TestSettingsDefaults:
    """Verify Settings loads with empty/missing env vars (dev defaults)."""

    def _fresh_settings(self, monkeypatch):
        """Create a Settings instance that reads ONLY from env vars, not .env file."""
        for key in [
            "NEON_DATABASE_URL", "GEMINI_API_KEY", "MINIMAX_API_KEY",
            "UPLOAD_DIR",
            "SUPABASE_URL", "SUPABASE_KEY",
        ]:
            monkeypatch.delenv(key, raising=False)
        from app.config import Settings
        from pydantic_settings import SettingsConfigDict

        class TestSettings(Settings):
            model_config = SettingsConfigDict(
                env_file=None,  # Skip .env file — read only from env vars
                env_file_encoding="utf-8",
                extra="ignore",
            )

        return TestSettings()

    def test_neon_database_url_default(self, monkeypatch):
        s = self._fresh_settings(monkeypatch)
        assert s.neon_database_url == ""

    def test_ai_keys_default_empty(self, monkeypatch):
        s = self._fresh_settings(monkeypatch)
        assert s.gemini_api_key == ""
        assert s.minimax_api_key == ""
        assert s.gemini_chat_model == "gemini-3.5-flash-lite"

    def test_deprecated_fields_present(self, monkeypatch):
        """Deprecated Supabase fields still exist for migration."""
        s = self._fresh_settings(monkeypatch)
        assert hasattr(s, "supabase_url")
        assert hasattr(s, "supabase_key")

    def test_upload_dir_default(self, monkeypatch):
        s = self._fresh_settings(monkeypatch)
        assert s.upload_dir == "uploads"


class TestSettingsFromEnv:
    """Verify Settings reads values from environment variables."""

    def test_neon_database_url_from_env(self, monkeypatch):
        monkeypatch.setenv("NEON_DATABASE_URL", "postgresql+asyncpg://user:pass@host:5432/db")
        from app.config import Settings
        s = Settings(_env_file=None)  # ignore backend/.env, which wins over the environment
        assert s.neon_database_url == "postgresql+asyncpg://user:pass@host:5432/db"

    def test_ai_keys_from_env(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-123")
        monkeypatch.setenv("MINIMAX_API_KEY", "minimax-456")
        monkeypatch.setenv("GEMINI_CHAT_MODEL", "gemini-3.5-flash-lite")
        from app.config import Settings
        s = Settings(_env_file=None)  # ignore backend/.env, which wins over the environment
        assert s.gemini_api_key == "gemini-123"
        assert s.minimax_api_key == "minimax-456"
        assert s.gemini_chat_model == "gemini-3.5-flash-lite"

    def test_upload_dir_from_env(self, monkeypatch):
        monkeypatch.setenv("UPLOAD_DIR", "/tmp/test-uploads")
        from app.config import Settings
        s = Settings(_env_file=None)  # ignore backend/.env, which wins over the environment
        assert s.upload_dir == "/tmp/test-uploads"
