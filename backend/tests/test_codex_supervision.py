"""Exercise the actual Make supervisor with a fake worker, never a live model."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import threading
import time
from unittest import TestCase
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch
from types import SimpleNamespace
import asyncio
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from src.models.tables import Base, CodexCommand, CodexRuntime
from src.workers.codex_worker import Worker, worker_loop
from src.codex import service


ROOT = Path(__file__).resolve().parents[2]


class OnDemandTests(IsolatedAsyncioTestCase):
    async def test_idle_command_wakeup_and_idle_shutdown(self):
        engine = create_engine('sqlite://'); Base.metadata.create_all(engine)
        server = SimpleNamespace(start=AsyncMock(), close=AsyncMock(), events=asyncio.Queue())
        worker = Worker(server); worker.refresh = AsyncMock()
        with patch('src.workers.codex_worker.SessionLocal', lambda: Session(engine)):
            worker.heartbeat()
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


class CompletionHeartbeatTests(IsolatedAsyncioTestCase):
    async def test_completion_lock_wait_preserves_heartbeat_serial_tick_and_shutdown(self):
        started, release = threading.Event(), threading.Event()
        continued = asyncio.Event(); stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        finish_threads, heartbeats = [], []
        worker = Worker(SimpleNamespace())
        worker.server_running = True
        worker.active = {'id': 'turn-1', 'thread_id': 'thread-1'}

        def finish(*args):
            finish_threads.append(threading.get_ident()); started.set()
            if not release.wait(10):
                raise AssertionError('Test did not release completion lock')

        def heartbeat():
            heartbeats.append(time.monotonic())
            if len(heartbeats) == 3:
                loop.call_soon_threadsafe(continued.set)

        database = MagicMock()
        database.__enter__.return_value.get.return_value = SimpleNamespace(kind='chat')
        worker.heartbeat = heartbeat
        message = {'method': 'turn/completed', 'params': {'threadId': 'thread-1', 'turn': {'status': 'completed'}}}
        async def tick():
            await worker.notification(message)
        worker.tick = AsyncMock(side_effect=tick)
        with patch('src.workers.codex_worker.SessionLocal', return_value=database), \
                patch('src.workers.codex_worker.s.finish', side_effect=finish) as complete:
            task = asyncio.create_task(worker_loop(worker, stop))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                await asyncio.wait_for(continued.wait(), 5)
                self.assertEqual(worker.active['id'], 'turn-1')
                self.assertEqual(worker.tick.await_count, 1)
                self.assertNotEqual(finish_threads, [threading.get_ident()])
                self.assertGreater(heartbeats[-1] - heartbeats[0], 1)
                database.__enter__.return_value.commit.assert_not_called()
                stop.set(); await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                stop.set(); release.set()
                await asyncio.wait_for(task, 5)
            complete.assert_called_once()
            database.__enter__.return_value.commit.assert_called_once()
            self.assertIsNone(worker.active)
            self.assertEqual(worker.tick.await_count, 1)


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
                windows = os.name == 'nt'
                if windows:
                    import win32job
                    job = win32job.CreateJobObject(None, '')
                process = subprocess.Popen(['make', 'codex-worker', *(['SHELL=sh'] if windows else []), f'PYTHON={worker.as_posix()}',
                    f'ROOT_DIR={Path(folder).as_posix()}', f'BACKEND_DIR={(ROOT / "backend").as_posix()}'],
                    cwd=ROOT, env={**os.environ, 'WORKER_TEST_COUNTER': counter.as_posix()},
                    stdout=log, stderr=log, start_new_session=not windows)
                if windows:
                    win32job.AssignProcessToJobObject(job, int(process._handle))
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
                    self.assertIn('Codex worker exited (code 7); restarting in 2 seconds.',
                        (Path(folder) / 'logs' / 'codex-worker.log').read_text())
                finally:
                    if windows:
                        win32job.TerminateJobObject(job, 1)
                        job.Close()
                    else:
                        os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=5)
