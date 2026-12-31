"""Reading new and changed product pictures, automatically (D-109). Off unless PICTURE_SEARCH_ENABLED is on.

One round: for every project with a connected Shopify store, list its pictures, forget the ones that are gone, and have the
AI describe the ones it has not seen. A round runs shortly after the backend starts and then every few minutes; there is no
button. It is safe to stop at any moment: each picture is saved on its own, and the next round carries on.

The AI's quota is shared with the chat, so there is a daily limit, a pause between pictures, and the round gives up after
several AI failures in a row. No database connection is held while the store, the picture server or the AI is waited for.
"""

import itertools
import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError

from app import rls
from app.ai.factory import get_ai_service
from app.ai.types import AIConfigError, AIServiceError
from app.commerce.adapter import CommerceError
from app.commerce.factory import get_commerce_adapter
from app.commerce.shopify.adapter import ShopifyCommerceAdapter
from app.commerce.shopify.mapping import StorePicture
from app.config import settings
from app.db import SessionLocal
from app.knowledge.embeddings import get_embedding_service
from app.models import Project, ProductPicture
from app.pictures.describe import Description, describe
from app.pictures.fetch import PictureUnavailable, PictureUnusable, fetch_picture

logger = logging.getLogger(__name__)

_FIRST_ROUND_AFTER_SECONDS = 30
_MAX_AI_FAILURES_IN_A_ROW = 3
_EMBED_BATCH = 50
# A picture the AI could not read is tried again after this long.
_RETRY_UNREADABLE = timedelta(hours=24)


@dataclass
class ScanReport:
    read: int = 0
    unreadable: int = 0
    removed: int = 0
    failed: int = 0
    stopped: str | None = None  # why the round ended early


def embedding_text(description: str, main_colours: list[str], accent_colours: list[str]) -> str:
    return f"{description} Main colours: {', '.join(main_colours)}. Accent colours: {', '.join(accent_colours)}."


