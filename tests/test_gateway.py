import base64,importlib.util,os,pathlib,unittest
from aiohttp import web,WSMsgType
from aiohttp.test_utils import TestServer,TestClient
p=pathlib.Path(__file__).resolve().parent.parent/'gateway'/'proxy.py';s=importlib.util.spec_from_file_location('proxy',p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
class Gateway(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  os.environ['STUDIO_PASSWORD']='x'*40
  async def upstream(request):
   if request.path=='/ws':
    ws=web.WebSocketResponse();await ws.prepare(request)
    async for msg in ws:
     if msg.type==WSMsgType.TEXT:await ws.send_str('echo:'+msg.data)
    return ws
   return web.Response(text='ok')
  app=web.Application();app.router.add_route('*','/{tail:.*}',upstream)
  self.up=TestServer(app,host='127.0.0.1',port=8188);await self.up.start_server()
  self.srv=TestServer(m.create_app());self.client=TestClient(self.srv);await self.client.start_server()
  self.auth={'Authorization':'Basic '+base64.b64encode(('studio:'+'x'*40).encode()).decode()}
 async def asyncTearDown(self):await self.client.close();await self.up.close();os.environ.pop('STUDIO_PASSWORD',None)
 async def test_auth(self):
  r=await self.client.get('/');self.assertEqual(r.status,401)
  r=await self.client.get('/',headers=self.auth);self.assertEqual(r.status,200);self.assertEqual(await r.text(),'ok')
 async def test_bad_origin(self):
  r=await self.client.post('/prompt',headers={**self.auth,'Origin':'https://evil.test'});self.assertEqual(r.status,403)
 async def test_websocket(self):
  ws=await self.client.ws_connect('/ws',headers=self.auth);await ws.send_str('hello');msg=await ws.receive(timeout=5);self.assertEqual(msg.data,'echo:hello');await ws.close()
if __name__=='__main__':unittest.main()
