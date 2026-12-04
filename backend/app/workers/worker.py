"""Leases queued runs and documents from the database. Run as a thread in the API or as its own process:
    python -m app.workers.worker"""

import logging
import os
import signal
import socket
import threading
import time
from datetime import timedelta

from sqlalchemy import or_, select, update

from app.core.errors import DomainError
from app.database.base import now
from app.database.session import session_scope
from app.models import AgentRun, Message, SourceDocument
from app.orchestration.engine import ACTIVE, LEASE, Engine
from app.services import ingestion, runs

log = logging.getLogger(__name__)
MAX_RECOVERIES = 3


class Worker:
    def __init__(self, concurrency: int = 2):
        self.id = f"{socket.gethostname()[:40]}:{os.getpid()}:{os.urandom(3).hex()}"
        self.concurrency = concurrency
        self.stop_event = threading.Event()
        self._threads: list[threading.Thread] = []

    def run_forever(self, poll: float = 0.7) -> None:
        log.info("Worker %s started", self.id)
        while not self.stop_event.is_set():
            worked = False
            try:
                worked = self.process_document()
                self._threads = [t for t in self._threads if t.is_alive()]
                if len(self._threads) < self.concurrency and (run_id := self.claim_run()):
                    thread = threading.Thread(target=Engine(run_id, self.id).execute, daemon=True, name=f"run-{run_id[:8]}")
                    thread.start()
                    self._threads.append(thread)
                    worked = True
            except Exception:  # noqa: BLE001 - the worker must survive a database hiccup
                log.exception("Worker loop error")
                self.stop_event.wait(3)
            if not worked:
                self.stop_event.wait(poll)
        with session_scope() as db:
            runs.release_worker(db, self.id)
        log.info("Worker %s stopped", self.id)

    def claim_run(self) -> str | None:
        with session_scope() as db:
            run = db.scalar(select(AgentRun).where(
                AgentRun.status.in_(ACTIVE), or_(AgentRun.worker_id == "", AgentRun.lease_until.is_(None), AgentRun.lease_until < now())
            ).order_by(AgentRun.created_at).limit(1).with_for_update(skip_locked=True))
            if run is None:
                return None
            if run.worker_id:  # its worker died
                run.recoveries += 1
                if run.recoveries > MAX_RECOVERIES:
                    run.status, run.finished_at = "failed", now()
                    run.error = {"code": "recovery_limit", "message": "The run was interrupted too many times."}
                    db.add(Message(conversation_id=run.conversation_id, role="assistant", run_id=run.id, payload={"error": run.error},
                                   content="I could not complete this. The run was interrupted too many times. You can retry it."))
                    return None
            run.worker_id, run.lease_until = self.id, now() + LEASE
            return run.id

    def process_document(self) -> bool:
        with session_scope() as db:
            doc = db.scalar(select(SourceDocument).where(or_(
                SourceDocument.status == "queued", (SourceDocument.status == "processing") & (SourceDocument.lease_until < now())
            )).order_by(SourceDocument.created_at).limit(1).with_for_update(skip_locked=True))
            if doc is None:
                return False
            doc_id = doc.id
            doc.attempts += 1
            if doc.attempts > 3:
                doc.status, doc.error = "failed", "Reading this file stopped the worker three times. It may be damaged."
                return True
            doc.status, doc.lease_until = "processing", now() + timedelta(minutes=10)
        try:
            chunks, meta, warnings = ingestion.read_document(doc)
            with session_scope() as db:
                current = db.get(SourceDocument, doc_id)
                if current is not None:  # deleted while it was being read
                    ingestion.store_chunks(db, current, chunks, meta, warnings)
        except Exception as exc:  # noqa: BLE001 - parsers raise many types; all mean "could not read this file"
            message = exc.message if isinstance(exc, DomainError) else f"The file could not be read ({type(exc).__name__}). It may be damaged."
            if not isinstance(exc, DomainError):
                log.warning("Document %s failed", doc_id, exc_info=True)
            with session_scope() as db:
                db.execute(update(SourceDocument).where(SourceDocument.id == doc_id).values(status="failed", error=message))
        return True


def main() -> None:
    from app.core.logging import configure_logging

    configure_logging()
    worker = Worker()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: worker.stop_event.set())
    time.sleep(0.1)
    worker.run_forever()


if __name__ == "__main__":
    main()
