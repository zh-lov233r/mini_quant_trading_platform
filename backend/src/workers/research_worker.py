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


def controller_iteration():
    # This transaction can perform a long input preflight; keep its Session in its own thread.
    try:
        with SessionLocal() as db:
            tick(db)
            db.commit()
    except Exception:
        logging.exception("Research controller iteration failed")


async def controller_loop(worker, stop):
    controller = None
    try:
        while not stop.is_set():
            if controller is None or controller.done():
                controller = asyncio.create_task(asyncio.to_thread(controller_iteration))
            try:
                with SessionLocal() as db:
                    db.merge(ResearchWorkerHeartbeat(id=1,updated_at=datetime.now(UTC),snapshot=worker.status_snapshot(enabled=True)))
                    db.commit()
            except Exception:
                logging.exception("Research worker heartbeat failed")
            try:await asyncio.wait_for(stop.wait(),timeout=2)
            except TimeoutError:pass
    finally:
        if controller is not None:
            await controller


async def run():
    stop=asyncio.Event();loop=asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows event loops
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    # Only the owner may recover trials. Keep the session lock for the full process lifetime.
    with engine.connect() as ownership:
        if not ownership.scalar(text("SELECT pg_try_advisory_lock(761840392)")):
            raise RuntimeError("A research worker already owns this database")
        worker=ResearchExperimentWorker()
        from src.research import portfolio_jobs, signal_jobs, batch_jobs
        with SessionLocal() as db:
            signal_jobs.recover(db); db.commit()
        batch_task = asyncio.create_task(batch_jobs.run(stop))
        signal_task = asyncio.create_task(signal_jobs.run(stop))
        portfolio_task = asyncio.create_task(portfolio_jobs.run(stop))
        try:
            await worker.start()
            await controller_loop(worker, stop)
        finally:
            stop.set()
            await asyncio.gather(signal_task, portfolio_task, batch_task)
            await worker.stop()
            with SessionLocal() as db:
                db.merge(ResearchWorkerHeartbeat(id=1,updated_at=datetime.now(UTC),snapshot={**worker.status_snapshot(enabled=False),"state":"disabled"}))
                db.commit()
            ownership.execute(text("SELECT pg_advisory_unlock(761840392)"))


if __name__=="__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
