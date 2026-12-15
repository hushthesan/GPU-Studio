"""Authenticated VoiceStudio gateway. Never serve the backend directly."""
import asyncio
import base64
import hmac
import os
import pathlib
import sqlite3
import tarfile
import tempfile
import time
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout, WSMsgType, web
from voice_restore import restore

DATA = pathlib.Path('/app/omnivoice_data')
RESTORE_MARKER = pathlib.Path('/tmp/voicestudio-restore-ready')
SKIP = {'huggingface', 'models', '__pycache__'}

def snapshot(target):
    """Snapshot databases using SQLite backup; exclude model cache and symlinks."""
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(target, 'w:gz') as out:
        for path in DATA.rglob('*'):
            rel = path.relative_to(DATA)
            if any(part in SKIP for part in rel.parts) or path.is_symlink() or not path.is_file():
                continue
            if rel.name.endswith(('-wal', '-shm', '-journal')):
                continue
            source = path
            if path.suffix.lower() in ('.db', '.sqlite', '.sqlite3'):
                source = pathlib.Path(tmp) / (str(len(out.getmembers())) + '.sqlite')
                src = sqlite3.connect('file:' + str(path) + '?mode=ro', uri=True)
                dst = sqlite3.connect(source)
                try:
                    src.backup(dst)
                finally:
                    dst.close(); src.close()
            out.add(source, arcname=str(rel), recursive=False)

async def handle(req):
    password = os.environ.get('STUDIO_PASSWORD', '')
    if len(password) < 32:
        return web.Response(status=503)
    expected = 'Basic ' + base64.b64encode(('studio:' + password).encode()).decode()
    auth = req.headers.get('Authorization', '')
    stamp = req.cookies.get('__Host-gpu_studio', '')
    parts = stamp.split('.', 1)
    valid_cookie = (len(parts) == 2 and parts[0].isdigit() and int(parts[0]) >= int(time.time()) and
                    hmac.compare_digest(parts[1], hmac.digest(password.encode(), parts[0].encode(), 'sha256').hex()))
    basic = hmac.compare_digest(auth, expected)
    if not (basic or valid_cookie):
        return web.Response(status=401, headers={'WWW-Authenticate': 'Basic realm="VoiceStudio"', 'Cache-Control': 'no-store'})
    origin = req.headers.get('Origin')
    if origin and (urlsplit(origin).scheme != 'https' or urlsplit(origin).netloc != req.headers.get('Host')):
        return web.Response(status=403)
    if req.path == '/_studio/restore':
        if req.method != 'POST' or not basic or not origin or os.environ.get('STUDIO_RESTORE_REQUIRED') != '1':
            return web.Response(status=403)
        marker = RESTORE_MARKER
        if marker.exists():
            return web.Response(status=409)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                archive = pathlib.Path(tmp) / 'snapshot.tar.gz'
                archive.write_bytes(await req.read())
                await asyncio.to_thread(restore, archive, DATA)
            marker.touch(exist_ok=False)
            return web.json_response({'restored': True}, headers={'Cache-Control': 'no-store'})
        except (ValueError, OSError, tarfile.TarError, sqlite3.DatabaseError):
            return web.Response(status=400, text='Snapshot restore failed')
    if req.path == '/_studio/snapshot':
        if req.method != 'POST' or not origin:
            return web.Response(status=403)
        with tempfile.TemporaryDirectory() as directory:
            filename = pathlib.Path(directory) / 'snapshot.tar.gz'
            await asyncio.to_thread(snapshot, filename)
            return web.Response(body=filename.read_bytes(), content_type='application/gzip', headers={'Cache-Control': 'no-store'})
    target = 'http://127.0.0.1:3901' + req.rel_url.raw_path_qs
    omit = {'host', 'authorization', 'connection', 'upgrade', 'content-length', 'transfer-encoding', 'proxy-authorization'}
    headers = {k: v for k, v in req.headers.items() if k.lower() not in omit and not k.lower().startswith('sec-websocket-')}
    headers['Host'] = req.headers.get('Host', '')
    headers['X-Forwarded-Proto'] = 'https'
    if valid_cookie and auth.startswith('Bearer '):
        headers['Authorization'] = auth
    async with ClientSession(timeout=ClientTimeout(total=None, sock_connect=10)) as session:
        if req.headers.get('Upgrade', '').lower() == 'websocket':
            try:
                async with session.ws_connect(target, headers=headers, heartbeat=30, max_msg_size=32*1024*1024) as upstream:
                    downstream = web.WebSocketResponse(heartbeat=30, max_msg_size=32*1024*1024)
                    await downstream.prepare(req)
                    async def pipe(src, dst):
                        async for msg in src:
                            if msg.type == WSMsgType.TEXT: await dst.send_str(msg.data)
                            elif msg.type == WSMsgType.BINARY: await dst.send_bytes(msg.data)
                            elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR): break
                    tasks = [asyncio.create_task(pipe(downstream, upstream)), asyncio.create_task(pipe(upstream, downstream))]
                    _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in pending: task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    await downstream.close()
                    return downstream
            except Exception:
                return web.Response(status=502, text='WebSocket unavailable')
        try:
            async with session.request(req.method, target, headers=headers, data=await req.read(), allow_redirects=False) as res:
                response = web.StreamResponse(status=res.status, headers=[(k, v) for k, v in res.headers.items() if k.lower() not in ('connection', 'transfer-encoding', 'content-length', 'content-encoding')])
                if basic:
                    expires = str(int(time.time()) + 12 * 3600)
                    signature = hmac.digest(password.encode(), expires.encode(), 'sha256').hex()
                    response.set_cookie('__Host-gpu_studio', expires + '.' + signature, secure=True, httponly=True, samesite='Strict', path='/', max_age=12*3600)
                await response.prepare(req)
                async for chunk in res.content.iter_chunked(65536): await response.write(chunk)
                await response.write_eof()
                return response
        except Exception:
            return web.Response(status=502, text='VoiceStudio unavailable')

def create_app():
    app = web.Application(client_max_size=100*1024*1024)
    app.router.add_route('*', '/{tail:.*}', handle)
    return app

if __name__ == '__main__':
    web.run_app(create_app(), host='::', port=3900, access_log=None)
