"""Read only PDF attachments from messages explicitly labelled Countarc in Gmail."""
import base64
import hashlib
import os
import re
import secrets
import time
from urllib.parse import urlencode,quote
from werkzeug.utils import secure_filename
import customer_connections as cc
import customer_accountant as ca

SCOPE='https://www.googleapis.com/auth/gmail.readonly'
BASE='https://gmail.googleapis.com/gmail/v1/users/me/'
LABEL='Countarc'


def init(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS mail_auth(singleton INTEGER PRIMARY KEY,secret BLOB,expires REAL,cursor TEXT,status TEXT,next_at REAL);
    CREATE TABLE IF NOT EXISTS mail_imports(part TEXT PRIMARY KEY,document TEXT,status TEXT,created REAL);
    """)


def configured():
    return bool(os.getenv('GMAIL_CLIENT_ID') and os.getenv('GMAIL_CLIENT_SECRET'))


def start(owner,browser):
    if not configured():
        raise ValueError('Gmail is not configured.')
    state=secrets.token_urlsafe(32)
    verifier=secrets.token_urlsafe(48)
    with cc.registry() as c:
        c.execute('INSERT INTO oauth_states VALUES(?,?,?,?,?,?,?)',
                  (cc.state_hash(state),browser,owner,'gmail','',verifier,time.time()+600))
    return 'https://accounts.google.com/o/oauth2/v2/auth?'+urlencode(dict(
        client_id=os.environ['GMAIL_CLIENT_ID'],redirect_uri=cc.callback('gmail'),scope=SCOPE,
        response_type='code',access_type='offline',prompt='consent',state=state,code_challenge_method='S256',
        code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')))


def token(**fields):
    body=urlencode(dict(fields,client_id=os.environ['GMAIL_CLIENT_ID'],client_secret=os.environ['GMAIL_CLIENT_SECRET']))
    return cc.request_json('https://oauth2.googleapis.com/token',{'Content-Type':'application/x-www-form-urlencoded'},body.encode())


def connect(c,code,verifier):
    data=token(code=code,grant_type='authorization_code',redirect_uri=cc.callback('gmail'),code_verifier=verifier)
    if SCOPE not in data.get('scope','').split():
        raise ValueError('Gmail read permission required.')
    creds,expires=cc.token_data(data)
    with c:
        c.execute("INSERT OR REPLACE INTO mail_auth VALUES(1,?,?,'','queued',0)",(cc.seal(creds),expires))


def parts(part):
    if part.get('filename','').lower().endswith('.pdf'):
        yield part
    for sub in part.get('parts',[]):
        yield from parts(sub)


def fetch(c,row):
    creds=cc.unseal(row['secret'])
    if row['expires']<time.time()+120:
        creds,expires=cc.token_data(token(grant_type='refresh_token',refresh_token=creds['refresh_token']),creds)
        with c:
            c.execute('UPDATE mail_auth SET secret=?,expires=?',(cc.seal(creds),expires))
    def read(path):
        return cc.request_json(BASE+path,{'Authorization':'Bearer '+creds['access_token']})
    args=dict(q='label:Countarc has:attachment filename:pdf',maxResults=5)
    if row['cursor']:
        args['pageToken']=row['cursor']
    labels=[l['id'] for l in read('labels')['labels'] if l.get('name')==LABEL]
    if len(labels)!=1:
        raise ValueError('Create the Countarc label in Gmail.')
    args['labelIds']=labels[0]
    page=read('messages?'+urlencode(args))
    for item in page.get('messages',[]):
        url='messages/'+quote(item['id'],safe='')
        message=read(url+'?format=full')
        if labels[0] not in message.get('labelIds',[]) or message['id']!=item['id']:
            continue
        for part in parts(message['payload']):
            body=part['body']
            key=ca.digest([item['id'],part.get('partId'),body.get('attachmentId'),part['filename']])
            if c.execute('SELECT 1 FROM mail_imports WHERE part=?',(key,)).fetchone():
                continue
            raw=b''
            if 0<body.get('size',0)<=8000000:
                data=read(url+'/attachments/'+quote(body['attachmentId'],safe='')) if body.get('attachmentId') else body
                encoded=data['data']
                raw=base64.urlsafe_b64decode(encoded+'='*(-len(encoded)%4))
            digest=hashlib.sha256(raw).hexdigest()
            status='unsupported'
            with c:
                if raw.startswith(b'%PDF-') and len(raw)==body.get('size') and len(raw)<=8000000:
                    name=(secure_filename(part['filename'][:-4])[:160] or 'Invoice')+'.pdf'
                    status='duplicate' if c.execute('SELECT 1 FROM documents WHERE id=?',(digest,)).fetchone() else 'imported'
                    c.execute('INSERT OR IGNORE INTO documents VALUES(?,?,?,?,?,?)',
                              (digest,name,'bill',cc.seal({'data':base64.b64encode(raw).decode()}),len(raw),time.time()))
                c.execute('INSERT INTO mail_imports VALUES(?,?,?,?)',(key,digest,status,time.time()))
    next_page=page.get('nextPageToken','')
    with c:
        c.execute('UPDATE mail_auth SET status=?,cursor=?,next_at=?',
                  ('scanning' if next_page else 'current',next_page,time.time()+(30 if next_page else 900)))


def sync(c):
    if not ca.exists(c,'mail_auth'):
        return
    p=ca.permission(c)
    row=c.execute('SELECT * FROM mail_auth WHERE next_at<=?',(time.time(),)).fetchone()
    if not p or not p[0] or not row:
        return
    try:
        fetch(c,row)
    except Exception:
        with c:
            c.execute("UPDATE mail_auth SET status='check label or reconnect',cursor='',next_at=?",(time.time()+900,))
