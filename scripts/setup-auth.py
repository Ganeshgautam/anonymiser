"""Interactive setup: user enters credentials directly in the guest console."""
import getpass
import os
from pathlib import Path
from anonymiser.auth import password_hash

password=getpass.getpass('Choose anonymiser password (minimum 12 characters): ')
if len(password)<12:
    raise SystemExit('Password must contain at least 12 characters')
if password!=getpass.getpass('Repeat password: '):
    raise SystemExit('Passwords did not match')
path=Path('/etc/anonymiser.env')
fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
with os.fdopen(fd,'w') as stream:
    stream.write("ANON_USERNAME=admin\nANON_PASSWORD_HASH='"+password_hash(password)+"'\nANON_SECURE_COOKIE=true\nANON_NLP=true\nANON_OCR=hybrid\nANON_PADDLE_MODELS=/opt/anonymiser/models/paddle\nANON_RETENTION_SECONDS=1800\n")
print('Password configured. No plaintext password was saved.')
