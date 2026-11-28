import asyncio, threading, json, websockets
URL='ws://127.0.0.1:8766'; AUTH=[]; _conns=set(); _loop=None
async def _h(ws):
    AUTH.append(ws.request.headers.get('Authorization')); _conns.add(ws)
    try:
        async for m in ws:
            if m=='': await ws.send('')
    except Exception: pass
    finally: _conns.discard(ws)
def start():
    global _loop
    ready=threading.Event()
    def run():
        global _loop
        async def main():
            async with websockets.serve(_h,'127.0.0.1',8766):
                ready.set(); await asyncio.Future()
        _loop=asyncio.new_event_loop(); _loop.run_until_complete(main())
    threading.Thread(target=run,daemon=True,name='FakeWsServer').start(); ready.wait(5)
def send(obj):
    async def s():
        for c in list(_conns): await c.send(json.dumps(obj))
    asyncio.run_coroutine_threadsafe(s(),_loop).result(5)
def drop():
    async def d():
        for c in list(_conns): await c.close()
    asyncio.run_coroutine_threadsafe(d(),_loop)
