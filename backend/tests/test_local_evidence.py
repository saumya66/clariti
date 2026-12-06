"""Lifecycle checks: capture must precede actions and survive stream interruption."""
import asyncio
import json
import unittest

from local_evidence import LocalEvidence, RecordingBridgeConfig


def event(kind, **fields):
    return 'data: ' + json.dumps({'event': kind, **fields}) + '\n\n'


class FakeEvidence(LocalEvidence):
    def __init__(self):
        super().__init__(None, owner_id='owner', feature_id='feature', window_id='12')
        self.calls = []
        self.start_gate = asyncio.Event()
        self.start_gate.set()
        self.available = True

    async def call(self, path, data):
        self.calls.append((path, data))
        if path == 'start':
            await self.start_gate.wait()
            return {'id': 'video', 'status': 'recording' if self.available else 'unavailable'}
        return {'ok': True}


class LocalEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_capture_before_resuming_action_generator(self):
        evidence = FakeEvidence()
        evidence.start_gate.clear()
        actions = []

        async def source():
            yield event('suite_start', run_id='run')
            yield event('test_start', test_id='test')
            actions.append('executed')
            yield event('step', step_number=1, timestamp='2026-12-05T00:00:00Z')
            yield event('test_complete', test_id='test')

        async def consume():
            return [item async for item in evidence.wrap(source())]

        task = asyncio.create_task(consume())
        await asyncio.sleep(0)
        self.assertEqual(actions, [])
        evidence.start_gate.set()
        await task
        self.assertEqual(actions, ['executed'])
        self.assertEqual([call[0] for call in evidence.calls], ['start', 'mark', 'stop'])
        self.assertFalse(evidence.calls[-1][1]['partial'])
        self.assertEqual(evidence.calls[0][1]['runId'], 'run')

    async def test_disconnect_saves_partial_and_closes_source(self):
        evidence = FakeEvidence()
        closed = []

        async def source():
            try:
                yield event('suite_start', run_id='run')
                yield event('test_start', test_id='test')
                yield event('step', step_number=1)
            finally:
                closed.append(True)

        wrapped = evidence.wrap(source())
        await anext(wrapped)
        await anext(wrapped)
        await wrapped.aclose()
        self.assertEqual(evidence.calls[-1], ('stop', {'id': 'video', 'partial': True}))
        self.assertEqual(closed, [True])

    async def test_incidental_verdict_does_not_stop_source_recording(self):
        evidence = FakeEvidence()

        async def source():
            yield event('suite_start', run_id='run')
            yield event('test_start', test_id='primary')
            yield event('test_complete', test_id='secondary', opportunistic=True)
            yield event('step', step_number=2)
            yield event('aborted', test_id='primary')

        _ = [message async for message in evidence.wrap(source())]
        self.assertEqual([call[0] for call in evidence.calls], ['start', 'mark', 'stop'])
        self.assertTrue(evidence.calls[-1][1]['partial'])

    async def test_unavailable_recording_does_not_change_test_result(self):
        evidence = FakeEvidence()
        evidence.available = False
        messages = [event('suite_start', run_id='run'), event('test_start', test_id='test'),
                    event('test_complete', test_id='test', status='passed')]

        async def source():
            for message in messages:
                yield message

        self.assertEqual([message async for message in evidence.wrap(source())], messages)
        self.assertIsNone(evidence.heartbeat)
        self.assertEqual(len(evidence.calls), 1)

    def test_bridge_cannot_target_remote_urls_or_invalid_tokens(self):
        for fields in [{'port': 80, 'token': 'a' * 64}, {'port': 10000, 'token': 'invalid'}]:
            with self.assertRaises(ValueError):
                RecordingBridgeConfig(**fields)


if __name__ == '__main__':
    unittest.main()
