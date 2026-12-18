"""HTTP-Vertrag der Lagerbestands-Route für unbekannte Artikel und doppelte Bestände."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.db.db import get_session
from app.models.article import Article
from app.models.storage import Storage
from app.routers.storage_router import router


class FakeSession:
    """Bildet nur die von der Route genutzten Sitzungsaufrufe ohne Datenbank nach."""

    def __init__(self, articles=(), storages=(), duplicate_on_commit=False):
        """Hält vorhandene Artikel und Lagerbestände nach Primärschlüssel."""
        self.rows = {(Article, article.id): article for article in articles}
        self.rows.update({(Storage, storage.id): storage for storage in storages})
        self.duplicate_on_commit = duplicate_on_commit
        self.committed = False
        self.rolled_back = False

    async def get(self, model, key):
        """Liefert ein vorhandenes Objekt oder None wie AsyncSession.get."""
        return self.rows.get((model, key))

    def add(self, row):
        """Merkt sich das Objekt, ohne es zu speichern."""
        self.added = row

    async def commit(self):
        """Simuliert optional die Unique-Verletzung eines zweiten Artikelbestands."""
        if self.duplicate_on_commit:
            raise IntegrityError("INSERT", {}, Exception("storage_article_id_key"))
        self.committed = True

    async def rollback(self):
        """Merkt sich das Zurücksetzen nach einem Konflikt."""
        self.rolled_back = True

    async def refresh(self, row):
        """Vergibt beim ersten Speichern eine ID."""
        if row.id is None:
            row.id = 1


def client_for(session):
    """Erzeugt einen Client mit der übergebenen Fake-Sitzung."""
    application = FastAPI()
    application.include_router(router)

    async def override():
        yield session

    application.dependency_overrides[get_session] = override
    return TestClient(application)


def article(article_id=1):
    """Erzeugt einen vorhandenen MES-Artikel."""
    return Article(id=article_id, name="Salzstreuer", description="", price=4.99)


def test_post_storage_for_unknown_article_returns_404():
    session = FakeSession()

    response = client_for(session).post("/storage/", json={"article_id": 1, "quantity": 120})

    assert response.status_code == 404
    assert "Artikel 1" in response.json()["detail"]
    assert not session.committed


def test_post_storage_for_known_article_is_saved():
    session = FakeSession(articles=[article()])

    response = client_for(session).post("/storage/", json={"article_id": 1, "quantity": 120})

    assert response.status_code == 200
    assert response.json()["quantity"] == 120
    assert session.committed


def test_post_second_storage_for_same_article_returns_409():
    session = FakeSession(articles=[article()], duplicate_on_commit=True)

    response = client_for(session).post("/storage/", json={"article_id": 1, "quantity": 5})

    assert response.status_code == 409
    assert session.rolled_back


def test_patch_storage_to_unknown_article_returns_404():
    existing = Storage(id=7, article_id=1, quantity=3)
    session = FakeSession(articles=[article()], storages=[existing])

    response = client_for(session).patch("/storage/7", json={"article_id": 2, "quantity": 3})

    assert response.status_code == 404
    assert existing.article_id == 1
    assert not session.committed
