"""live_proxy.py <port> <unix socket>: 127.0.0.1:<port> to the sandboxed engine, without the caller's credentials.
llama-swap forwards the client's Authorization header, so its API key would otherwise reach the engine."""
import asyncio, sys

DROP = (b"authorization:", b"x-api-key:", b"x-goog-api-key:", b"cookie:", b"connection:", b"proxy-authorization:")


async def copy(r, w):
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except (ConnectionError, asyncio.IncompleteReadError):
        pass


async def handle(r, w):
    up = None
    try:
        head = await r.readuntil(b"\r\n\r\n")
        lines = head[:-4].split(b"\r\n")
        first = lines[0].split(b" ")
        first[1] = first[1].split(b"?")[0]          # a key can also travel in the query string
        keep = [b" ".join(first)] + [l for l in lines[1:] if not l.lower().startswith(DROP)]
        ur, up = await asyncio.open_unix_connection(sys.argv[2])
        up.write(b"\r\n".join(keep + [b"Connection: close"]) + b"\r\n\r\n")   # one request per connection
        await up.drain()
        body = asyncio.create_task(copy(r, up))
        answer = asyncio.create_task(copy(ur, w))
        # The caller hanging up ends the request in the engine too.
        await asyncio.wait({body, answer}, return_when=asyncio.FIRST_COMPLETED)
        for t in (body, answer):
            t.cancel()
    except (ConnectionError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
        pass
    finally:
        for x in (up, w):
            if x:
                x.close()


async def main():
    s = await asyncio.start_server(handle, "127.0.0.1", int(sys.argv[1]))
    async with s:
        await s.serve_forever()

asyncio.run(main())
