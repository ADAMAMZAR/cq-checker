import sys
import os
import pytest

# Ensure backend root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Ensure sys.modules compatibility overlays are loaded first
sys.modules['google._upb._message'] = None
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"

from app.config import settings

# Tests must never reach the services named in backend/.env (the live database and the paid API key).
# Database tests run only against TEST_DATABASE_URL; without it the address below refuses connections.
settings.neon_database_url = os.environ.get("TEST_DATABASE_URL") or "postgresql+asyncpg://test:test@127.0.0.1:1/test"
settings.gemini_api_key = ""
settings.ariba_client_id = settings.ariba_client_secret = settings.ariba_api_key = ""
# An empty secret turns the internal-secret check off for the API tests.
settings.internal_api_secret = ""


@pytest.fixture(autouse=True)
def empty_in_process_caches():
    from app.services import embeddings
    from app.services.rag import rerank

    embeddings.clear_query_cache()
    rerank.clear_cache()
    yield


@pytest.fixture(autouse=True)
def disable_supabase_for_tests():
    """
    Force supabase credentials to be empty during unit tests,
    so the app never attempts live Supabase REST requests.
    """
    original_sb_url = settings.supabase_url
    original_sb_key = settings.supabase_key

    settings.supabase_url = ""
    settings.supabase_key = ""
    yield
    settings.supabase_url = original_sb_url
    settings.supabase_key = original_sb_key
