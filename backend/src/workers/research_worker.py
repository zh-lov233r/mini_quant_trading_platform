"""Independent durable research controller and existing trial queue producer."""
import asyncio
from datetime import UTC,datetime
import logging
import signal
from sqlalchemy import text
from src.core.db import engine,SessionLocal
from src.models.tables import ResearchWorkerHeartbeat
from src.research.controller import tick
from src.services.research_experiment_service import ResearchExperimentWorker


async def run():
    stop=asyncio.Event();loop=asyncio.get_running_loop()
    for sig in (signal.SIGINT,signal.SIGTERM):loop.add_signal_handler(sig,stop.set)
    # Only the owner may recover trials. Keep the session lock for the full process lifetime.
    with engine.connect() as ownership:
        if not ownership.scalar(text("SELECT pg_try_advisory_lock(761840392)")):
            raise RuntimeError("A research worker already owns this database")
        worker=ResearchExperimentWorker()
        try:
            await worker.start()
            while not stop.is_set():
                try:
                    with SessionLocal() as db:
                        tick(db)
                        db.merge(ResearchWorkerHeartbeat(id=1,updated_at=datetime.now(UTC),snapshot=worker.status_snapshot(enabled=True)))
                        db.commit()
                except Exception:
                    logging.exception("Research controller iteration failed")
                try:await asyncio.wait_for(stop.wait(),timeout=2)
                except TimeoutError:pass
        finally:
            await worker.stop()
            with SessionLocal() as db:
                db.merge(ResearchWorkerHeartbeat(id=1,updated_at=datetime.now(UTC),snapshot={**worker.status_snapshot(enabled=False),"state":"disabled"}))
                db.commit()
            ownership.execute(text("SELECT pg_advisory_unlock(761840392)"))


if __name__=="__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
