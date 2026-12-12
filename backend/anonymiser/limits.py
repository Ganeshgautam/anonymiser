"""Bound request bodies before multipart parsing, including chunked transfers."""
from starlette.responses import JSONResponse
from starlette.exceptions import HTTPException


class BodyTooLarge(HTTPException):
    def __init__(self):
        super().__init__(413, 'Request exceeds 52 MB')


class BodyLimitMiddleware:
    def __init__(self, app, maximum=52*1024*1024):
        self.app=app
        self.maximum=maximum

    async def __call__(self, scope, receive, send):
        if scope['type']!='http':
            return await self.app(scope,receive,send)
        size=0
        started=False
        rejected=False
        headers=dict(scope.get('headers',[]))
        try:
            declared=int(headers.get(b'content-length',b'0'))
        except ValueError:
            declared=0
        if declared>self.maximum:
            return await JSONResponse({'detail':'Request exceeds 52 MB'},status_code=413)(scope,receive,send)
        async def limited_receive():
            nonlocal size,rejected
            message=await receive()
            if message['type']=='http.request':
                size+=len(message.get('body',b''))
                if size>self.maximum:
                    rejected=True
                    raise BodyTooLarge()
            return message
        async def tracked_send(message):
            nonlocal started
            if rejected:
                if not started:
                    started=True
                    await JSONResponse({'detail':'Request exceeds 52 MB'},status_code=413)(scope,receive,send)
                return
            if message['type']=='http.response.start':
                started=True
            await send(message)
        try:
            await self.app(scope,limited_receive,tracked_send)
        except BodyTooLarge:
            if not started:
                await JSONResponse({'detail':'Request exceeds 52 MB'},status_code=413)(scope,receive,send)
