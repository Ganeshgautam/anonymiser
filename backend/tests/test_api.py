import time
import fitz
import pytest
from fastapi.testclient import TestClient
from anonymiser.auth import password_hash
from anonymiser.main import create_app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('ANON_PASSWORD_HASH',password_hash('test-password'))
    monkeypatch.setenv('ANON_SECURE_COOKIE','false')
    monkeypatch.setenv('ANON_NLP','false')
    with TestClient(create_app()) as c:
        yield c


def signin(client):
    return client.post('/api/login',json={'username':'admin','password':'test-password'},headers={'X-Anonymiser':'1'})


def pdf():
    doc=fitz.open();p=doc.new_page();p.insert_text((50,80),'alice@example.com')
    data=doc.tobytes();doc.close();return data


def test_auth_and_csrf(client):
    assert client.get('/api/status').status_code==401
    assert client.post('/api/login',json={'username':'admin','password':'test-password'}).status_code==403
    assert signin(client).status_code==200
    assert client.get('/api/status').status_code==200
    assert 'httponly' in signin(client).headers['set-cookie'].lower()
    assert client.get('/api/status').headers['cache-control']=='no-store'


def test_document_lifecycle_and_session_isolation(client):
    signin(client)
    response=client.post('/api/documents',files={'file':('secret.pdf',pdf(),'application/pdf')},headers={'X-Anonymiser':'1'})
    assert response.status_code==200,response.text
    doc=response.json();key=doc['id']
    assert client.get(f'/api/documents/{key}/pages/0').status_code==200
    assert client.get(f'/api/documents/{key}/pages/99').status_code==404
    result=client.post(f'/api/documents/{key}/export',json={'selections':doc['selections']},headers={'X-Anonymiser':'1'})
    assert result.status_code==200
    with fitz.open(stream=result.content,filetype='pdf') as out:
        assert not out[0].get_text()
    original_cookie=client.cookies.get('anon_session')
    signin(client)  # A different session may not view another session's documents.
    assert client.get(f'/api/documents/{key}/pages/0').status_code==404
    client.cookies.clear();client.cookies.set('anon_session',original_cookie)
    assert client.delete(f'/api/documents/{key}',headers={'X-Anonymiser':'1'}).status_code==200
    assert client.get(f'/api/documents/{key}/pages/0').status_code==404


def test_bad_upload_and_login_rate_limit(client):
    signin(client)
    r=client.post('/api/documents',files={'file':('bad.pdf',b'not a document')},headers={'X-Anonymiser':'1'})
    assert r.status_code==422
    assert b'not a document' not in r.content
    for _ in range(5):
        assert client.post('/api/login',json={'username':'admin','password':'wrong'},headers={'X-Anonymiser':'1'}).status_code==401
    assert signin(client).status_code==429


def test_expiry(monkeypatch):
    monkeypatch.setenv('ANON_PASSWORD_HASH',password_hash('test-password'))
    monkeypatch.setenv('ANON_SECURE_COOKIE','false');monkeypatch.setenv('ANON_NLP','false')
    monkeypatch.setenv('ANON_RETENTION_SECONDS','0')
    with TestClient(create_app()) as client:
        signin(client)
        key=client.post('/api/documents',files={'file':('a.pdf',pdf())},headers={'X-Anonymiser':'1'}).json()['id']
        assert client.get(f'/api/documents/{key}/pages/0').status_code==404


def test_logout_revokes_session(client):
    signin(client)
    cookie=client.cookies.get('anon_session')
    assert client.post('/api/logout',headers={'X-Anonymiser':'1'}).status_code==200
    client.cookies.set('anon_session',cookie)
    assert client.get('/api/status').status_code==401


def test_body_size_is_bounded_before_parser(client):
    signin(client)
    payload=b'x'*(53*1024*1024)
    response=client.post('/api/documents',content=payload,headers={'X-Anonymiser':'1','Content-Type':'multipart/form-data; boundary=unused'})
    assert response.status_code==413


def submit(client, name='recover.pdf', data=None):
    return client.post('/api/jobs',files={'file':(name,pdf() if data is None else data)},headers={'X-Anonymiser':'1'})


def wait_job(client,key,status='ready'):
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        jobs=client.get('/api/jobs').json()['jobs']
        job=next((j for j in jobs if j['id']==key),None)
        if job and job['status']==status:
            return job
        time.sleep(.01)
    pytest.fail(f'Job did not reach {status}')


