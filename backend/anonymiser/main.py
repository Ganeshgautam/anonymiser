import asyncio
import io
import json
import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import fitz
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .auth import check_password, token, verify_token
from .engine import analyze_document, export_document, open_document, render_page
from .models import ExportOptions
from .limits import BodyLimitMiddleware


class Login(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=1024)


def create_app():
    secret=secrets.token_bytes(32)  # Restart invalidates sessions.
    jobs={}
    attempts={}
    sessions={}
    state_lock=threading.RLock()
    work_lock=threading.Lock()
    ttl=int(os.getenv('ANON_RETENTION_SECONDS','1800'))
    password=os.getenv('ANON_PASSWORD_HASH','')
    secure=os.getenv('ANON_SECURE_COOKIE','true').lower()=='true'
    nlp=os.getenv('ANON_NLP','true').lower()=='true'
    ocr=os.getenv('ANON_OCR','tesseract')
    patterns=json.loads(os.getenv('ANON_CUSTOM_PATTERNS','[]'))
    if ocr not in {'tesseract','hybrid'}:
        raise ValueError('ANON_OCR must be tesseract or hybrid')

    def purge():
        now=time.monotonic()
        with state_lock:
            for key in list(jobs):
                if jobs[key]['expires']<=now:
                    del jobs[key]
            for key in list(attempts):
                if attempts[key][1]<now:
                    del attempts[key]
            for key in list(sessions):
                if sessions[key]<now:
                    del sessions[key]

    @asynccontextmanager
    async def lifespan(app):
        if not password.startswith('pbkdf2_sha256$'):
            raise RuntimeError('Set ANON_PASSWORD_HASH using python -m anonymiser.auth')
        async def cleanup():
            while True:
                await asyncio.sleep(15)
                purge()
        task=asyncio.create_task(cleanup())
        yield
        task.cancel()
        jobs.clear()
        sessions.clear()
        try:
            await task
        except asyncio.CancelledError:
            pass

    app=FastAPI(title='Private Anonymiser',lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)

    def authenticated(request: Request):
        value=request.cookies.get('anon_session','')
        purge()
        if not verify_token(value,secret) or value not in sessions:
            raise HTTPException(401,'Please sign in')
        return value

    @app.middleware('http')
    async def security(request,call_next):
        if request.method in {'POST','PUT','PATCH','DELETE'} and request.headers.get('x-anonymiser')!='1':
            return Response(status_code=403)
        if request.url.path.startswith('/api/') and request.url.path!='/api/login':
            try:
                authenticated(request)
            except HTTPException:
                return Response(status_code=401,headers={'Cache-Control':'no-store'})
        response=await call_next(request)
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    app.add_middleware(BodyLimitMiddleware)

    @app.post('/api/login')
    def login(body: Login,request: Request,response: Response):
        key=request.client.host if request.client else 'local'
        purge()
        with state_lock:
            count,until=attempts.get(key,(0,time.monotonic()+300))
            if count>=5:
                raise HTTPException(429,'Too many attempts. Wait five minutes.')
            attempts[key]=(count+1,until)
        ok=check_password(body.password,password)
        if not (ok and secrets.compare_digest(body.username.encode(),os.getenv('ANON_USERNAME','admin').encode())):
            raise HTTPException(401,'Invalid username or password')
        with state_lock:
            attempts.pop(key,None)
            if len(sessions)>=100:
                raise HTTPException(429,'Too many active sessions')
            session=token(secret)
            sessions[session]=time.monotonic()+28800
        response.set_cookie('anon_session',session,max_age=28800,httponly=True,secure=secure,samesite='strict')
        return {'ok':True}

    @app.post('/api/logout')
    def logout(response: Response,owner=Depends(authenticated)):
        with state_lock:
            sessions.pop(owner,None)
            for key in list(jobs):
                if jobs[key]['owner']==owner:
                    del jobs[key]
        response.delete_cookie('anon_session',secure=secure,httponly=True,samesite='strict')
        return {'ok':True}

    @app.get('/api/status')
    def status(owner=Depends(authenticated)):
        return {'nlp':nlp,'ocr':ocr,'retention_seconds':ttl,'max_upload_mb':50,'max_pages':100}

    def get_job(key,owner):
        purge()
        with state_lock:
            job=jobs.get(key)
            if job is None or job['owner']!=owner:
                raise HTTPException(404,'Document expired or was deleted')
            return job

    @app.post('/api/documents')
    def upload(file: UploadFile=File(...),pdf_password: str=Form(''),custom_words: str=Form(''),owner=Depends(authenticated)):
        if not work_lock.acquire(blocking=False):
            raise HTTPException(429,'Another job is processing. Please try again shortly.')
        doc=None
        try:
            purge()
            with state_lock:
                if len(jobs)>=4:
                    raise HTTPException(429,'Delete a document before uploading more (four-document limit).')
            data=file.file.read(50*1024*1024+1)
            if len(data)>50*1024*1024:
                raise HTTPException(413,'Upload exceeds 50 MB')
            if len(custom_words)>10000 or len(pdf_password)>1024:
                raise HTTPException(422,'Options are too long')
            doc,is_pdf=open_document(data,pdf_password)
            pages,items=analyze_document(doc,custom_words.splitlines(),nlp,ocr,patterns)
            key=secrets.token_hex(16)
            # Store only a normalized PDF; never save user filenames or passwords.
            normalized=doc.tobytes(garbage=4,deflate=True,encryption=fitz.PDF_ENCRYPT_NONE)
            with state_lock:
                jobs[key]={'data':normalized,'owner':owner,'expires':time.monotonic()+ttl,'pages':pages,'selections':items}
            warnings=['Review every page: automatic detection can miss sensitive information.']
            if not nlp:
                warnings.append('Name and location NLP is disabled; use custom words and manual selection.')
            return {'id':key,'pages':pages,'selections':items,'expires_in':ttl,'warnings':warnings,'is_pdf':is_pdf}
        except HTTPException:
            raise
        except ValueError as e:
            raise HTTPException(422,str(e)) from None
        except Exception:
            # Never expose parser exceptions, OCR output, passwords or file names.
            raise HTTPException(422,'Could not process document. Check the file, PDF password, OCR installation and local NLP models.') from None
        finally:
            if doc is not None:
                doc.close()
            file.file.close()
            work_lock.release()

    @app.get('/api/documents/{key}/pages/{index}')
    def page_image(key: str,index: int,owner=Depends(authenticated)):
        job=get_job(key,owner)
        if not 0<=index<len(job['pages']):
            raise HTTPException(404,'Page not found')
        if not work_lock.acquire(blocking=False):
            raise HTTPException(429,'Processing is busy')
        try:
            with fitz.open(stream=job['data'],filetype='pdf') as doc:
                image=render_page(doc,index)
                buf=io.BytesIO()
                image.save(buf,format='PNG')
                return Response(buf.getvalue(),media_type='image/png')
        finally:
            work_lock.release()

    @app.post('/api/documents/{key}/export')
    def export(key: str,options: ExportOptions,owner=Depends(authenticated)):
        job=get_job(key,owner)
        if not work_lock.acquire(blocking=False):
            raise HTTPException(429,'Another job is processing')
        try:
            with fitz.open(stream=job['data'],filetype='pdf') as doc:
                data,mime=export_document(doc,options)
            return Response(data,media_type=mime,headers={'Content-Disposition':f'attachment; filename="anonymised.{options.output}"'})
        except ValueError as e:
            raise HTTPException(422,str(e)) from None
        except Exception:
            raise HTTPException(422,'Export failed. Check the selections and installed OCR engine.') from None
        finally:
            work_lock.release()

    @app.delete('/api/documents/{key}')
    def delete(key: str,owner=Depends(authenticated)):
        get_job(key,owner)
        with state_lock:
            jobs.pop(key,None)
        return {'ok':True}

    static=Path(os.getenv('ANON_FRONTEND',str(Path(__file__).resolve().parents[2]/'frontend'/'dist')))
    if static.is_dir():
        app.mount('/assets',StaticFiles(directory=static/'assets'),name='assets')
        @app.get('/')
        def index():
            return FileResponse(static/'index.html')
    return app


app=create_app()
