"""A long controller preflight must not own the worker event loop or heartbeat."""
import asyncio
import threading
from unittest import IsolatedAsyncioTestCase
from unittest.mock import MagicMock, patch
from src.workers import research_worker


class ResearchWorkerLoopTests(IsolatedAsyncioTestCase):
    async def test_heartbeat_continues_while_one_controller_runs_and_shutdown_waits(self):
        started, release = threading.Event(), threading.Event()
        second_heartbeat = asyncio.Event()
        stop = asyncio.Event()
        heartbeats, iterations = [], []

        def long_iteration():
            iterations.append(threading.get_ident())
            started.set()
            if not release.wait(10):
                raise AssertionError('Test did not release controller')

        def heartbeat(row):
            heartbeats.append(row.updated_at)
            if len(heartbeats) == 2:
                second_heartbeat.set()

        database = MagicMock()
        database.__enter__.return_value.merge.side_effect = heartbeat
        worker = MagicMock()
        worker.status_snapshot.return_value = {'state':'idle'}
        with patch.object(research_worker, 'controller_iteration', side_effect=long_iteration), \
                patch.object(research_worker, 'SessionLocal', return_value=database):
            task = asyncio.create_task(research_worker.controller_loop(worker, stop))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                await asyncio.wait_for(second_heartbeat.wait(), 5)
                self.assertEqual(len(iterations), 1)
                self.assertNotEqual(iterations[0], threading.get_ident())
                self.assertGreater(heartbeats[1], heartbeats[0])
                stop.set()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                stop.set(); release.set()
                await asyncio.wait_for(task, 5)
            self.assertEqual(len(iterations), 1)