def test_jobs_survive_reload_and_restore_saved_review(client):
    signin(client)
    response=submit(client)
    assert response.status_code==202,response.text
    key=response.json()['id']
    assert wait_job(client,key)['name']=='recover.pdf'
    # A new page has no document IDs: the session-scoped list must discover it.
    listed=client.get('/api/jobs')
    assert listed.headers['cache-control']=='no-store'
    assert listed.json()['jobs'][0]['id']==key
    doc=client.get(f'/api/documents/{key}').json()
    assert doc['selections']
    for item in doc['selections']:
        item['selected']=False
    options={'selections':doc['selections'],'mode':'mask','colour':'white','pdf_mode':'native'}
    assert client.put(f'/api/documents/{key}/review',json=options,headers={'X-Anonymiser':'1'}).status_code==200
    recovered=client.get(f'/api/documents/{key}').json()
    assert all(not i['selected'] for i in recovered['selections'])
    assert recovered['review']['mode']=='mask'
    assert recovered['review']['pdf_mode']=='native'
    cookie=client.cookies.get('anon_session')
    signin(client)
    assert client.get('/api/jobs').json()=={'jobs':[]}
    assert client.get(f'/api/documents/{key}').status_code==404
    assert client.put(f'/api/documents/{key}/review',json=options,headers={'X-Anonymiser':'1'}).status_code==404
    client.cookies.clear();client.cookies.set('anon_session',cookie)
    assert client.get(f'/api/documents/{key}').status_code==200
    assert client.delete(f'/api/documents/{key}',headers={'X-Anonymiser':'1'}).status_code==200
    assert client.get('/api/jobs').json()=={'jobs':[]}


def test_processing_queue_is_serial_and_bounded(client,monkeypatch):
    import threading
    import anonymiser.main as main
    original=main.analyze_document
    entered=threading.Event();release=threading.Event()
    running=0;peak=0
    def slow(*args):
        nonlocal running,peak
        running+=1;peak=max(peak,running);entered.set()
        assert release.wait(5)
        try:return original(*args)
        finally:running-=1
    monkeypatch.setattr(main,'analyze_document',slow)
    signin(client)
    try:
        first=submit(client).json()['id']
        assert entered.wait(3)
        assert wait_job(client,first,'processing')
        assert client.get(f'/api/documents/{first}').status_code==409
        rest=[submit(client).json()['id'] for _ in range(3)]
        assert submit(client).status_code==429
        statuses={j['id']:j['status'] for j in client.get('/api/jobs').json()['jobs']}
        assert statuses[first]=='processing'
        assert all(statuses[key]=='queued' for key in rest)
        # A queued upload can be cancelled without ever entering OCR.
        assert client.delete(f'/api/documents/{rest[-1]}',headers={'X-Anonymiser':'1'}).status_code==200
    finally:
        release.set()
    for key in [first,*rest[:-1]]:
        wait_job(client,key)
    assert peak==1
    assert len(client.get('/api/jobs').json()['jobs'])==3


def test_failed_job_is_visible_without_exposing_parser_errors(client,monkeypatch):
    import anonymiser.main as main
    def broken(*args):raise RuntimeError('private document content and password')
    monkeypatch.setattr(main,'analyze_document',broken)
    signin(client)
    key=submit(client).json()['id']
    job=wait_job(client,key,'failed')
    assert job['error']
    assert 'private document content' not in str(job)
    assert client.get(f'/api/documents/{key}').status_code==409
    assert client.delete(f'/api/documents/{key}',headers={'X-Anonymiser':'1'}).status_code==200
    assert client.get('/api/jobs').json()=={'jobs':[]}


def test_logout_during_processing_discards_result_and_queued_input(client,monkeypatch):
    import threading
    import anonymiser.main as main
    original=main.analyze_document
    entered=threading.Event();release=threading.Event();finished=threading.Event()
    calls=[]
    def slow(*args):
        calls.append(1);entered.set()
        assert release.wait(5)
        try:return original(*args)
        finally:finished.set()
    monkeypatch.setattr(main,'analyze_document',slow)
    signin(client)
    try:
        key=submit(client).json()['id']
        assert entered.wait(3)
        submit(client)
        assert client.post('/api/logout',headers={'X-Anonymiser':'1'}).status_code==200
    finally:
        release.set()
    assert finished.wait(3)
    signin(client)
    assert client.get('/api/jobs').json()=={'jobs':[]}
    assert client.get(f'/api/documents/{key}').status_code==404
    assert len(calls)==1


def test_async_upload_validation_and_review_page_validation(client):
    signin(client)
    assert client.post('/api/jobs',files={'file':('a.pdf',pdf())},data={'pdf_password':'x'*1025},headers={'X-Anonymiser':'1'}).status_code==422
    assert client.get('/api/jobs').json()=={'jobs':[]}
    key=submit(client).json()['id'];wait_job(client,key)
    doc=client.get(f'/api/documents/{key}').json()
    doc['selections'][0]['page']=999
    assert client.put(f'/api/documents/{key}/review',json={'selections':doc['selections']},headers={'X-Anonymiser':'1'}).status_code==422


def test_completed_async_jobs_expire(client,monkeypatch):
    import anonymiser.main as main
    signin(client)
    key=submit(client).json()['id'];wait_job(client,key)
    now=time.monotonic()
    monkeypatch.setattr(main.time,'monotonic',lambda:now+1801)
    assert client.get('/api/jobs').json()=={'jobs':[]}
    assert client.get(f'/api/documents/{key}').status_code==404
