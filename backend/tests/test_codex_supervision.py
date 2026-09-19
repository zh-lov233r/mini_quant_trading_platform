"""Exercise the actual Make supervisor with a fake worker, never a live model."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
from unittest import TestCase
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
import asyncio
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from src.models.tables import Base, CodexCommand, CodexRuntime
from src.workers.codex_worker import Worker
from src.codex import service


ROOT = Path(__file__).resolve().parents[2]


class OnDemandTests(IsolatedAsyncioTestCase):
    async def test_idle_command_wakeup_and_idle_shutdown(self):
        engine = create_engine('sqlite://'); Base.metadata.create_all(engine)
        server = SimpleNamespace(start=AsyncMock(), close=AsyncMock(), events=asyncio.Queue())
        worker = Worker(server); worker.refresh = AsyncMock()
        with patch('src.workers.codex_worker.SessionLocal', lambda: Session(engine)):
            await worker.tick()
            server.start.assert_not_awaited()
            with Session(engine) as db:
                state = service.runtime(db)
                self.assertTrue(state['available']); self.assertFalse(db.get(CodexRuntime,1).snapshot['app_server_running'])
                # Ready-but-idle accepts a command and wakes the execution process.
                service.enqueue_command(db, 'refresh', 'wake'); db.commit()
            await worker.tick()
            server.start.assert_awaited_once(); self.assertTrue(worker.server_running)
            worker.last_work -= 61
            await worker.tick()
            server.close.assert_awaited_once(); self.assertFalse(worker.server_running)
            await worker.tick()
            server.start.assert_awaited_once()
        engine.dispose()

    async def test_login_keeps_execution_process_until_callback(self):
        engine = create_engine('sqlite://'); Base.metadata.create_all(engine)
        server = SimpleNamespace(start=AsyncMock(), close=AsyncMock(), events=asyncio.Queue(),
            request=AsyncMock(return_value={'authUrl':'https://auth.openai.com/test','loginId':'test'}))
        worker = Worker(server); worker.refresh = AsyncMock()
        with Session(engine) as db:
            db.add(CodexCommand(method='login')); db.commit()
        with patch('src.workers.codex_worker.SessionLocal', lambda: Session(engine)):
            await worker.tick()
            worker.last_work -= 61
            await worker.tick()
            server.close.assert_not_awaited()
            await worker.notification({'method':'account/login/completed','params':{}})
            worker.last_work -= 61
            await worker.tick()
            server.close.assert_awaited_once()
        engine.dispose()


class CodexSupervisionTests(TestCase):
    def test_platform_includes_worker_and_standalone_restarts_after_exit(self):
        preview = subprocess.check_output(['make', '-n', 'dev'], cwd=ROOT, text=True)
        self.assertIn('-m src.workers.codex_worker', preview)
        with tempfile.TemporaryDirectory() as folder:
            worker = Path(folder) / 'fake-python'
            counter = Path(folder) / 'starts'
            worker.write_text('#!/bin/sh\n'
                'test "$PAPER_TRADING_SCHEDULER_ENABLED" = false || exit 9\n'
                'test "$PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS" = false || exit 9\n'
                'echo started >> "$WORKER_TEST_COUNTER"\nexit 7\n')
            worker.chmod(0o700)
            with tempfile.TemporaryFile() as log:
                process = subprocess.Popen(['make', 'codex-worker', f'PYTHON={worker}'],
                    cwd=ROOT, env={**os.environ, 'WORKER_TEST_COUNTER': str(counter)},
                    stdout=log, stderr=log, start_new_session=True)
                try:
                    deadline = time.monotonic() + 8
                    while time.monotonic() < deadline:
                        if counter.exists() and len(counter.read_text().splitlines()) >= 2:
                            break
                        time.sleep(.05)
                    self.assertTrue(counter.exists())
                    self.assertGreaterEqual(len(counter.read_text().splitlines()), 2)
                    log.seek(0)
                    self.assertIn(b'Codex worker exited (code 7); restarting in 2 seconds.', log.read())
                finally:
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=5)
