"""Single-owner, file-only workspace. Never imported by the hosted service."""
import hashlib
import hmac
import os
from pathlib import Path
import secrets
import threading
import time
import webbrowser

from cryptography.fernet import Fernet
from flask import request, session, abort, redirect, render_template_string
from werkzeug.serving import make_server

ORIGIN = 'http://127.0.0.1:8083'
LOCAL_OWNER = hashlib.sha256(b'Countarc private desktop owner v1').hexdigest()
LOGIN = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Countarc · Private tax workspace</title><link rel="stylesheet" href="/static/workspace.css">
<main><section class="card login"><img src="/brand/logo.svg" width="160" alt="Countarc">
<h1>Private tax workspace</h1><p>Enter the access key shown in the Countarc window on this computer.</p>
<form method="post" action="/unlock"><input type="hidden" name="csrf" value="{{session.csrf}}">
<label>Access key<input name="key" type="password" autocomplete="off" autofocus required></label>
<button>Open my books</button></form></section></main></html>"""


def build(root, password):
    if len(password)<24:
        raise ValueError('Use a random local session key.')
    if os.getenv('DATABASE_URL') or os.getenv('K_SERVICE'):
        raise RuntimeError('Start desktop in a separate local environment without cloud database settings.')
    root=Path(root)
    if root.is_symlink():
        raise RuntimeError('Desktop data directory must not be a symbolic link.')
    root.mkdir(mode=0o700,exist_ok=True)
    if os.name!='nt' and (root.stat().st_uid!=os.getuid() or root.stat().st_mode & 0o077):
        raise RuntimeError('Use a private directory owned by the current user.')
    store=root/'workspace'
    keyfile=root/'workspace.key'
    if not keyfile.exists():
        if store.exists():
            raise RuntimeError('Restore the missing workspace key from your backup.')
        with os.fdopen(os.open(keyfile,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'wb') as out:
            out.write(Fernet.generate_key())
    if keyfile.is_symlink() or (os.name!='nt' and keyfile.stat().st_mode & 0o077):
        raise RuntimeError('The workspace key must be private.')
    for k in list(os.environ):
        if k.startswith(('COUNTARC_', 'SHOPIFY_', 'GEMINI_', 'PLAID_', 'GOOGLE_', 'WAVE_', 'XERO_', 'QBO_')):
            os.environ.pop(k)
    os.environ.update(COUNTARC_CUSTOMER_DATA=str(store),COUNTARC_TOKEN_KEY=keyfile.read_text(),
                      COUNTARC_SESSION_KEY=secrets.token_urlsafe(48),COUNTARC_PUBLIC_URL=ORIGIN)
    import customer_connections as cc
    from customer_portal import create_app
    app=create_app()
    app.config['COUNTARC_DESKTOP']=True
    app.config.update(REFERRER_POLICY='same-origin',SESSION_COOKIE_NAME='countarc_desktop',SESSION_COOKIE_SAMESITE='Strict')
    with cc.registry() as c:
        c.execute("INSERT OR IGNORE INTO customers VALUES(?,?,?)",(LOCAL_OWNER,'desktop@localhost',0))
    with cc.tenant(LOCAL_OWNER) as c:
        if c.execute('SELECT 1 FROM connections').fetchone():
            raise RuntimeError('Desktop supports a separate file-only workspace.')
    @app.context_processor
    def mode():
        return dict(desktop=True)

    @app.post('/unlock')
    def unlock():
        if not hmac.compare_digest(password.encode(),request.form.get('key','').encode()):
            abort(403)
        session.clear()
        session.update(owner=LOCAL_OWNER,browser=secrets.token_urlsafe(32),csrf=secrets.token_urlsafe(32))
        return redirect('/app')

    @app.before_request
    def local_only():
        if request.host!='127.0.0.1:8083' or request.remote_addr!='127.0.0.1':
            abort(403)
        if request.method=='POST' and request.headers.get('Origin',ORIGIN)!=ORIGIN:
            abort(403)
        if request.path in ('/','/login','/register'):
            return redirect('/app') if session.get('owner')==LOCAL_OWNER else render_template_string(LOGIN)
        if request.endpoint in ('static','workspace.brand_asset','unlock'):
            return
        if session.get('owner')!=LOCAL_OWNER:
            return redirect('/')
        if request.path in ('/app/connections','/advanced'):
            return redirect('/app/documents')
        if request.path not in ('/logout','/app','/close/import') and not request.path.startswith(('/app/','/close/')):
            abort(404)

    @app.after_request
    def local_headers(response):
        response.headers['Content-Security-Policy']="default-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'none'; script-src 'none'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        return response
    return app


def main():
    password=secrets.token_urlsafe(24)
    app=build(Path.home()/'.countarc-desktop',password)
    server=make_server('127.0.0.1',8083,app,threaded=True)
    import customer_connections as cc
    import customer_accountant as ca
    import supplier_books as sb
    import workspace
    stop=threading.Event()
    def work():
        while not stop.is_set():
            try:
                with cc.lock(LOCAL_OWNER),cc.tenant(LOCAL_OWNER) as c:
                    workspace.init(c)
                    if sb.active(c):
                        began=time.time()
                        ca.run(c)
                        sb.process(c)
                        import controller
                        controller.run(c)
                        with c:
                            c.execute("INSERT OR REPLACE INTO worker_status VALUES(1,?,?,'reviewed')",(began,time.time()))
                            c.execute('INSERT OR REPLACE INTO worker_success VALUES(1,?)',(time.time(),))
                            c.execute('DELETE FROM work_requests WHERE requested<=?',(began,))
            except Exception as exc:
                print('Local review failed:',type(exc).__name__,flush=True)
            stop.wait(60)
    worker=threading.Thread(target=work,daemon=True)
    worker.start()
    print(f'Countarc · {ORIGIN}\nAccess key: {password}\nKeep this window open. Press Ctrl+C to stop.',flush=True)
    try:
        webbrowser.open(ORIGIN)
        server.serve_forever()
    finally:
        stop.set()
        server.server_close()
        worker.join(20)


if __name__=='__main__':
    main()
