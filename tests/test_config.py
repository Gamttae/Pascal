"""TDD for engine.config: .env loading and explicit-arg override."""
import os

from engine.config import Settings, load_dotenv


def test_load_dotenv_reads_file_without_overriding_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        "# comment\nREVIEW_BASE_URL=https://example.invalid/v1\nREVIEW_MODEL=from-dotenv\n"
    )
    monkeypatch.setenv("REVIEW_MODEL", "from-real-env")
    load_dotenv()
    assert os.environ["REVIEW_BASE_URL"] == "https://example.invalid/v1"
    assert os.environ["REVIEW_MODEL"] == "from-real-env"  # real env wins


def test_load_dotenv_missing_file_is_noop(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("REVIEW_BASE_URL", raising=False)
    load_dotenv()
    assert "REVIEW_BASE_URL" not in os.environ


def test_settings_defaults_and_override(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for var in ("REVIEW_BASE_URL", "REVIEW_API_KEY", "REVIEW_MODEL",
                "REVIEW_MIN_CONFIDENCE", "REVIEW_ALLOW_NITS"):
        monkeypatch.delenv(var, raising=False)
    s = Settings.from_env()
    assert s.base_url == "https://openrouter.ai/api/v1"
    assert s.model == "z-ai/glm-5.3-flash"
    assert s.min_confidence == 0.7
    assert s.allow_nits is False
    s2 = Settings.from_env(model="m", min_confidence=0.9, allow_nits=True)
    assert (s2.model, s2.min_confidence, s2.allow_nits) == ("m", 0.9, True)
