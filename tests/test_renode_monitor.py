"""A stalled or cancelled monitor exchange cannot poison the next reply."""
import asyncio

import pytest

from tools.pp_renode.session import Monitor


class Writer:
    def __init__(self):
        self.closed = False
        self.commands = []

    def write(self, data):
        self.commands.append(data)

    async def drain(self):
        pass

    def close(self):
        self.closed = True


def test_stalled_monitor_is_bounded_and_late_reply_cannot_be_reused():
    async def run():
        reader, writer = asyncio.StreamReader(), Writer()
        monitor = Monitor(reader, writer, "board", timeout=0.02)
        with pytest.raises(ConnectionError, match="timed out"):
            await monitor.execute("stalled")
        assert writer.closed
        reader.feed_data(b"stalled\nold result\n(board) ")
        with pytest.raises(ConnectionError, match="synchronization"):
            await monitor.execute("fresh")
        assert writer.commands == [b"stalled\n"]
    asyncio.run(run())


def test_cancelled_exchange_rejects_waiting_command():
    async def run():
        reader, writer = asyncio.StreamReader(), Writer()
        monitor = Monitor(reader, writer, "board")
        first = asyncio.create_task(monitor.execute("first"))
        while not writer.commands:
            await asyncio.sleep(0)
        second = asyncio.create_task(monitor.execute("second"))
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        with pytest.raises(ConnectionError, match="synchronization"):
            await second
        assert writer.closed and writer.commands == [b"first\n"]
    asyncio.run(run())
