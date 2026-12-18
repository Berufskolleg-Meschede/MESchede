import os
from datetime import timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.db import get_session
from app.models.storage import (
    Storage,
    StorageBase,
    StorageRead,
)
from app.models.article import Article
from app.services.storage_outbox import (
    backlog_from_row,
    get_outbox_dispatch_status,
    outbox_backlog_statement,
)
from app.services.plc_storage_events import get_plc_storage_watch_status
from app.workers.storage_consumer import get_storage_consumer_status

router = APIRouter(
    prefix="/storage",
    tags=["storage"]
)


async def _require_article(session: AsyncSession, article_id: int) -> None:
    """Weist Lagerbestände für unbekannte Artikel mit 404 statt mit einem Datenbankfehler ab."""
    article = await session.get(Article, article_id)
    if article is None:
        raise HTTPException(
            status_code=404,
            detail=f"Der Artikel {article_id} ist im MES nicht vorhanden. Bitte zuerst den Artikel anlegen."
        )


async def _commit_storage(session: AsyncSession, storage: Storage) -> None:
    """Speichert einen Lagerbestand und meldet einen doppelten Artikelbestand als Konflikt."""
    session.add(storage)
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                f"Für den Artikel {storage.article_id} existiert bereits ein Lagerbestand. "
                "Bitte den vorhandenen Eintrag ändern."
            )
        ) from error
    await session.refresh(storage)


@router.get("/status")
async def get_storage_status(session: AsyncSession = Depends(get_session)):
    """Zustand von RabbitMQ-Eingang (Consumer) und -Ausgang (Outbox)."""
    inbound = get_storage_consumer_status()
    outbound = get_outbox_dispatch_status()
    try:
        row = (await session.execute(outbox_backlog_statement())).one()
        outbound.update(backlog_from_row(row))
    except Exception:
        outbound.update(pending_count=None, oldest_pending_at=None)
    # Die flachen Felder bleiben für das bestehende Frontend erhalten.
    status = dict(inbound)
    status["stale_after_seconds"] = int(os.getenv("STORAGE_STALE_AFTER_SECONDS", "3600"))
    status["inbound"] = inbound
    status["outbound"] = outbound
    status["plc_storage"] = get_plc_storage_watch_status()
    return status


@router.get("/", response_model=list[StorageRead])
async def list_storage(
    session: AsyncSession = Depends(get_session)
):
    result = await session.exec(
        select(Article, Storage).outerjoin(Storage, Storage.article_id == Article.id)
    )
    rows = result.all()
    return [
        StorageRead(
            id=storage.id if storage else None,
            article_id=article.id,
            quantity=storage.quantity if storage else None,
            updated_at=(
                storage.updated_at.replace(tzinfo=timezone.utc)
                if storage and storage.updated_at and storage.updated_at.tzinfo is None
                else storage.updated_at if storage else None
            ),
            article=article,
        )
        for article, storage in rows
    ]


@router.get("/{item_id}", response_model=Storage)
async def get_storage(
    item_id: int,
    session: AsyncSession = Depends(get_session)
):
    storage = await session.get(
        Storage,
        item_id
    )

    if not storage:
        raise HTTPException(
            status_code=404,
            detail="Storage item not found"
        )

    return storage


@router.post("/", response_model=Storage)
async def post_storage(
    storage: StorageBase,
    session: AsyncSession = Depends(get_session)
):
    await _require_article(session, storage.article_id)
    db_storage = Storage(
        **storage.model_dump()
    )

    await _commit_storage(session, db_storage)

    return db_storage


@router.patch("/{item_id}", response_model=Storage)
async def patch_storage(
    item_id: int,
    updated_data: StorageBase,
    session: AsyncSession = Depends(get_session)
):
    storage = await session.get(
        Storage,
        item_id
    )

    if not storage:
        raise HTTPException(
            status_code=404,
            detail="Storage item not found"
        )

    await _require_article(session, updated_data.article_id)
    update_data = updated_data.model_dump(
        exclude_unset=True
    )

    for key, value in update_data.items():
        setattr(storage, key, value)

    await _commit_storage(session, storage)

    return storage


@router.patch("/{item_id}/{amount}",
              response_model=Storage)
async def add_storage_amount(
    item_id: int,
    amount: int,
    session: AsyncSession = Depends(get_session)
):
    storage = await session.get(
        Storage,
        item_id
    )

    if not storage:
        raise HTTPException(
            status_code=404,
            detail="Storage item not found"
        )

    storage.quantity += amount

    if storage.quantity < 0:
        raise HTTPException(
            status_code=400,
            detail="Quantity cannot be negative"
        )

    session.add(storage)

    await session.commit()
    await session.refresh(storage)

    return storage