class PictureScanner:
    """The parts a round needs can be replaced, which is how the tests run it without a store or an AI."""

    def __init__(
        self,
        *,
        session_factory=SessionLocal,
        adapter_resolver: Callable = get_commerce_adapter,
        ai_factory: Callable = get_ai_service,
        embedding_factory: Callable = get_embedding_service,
        fetch: Callable[[str], str] = fetch_picture,
        stop: threading.Event | None = None,
    ) -> None:
        self._sessions = session_factory
        self._adapter = adapter_resolver
        self._ai = ai_factory
        self._embeddings = embedding_factory
        self._fetch = fetch
        self.stop = stop or threading.Event()

    def run_round(self) -> ScanReport:
        report = ScanReport()
        with self._sessions() as db:
            project_ids = list(db.scalars(text("SELECT app_projects_with_store()")))

        waiting: list[list[tuple[uuid.UUID, StorePicture]]] = []
        for project_id in project_ids:
            if self.stop.is_set():
                return report
            try:
                waiting.append(self._sync(project_id, report))
            except CommerceError as error:  # this store is not answering: leave what is saved as it is
                logger.warning("picture scan: could not read the store (project=%s, %s)", project_id, type(error).__name__)

        budget = settings.picture_scan_daily_limit - self._read_today(project_ids)
        # One picture from each store in turn, so a large store cannot keep the others waiting for days.
        queue = [item for turn in itertools.zip_longest(*waiting) for item in turn if item is not None]
        try:
            self._read(queue, budget, report)
            self._embed_missing(project_ids)
        except AIConfigError as error:
            logger.error("picture scan: the AI is not set up (%s)", error)
            report.stopped = "ai_not_set_up"
        except AIServiceError as error:
            logger.warning("picture scan: the AI is not answering (%s)", type(error).__name__)
            report.stopped = report.stopped or "ai_unavailable"
        logger.info(
            "picture scan done: stores=%d read=%d unreadable=%d removed=%d failed=%d stopped=%s",
            len(project_ids), report.read, report.unreadable, report.removed, report.failed, report.stopped or "-",
        )
        return report

    def _sync(self, project_id: uuid.UUID, report: ScanReport) -> list[tuple[uuid.UUID, StorePicture]]:
        """Forget pictures the store no longer shows; return the ones still to be read."""
        with rls.project_session(project_id, self._sessions) as db:
            status = db.scalar(select(Project.status).where(Project.id == project_id))
        if status != "active":
            return []
        adapter = self._adapter(project_id)
        if not isinstance(adapter, ShopifyCommerceAdapter):
            return []  # other platforms are not read yet
        listing = adapter.list_pictures()
        current = {(p.product_id, p.image_url): p for p in listing.pictures}
        retry_before = datetime.now(timezone.utc) - _RETRY_UNREADABLE
        with rls.project_session(project_id, self._sessions) as db:
            rows = db.scalars(select(ProductPicture).where(ProductPicture.project_id == project_id)).all()
            known: set[tuple[str, str]] = set()
            for row in rows:
                key = (row.product_id, row.image_url)
                gone = key not in current and (listing.complete or row.product_id in listing.product_ids)
                if gone or (not row.description and row.scanned_at < retry_before):
                    db.delete(row)
                    report.removed += 1 if gone else 0
                    continue
                known.add(key)
                if key in current and row.design != current[key].design:
                    row.design = current[key].design
            db.commit()
        return [(project_id, picture) for key, picture in current.items() if key not in known]

    def _read_today(self, project_ids: list[uuid.UUID]) -> int:
        since = datetime.now(timezone.utc) - timedelta(hours=24)
        total = 0
        for project_id in project_ids:
            with rls.project_session(project_id, self._sessions) as db:
                total += db.scalar(
                    select(func.count()).select_from(ProductPicture)
                    .where(ProductPicture.project_id == project_id, ProductPicture.scanned_at >= since)
                ) or 0
        return total

    def _read(self, queue: list[tuple[uuid.UUID, StorePicture]], budget: int, report: ScanReport) -> None:
        if not queue:
            return
        if budget <= 0:
            report.stopped = "daily_limit"
            return
        ai, embeddings = self._ai(), self._embeddings()
        failures = 0
        for position, (project_id, picture) in enumerate(queue):
            if budget <= 0:
                report.stopped = "daily_limit"
                return
            if position and self.stop.wait(settings.picture_scan_pause_seconds):
                return
            try:
                data = self._fetch(picture.image_url)
            except PictureUnavailable:
                report.failed += 1
                continue
            except PictureUnusable:
                self._save(project_id, picture, None, None, embeddings.model)
                report.unreadable += 1
                budget -= 1
                continue
            try:
                found, _usage = describe(ai, data, picture.title)
            except AIConfigError:
                raise
            except AIServiceError as error:
                report.failed += 1
                failures += 1
                logger.warning("picture scan: the AI failed on a picture (%s)", type(error).__name__)
                if failures >= _MAX_AI_FAILURES_IN_A_ROW:
                    report.stopped = "ai_unavailable"
                    return
                continue
            failures = 0
            vector = None
            if found is not None:
                try:
                    vector = embeddings.embed_documents([embedding_text(found.text, found.main_colours, found.accent_colours)])[0]
                except AIConfigError:
                    raise
                except AIServiceError:
                    vector = None  # saved without; added later by _embed_missing
            self._save(project_id, picture, found, vector, embeddings.model)
            budget -= 1
            if found is None:
                report.unreadable += 1
            else:
                report.read += 1

    def _save(
        self, project_id: uuid.UUID, picture: StorePicture, found: Description | None, vector: list[float] | None, model: str
    ) -> None:
        row = ProductPicture(
            project_id=project_id,
            product_id=picture.product_id,
            image_url=picture.image_url,
            design=picture.design,
            description=found.text if found else "",
            main_colours=found.main_colours if found else [],
            accent_colours=found.accent_colours if found else [],
            embedding=vector,
            embedding_model=model if vector is not None else None,
        )
        with rls.project_session(project_id, self._sessions) as db:
            db.add(row)
            try:
                db.commit()
            except IntegrityError:  # saved by another round meanwhile, or the project was just deleted
                db.rollback()

    def _embed_missing(self, project_ids: list[uuid.UUID]) -> None:
        """Descriptions saved without numbers for searching by meaning, or with another model's."""
        embeddings = None
        for project_id in project_ids:
            embeddings = embeddings or self._embeddings()
            with rls.project_session(project_id, self._sessions) as db:
                rows = db.execute(
                    select(ProductPicture.id, ProductPicture.description, ProductPicture.main_colours, ProductPicture.accent_colours)
                    .where(
                        ProductPicture.project_id == project_id,
                        ProductPicture.description != "",
                        or_(ProductPicture.embedding_model.is_(None), ProductPicture.embedding_model != embeddings.model),
                    )
                    .limit(_EMBED_BATCH)
                ).all()
            if not rows:
                continue
            vectors = embeddings.embed_documents([embedding_text(r.description, r.main_colours, r.accent_colours) for r in rows])
            with rls.project_session(project_id, self._sessions) as db:
                for found, vector in zip(rows, vectors):
                    row = db.get(ProductPicture, found.id)
                    if row is not None:
                        row.embedding, row.embedding_model = vector, embeddings.model
                db.commit()


def _run_forever(scanner: PictureScanner) -> None:
    if scanner.stop.wait(_FIRST_ROUND_AFTER_SECONDS):
        return
    while True:
        try:
            scanner.run_round()
        except Exception:  # noqa: BLE001 - one bad round must not end the automatic scan
            logger.exception("picture scan: a round failed")
        if scanner.stop.wait(settings.picture_scan_interval_minutes * 60):
            return


def start_automatic_scan() -> Callable[[], None]:
    """Start the background scan; returns the function that stops it."""
    scanner = PictureScanner()
    thread = threading.Thread(target=_run_forever, args=(scanner,), name="picture-scan", daemon=True)
    thread.start()
    logger.info("picture search is on: product pictures are read automatically")

    def stop() -> None:
        scanner.stop.set()
        thread.join(timeout=2)

    return stop
