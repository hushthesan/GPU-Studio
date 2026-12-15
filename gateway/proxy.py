"""Authenticated gateway in front of loopback-only ComfyUI; no auth means no service."""
import asyncio,base64,hmac,os
from urllib.parse import urlsplit
from aiohttp import web,ClientSession,ClientTimeout,WSMsgType

async def handle(req):
    password=os.environ.get('STUDIO_PASSWORD','')
    if len(password)<32: return web.Response(status=503,text='Gateway not configured')
    expected='Basic '+base64.b64encode(('studio:'+password).encode()).decode()
    supplied=req.headers.get('Authorization','')
    if not hmac.compare_digest(supplied,expected):
        return web.Response(status=401,headers={'WWW-Authenticate':'Basic realm="GPU Studio", charset="UTF-8"','Cache-Control':'no-store'})
    origin=req.headers.get('Origin')
    if origin:
        o=urlsplit(origin)
        if o.scheme!='https' or o.netloc!=req.headers.get('Host'): return web.Response(status=403,text='Origin rejected')
    elif req.method not in ('GET','HEAD'): return web.Response(status=403,text='Origin required')
    target='http://127.0.0.1:8188'+req.rel_url.raw_path_qs
    omit={'host','authorization','connection','upgrade','content-length','transfer-encoding','proxy-authorization','origin','cookie'}
    headers={k:v for k,v in req.headers.items() if k.lower() not in omit and not k.lower().startswith('sec-websocket-')}
    async with ClientSession(timeout=ClientTimeout(total=None,sock_connect=10)) as session:
        if req.headers.get('Upgrade','').lower()=='websocket':
            try:
                async with session.ws_connect(target,heartbeat=30,max_msg_size=32*1024*1024) as upstream:
                    downstream=web.WebSocketResponse(heartbeat=30,max_msg_size=32*1024*1024)
                    await downstream.prepare(req)
                    async def pipe(src,dst):
                        async for m in src:
                            if m.type==WSMsgType.TEXT: await dst.send_str(m.data)
                            elif m.type==WSMsgType.BINARY: await dst.send_bytes(m.data)
                            elif m.type in (WSMsgType.CLOSE,WSMsgType.ERROR): break
                    tasks=[asyncio.create_task(pipe(downstream,upstream)),asyncio.create_task(pipe(upstream,downstream))]
                    _,pending=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                    for task in pending:task.cancel()
                    await asyncio.gather(*tasks,return_exceptions=True)
                    await downstream.close()
                    return downstream
            except Exception: return web.Response(status=502,text='WebSocket unavailable')
        try:
            async with session.request(req.method,target,headers=headers,data=await req.read(),allow_redirects=False) as res:
                resp_headers={k:v for k,v in res.headers.items() if k.lower() not in ('connection','transfer-encoding','content-encoding','content-length','set-cookie','access-control-allow-origin')}
                resp_headers['Cache-Control']='no-store'
                return web.Response(status=res.status,body=await res.read(),headers=resp_headers)
        except Exception: return web.Response(status=502,text='ComfyUI unavailable')

def create_app():
    app=web.Application(client_max_size=100*1024*1024)
    app.router.add_route('*','/{tail:.*}',handle)
    return app
if __name__=='__main__':web.run_app(create_app(),host='0.0.0.0',port=8080,access_log=None)
