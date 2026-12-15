import base64, importlib.util, os, pathlib, sqlite3, tarfile, tempfile, unittest
import socket, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "gateway"))
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

path = pathlib.Path(__file__).resolve().parent.parent / 'gateway' / 'voice_proxy.py'
spec = importlib.util.spec_from_file_location('voice_proxy', path)
proxy = importlib.util.module_from_spec(spec); spec.loader.exec_module(proxy)

class VoiceGateway(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        os.environ['STUDIO_PASSWORD'] = 's' * 40
        async def upstream(req):
            if req.path == '/ws':
                ws = web.WebSocketResponse(); await ws.prepare(req)
                async for msg in ws:
                    if msg.type == WSMsgType.TEXT: await ws.send_str(msg.data)
                return ws
            return web.Response(text=req.headers.get('Authorization', 'ready'), headers={'Set-Cookie':'session=test; HttpOnly'})
        app = web.Application(); app.router.add_route('*', '/{tail:.*}', upstream)
        self.up = TestServer(app, host='127.0.0.1', port=3901); await self.up.start_server()
        self.client = TestClient(TestServer(proxy.create_app())); await self.client.start_server()
        self.auth = {'Authorization':'Basic '+base64.b64encode(('studio:'+'s'*40).encode()).decode()}
    async def asyncTearDown(self):
        await self.client.close(); await self.up.close(); os.environ.pop('STUDIO_PASSWORD', None)
    async def test_auth_and_cookies(self):
        self.assertEqual((await self.client.get('/')).status, 401)
        r = await self.client.get('/', headers=self.auth)
        self.assertEqual(r.status, 200); self.assertIn('session=test', r.headers['Set-Cookie'])
    async def test_origin(self):
        r = await self.client.post('/_studio/snapshot', headers={**self.auth, 'Origin':'https://evil.test'})
        self.assertEqual(r.status, 403)
    async def test_snapshot_route_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            data=pathlib.Path(tmp); (data/'audio.wav').write_bytes(b'voice')
            old=proxy.DATA;proxy.DATA=data
            try:
                headers={**self.auth, 'Origin':'https://'+self.client.server.host+':'+str(self.client.server.port)}
                r=await self.client.post('/_studio/snapshot',headers=headers)
                self.assertEqual(r.status,200)
                import io
                with tarfile.open(fileobj=io.BytesIO(await r.read()),mode='r:gz') as archive:
                    self.assertEqual(archive.extractfile('audio.wav').read(),b'voice')
            finally:proxy.DATA=old
    async def test_restore_requires_auth_and_runs_once(self):
        import io
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            db = sqlite3.connect(tmp/'original.db'); db.execute('create table settings(key text,value text)'); db.commit(); db.close()
            content = io.BytesIO()
            with tarfile.open(fileobj=content, mode='w:gz') as t: t.add(tmp/'original.db',arcname='omnivoice.db')
            old_data, old_marker = proxy.DATA, proxy.RESTORE_MARKER
            proxy.DATA = tmp/'restored'; proxy.RESTORE_MARKER = tmp/'ready'
            os.environ['STUDIO_RESTORE_REQUIRED']='1'
            headers={**self.auth,'Origin':'https://'+self.client.server.host+':'+str(self.client.server.port)}
            try:
                self.assertEqual((await self.client.post('/_studio/restore',data=content.getvalue())).status,401)
                self.assertEqual((await self.client.post('/_studio/restore',headers=headers,data=content.getvalue())).status,200)
                self.assertTrue(proxy.RESTORE_MARKER.exists())
                self.assertEqual((await self.client.post('/_studio/restore',headers=headers,data=content.getvalue())).status,409)
            finally:
                proxy.DATA,proxy.RESTORE_MARKER = old_data,old_marker
                os.environ.pop('STUDIO_RESTORE_REQUIRED',None)
    async def test_bearer_with_gateway_cookie(self):
        r = await self.client.get('/', headers=self.auth)
        cookie = r.cookies['__Host-gpu_studio'].value
        r = await self.client.get('/', headers={'Authorization':'Bearer voice-session', 'Cookie':'__Host-gpu_studio='+cookie})
        self.assertEqual(r.status, 200); self.assertEqual(await r.text(), 'Bearer voice-session')
        r = await self.client.get('/', headers={'Authorization':'Bearer voice-session'})
        self.assertEqual(r.status, 401)
    async def test_websocket(self):
        ws = await self.client.ws_connect('/ws', headers=self.auth)
        await ws.send_str('hello'); self.assertEqual((await ws.receive(timeout=5)).data, 'hello'); await ws.close()

class IPv6(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(socket.has_ipv6, 'IPv6 unavailable')
    async def test_ipv6_auth_boundary(self):
        os.environ['STUDIO_PASSWORD']='s'*40
        server=TestServer(proxy.create_app(),host='::1');client=TestClient(server)
        try:
            await client.start_server()
            self.assertEqual((await client.get('/')).status,401)
        finally:
            await client.close();os.environ.pop('STUDIO_PASSWORD',None)

class Snapshot(unittest.TestCase):
    def test_consistent_database_and_exclusions(self):
        with tempfile.TemporaryDirectory() as root:
            root = pathlib.Path(root); data = root/'data'; data.mkdir(); (data/'huggingface').mkdir()
            (data/'huggingface'/'model').write_text('ignore'); (data/'audio.wav').write_bytes(b'audio')
            con = sqlite3.connect(data/'data.db'); con.execute('create table t(x)'); con.execute('insert into t values(42)'); con.commit()
            old = proxy.DATA; proxy.DATA = data
            try: proxy.snapshot(root/'backup.tar.gz')
            finally: proxy.DATA = old; con.close()
            with tarfile.open(root/'backup.tar.gz') as archive:
                self.assertEqual(set(archive.getnames()), {'data.db','audio.wav'})
                self.assertEqual(archive.extractfile('audio.wav').read(), b'audio')

if __name__ == '__main__': unittest.main()
