import pytest

from crate_server.catalog import Catalogs


@pytest.fixture(autouse=True)
def no_real_catalogues(monkeypatch):
    """Tests never reach Deezer, Apple Music or Discogs unless they bring their own fakes."""
    monkeypatch.setattr(Catalogs, "default", classmethod(lambda cls, *a, **k: cls([])))
