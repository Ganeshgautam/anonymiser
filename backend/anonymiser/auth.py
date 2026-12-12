import base64
import hashlib
import hmac
import secrets
import time


def password_hash(password):
    salt=secrets.token_bytes(16)
    digest=hashlib.pbkdf2_hmac('sha256',password.encode(),salt,600000)
    return 'pbkdf2_sha256$'+base64.b64encode(salt).decode()+'$'+base64.b64encode(digest).decode()


def check_password(password, encoded):
    try:
        scheme,salt,expected=encoded.split('$')
        if scheme != 'pbkdf2_sha256':
            return False
        digest=hashlib.pbkdf2_hmac('sha256',password.encode(),base64.b64decode(salt),600000)
        return hmac.compare_digest(digest,base64.b64decode(expected))
    except (ValueError,TypeError):
        return False


def token(secret):
    payload=f'{int(time.time())+28800}:{secrets.token_hex(16)}'
    return payload+':'+hmac.new(secret,payload.encode(),'sha256').hexdigest()


def verify_token(value,secret):
    try:
        payload,signature=value.rsplit(':',1)
        return int(payload.split(':')[0])>time.time() and hmac.compare_digest(signature,hmac.new(secret,payload.encode(),'sha256').hexdigest())
    except (ValueError,AttributeError,TypeError):
        return False


if __name__ == '__main__':
    import getpass
    print(password_hash(getpass.getpass('Application password: ')))
