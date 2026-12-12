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
