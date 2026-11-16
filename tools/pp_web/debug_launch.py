"""Bounded ownership leases for uploads whose HTTP response can be lost."""
from __future__ import annotations

import asyncio
import time

from aiohttp import web


class DebugLaunches:
    def __init__(self):
        self.entries = {}

    def _space(self):
        now = time.monotonic()
        for token, item in list(self.entries.items()):
            if item['purge_at'] <= now and item['state'] in {'cancelled', 'finished'}:
                del self.entries[token]
        if len(self.entries) >= 128:
            raise web.HTTPServiceUnavailable(text='Too many pending debug tickets; retry after cleanup')

    def reserve(self, token, twin, identity):
        self._space()
        if token in self.entries:
            raise web.HTTPConflict(text='Debug ticket already used or cancelled')
        item = dict(state='pending', twin=twin, identity=identity,
                    purge_at=float('inf'), task=None, cleanup=None)
        self.entries[token] = item
        # A dead client or lost response must not leave a paused engine forever.
        item['timer'] = asyncio.get_running_loop().call_later(
            90, lambda: asyncio.create_task(self.cancel(token)))

    def upload(self, token, twin, identity):
        item = self.entries.get(token)
        if not item or item['state'] != 'pending' or item['twin'] is not twin or item['identity'] != identity:
            raise web.HTTPConflict(text='Debug ticket expired, changed, cancelled or already uploaded')
        item['state'] = 'uploading'
        return item

    def claim(self, token):
        if not isinstance(token, str):
            raise web.HTTPBadRequest(text='Supply the owned debug ticket')
        item = self.entries.get(token)
        if not item or item['state'] != 'ready' or (item['twin'].debug_run or {}).get('token') != token:
            raise web.HTTPConflict(text='Debug launch is no longer ready to attach')
        item['timer'].cancel()
        item['state'] = 'claimed'

    def finish(self, token):
        item = self.entries.get(token)
        if item:
            item['timer'].cancel()
            item.update(state='finished', purge_at=time.monotonic() + 180)

    async def cancel(self, token):
        item = self.entries.get(token)
        if not item:
            # Cancellation can overtake prepare on another HTTP connection.
            # Remember it so a delayed prepare cannot start this launch later.
            self._space()
            self.entries[token] = dict(state='cancelled', purge_at=time.monotonic() + 180)
            return
        if item['state'] == 'finished':
            return
        if item.get('timer'):
            item['timer'].cancel()
        item.update(state='cancelled', purge_at=time.monotonic() + 180)
        async def cleanup():
            task = item.get('task')
            if task and not task.done():
                task.cancel()
            if task:
                await asyncio.gather(task, return_exceptions=True)
            if item.get('twin'):
                await item['twin'].stop(expected_debug_token=token)
        if not item.get('cleanup'):
            item['cleanup'] = asyncio.create_task(cleanup())
        # A disconnected cancellation client must not cancel server cleanup.
        await asyncio.shield(item['cleanup'])

    async def close(self):
        for token in list(self.entries):
            await self.cancel(token)
