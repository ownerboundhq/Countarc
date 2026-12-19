"""Customer workspace: one identity, evidence store and accountant engine."""
import base64
import hashlib
import json
import os
import time
from datetime import date
from pathlib import Path
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, Response, send_from_directory
import customer_connections as cc
import customer_accountant as ca
import file_imports as fi
import supplier_books as sb
import supplier_control as sc
import collections_work as cw

web = Blueprint('workspace', __name__)


def owner():
    if not session.get('owner'):
        abort(401)
    return session['owner']


def init(c):
    ca.init(c)
    sb.init(c)
    cw.init(c)
    c.executescript('''CREATE TABLE IF NOT EXISTS business_profile(
      singleton INTEGER PRIMARY KEY CHECK(singleton=1),name TEXT NOT NULL,country TEXT NOT NULL,
      currency TEXT NOT NULL,year_end TEXT NOT NULL,updated REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS setup_progress(
      singleton INTEGER PRIMARY KEY CHECK(singleton=1),step INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS business_details(
      singleton INTEGER PRIMARY KEY CHECK(singleton=1),business_type TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS worker_success(
      singleton INTEGER PRIMARY KEY CHECK(singleton=1),finished REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS business_memory(
      id TEXT PRIMARY KEY,note TEXT NOT NULL,created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS documents(
      id TEXT PRIMARY KEY,name TEXT NOT NULL,kind TEXT NOT NULL,content BLOB NOT NULL,
      size INTEGER NOT NULL,created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS work_requests(
      singleton INTEGER PRIMARY KEY CHECK(singleton=1),requested REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS worker_status(
      singleton INTEGER PRIMARY KEY CHECK(singleton=1),started REAL NOT NULL,finished REAL,state TEXT NOT NULL);''')


def queue(c):
    with c:
        c.execute('INSERT OR REPLACE INTO work_requests VALUES(1,?)', (time.time(),))


def ai_available():
    from model_runtime import available
    return available()


@web.get('/')
def landing():
    if session.get('owner'):
        return redirect('/app')
    return prepare_global()


@web.get('/prepare')
def prepare_global():
    page = Path(__file__).with_name('index.html').read_text(encoding='utf-8')
    # The same marketing page works on Pages and the hosted application.
    return Response(page.replace('<!-- hosted-links -->', '<a href="/app">Workspace</a>' if session.get('owner') else '<a href="/login">Sign in</a>'), mimetype='text/html')


@web.get('/login')
@web.get('/register')
def login():
    if session.get('owner'):
        return redirect('/app')
    from firebase_login import config
    return render_template('login.html', configured=cc.configured('google'), firebase=config(), csrf=session['csrf'])


@web.post('/login/firebase')
def firebase_sign_in():
    import secrets
    from firebase_login import verify
    from google.auth.exceptions import GoogleAuthError
    try:
        claims = verify(request.form.get('token'))
    except (GoogleAuthError, ValueError, KeyError, TypeError):
        flash('Sign-in could not be completed. Please try again.')
        return redirect('/login')
    user = cc.register_identity(claims)
    session.clear()
    session.update(owner=user, browser=secrets.token_urlsafe(32), csrf=secrets.token_urlsafe(32))
    session.permanent = True
    return redirect('/app')


@web.get('/brand/<path:filename>')
def brand_asset(filename):
    return send_from_directory(Path(__file__).with_name('brand'), filename)


@web.get('/app')
@web.get('/app/<section>')
def workspace(section='overview'):
    if not session.get('owner'):
        return redirect('/login')
    if section not in ('overview', 'connections', 'documents', 'work', 'settings', 'approvals', 'payables', 'reports', 'setup'):
        abort(404)
    user = owner()
    with cc.lock(user), cc.tenant(user) as c:
        init(c)
        profile = c.execute('SELECT * FROM business_profile WHERE singleton=1').fetchone()
        permission = ca.permission(c)
        progress = c.execute('SELECT step FROM setup_progress WHERE singleton=1').fetchone()
        if section == 'setup' or (section == 'overview' and not (permission and permission[0]) and (not profile or (progress and progress[0] < 4))):
            # Existing activated customers keep their workspace; new customers resume setup.
            if permission and permission[0] and not progress:
                return redirect('/app')
            step = progress[0] if progress else (2 if profile else 1)
            if step == 4:
                return redirect('/app')
            if not profile:
                step = 1
            states = dict(c.execute('SELECT provider,state FROM connections'))
            pending = c.execute("SELECT choices,expires FROM pending_companies WHERE provider='xero'").fetchone()
            choices = json.loads(pending[0]) if pending and pending[1] > time.time() else []
            history = c.execute('SELECT start_date FROM customer_settings WHERE singleton=1').fetchone()
            import customer_shopify as cs
            return render_template('setup.html', section='setup', step=step, profile=dict(profile) if profile else None,
                states=states, choices=choices, sources=fi.active(c), csrf=session['csrf'],
                business_type=(c.execute('SELECT business_type FROM business_details WHERE singleton=1').fetchone() or ['retail'])[0],
                providers={p:cc.configured(p) for p in cc.OAUTH}, shopify_configured=cs.configured(),
                bank=bool(os.getenv('PLAID_CLIENT_ID') and os.getenv('PLAID_SECRET')),
                ai_available=ai_available(), today=date.today().isoformat(),
                start=history[0] if history else date.today().replace(day=1).isoformat())
        # Invalidate old work immediately if source evidence changed or went stale.
        if permission and permission[0]:
            goals = ca.discover(c, date.today())
            if goals is not None:
                ca.synchronize(c, goals)
        summary = ca.overview(c)
        connections = [dict(r) for r in c.execute('SELECT provider,state,detail FROM connections ORDER BY provider')]
        syncs = {r[0]: r[1] for r in c.execute('SELECT provider,last_success FROM source_sync')}
        work = [dict(r) for r in c.execute("SELECT id,role,kind,state,detail,updated FROM customer_objectives WHERE state<>'inactive' ORDER BY updated DESC LIMIT 100")]
        collections = cw.current(c) if section=="work" else None
        control = sc.summary(c,section=='payables') if section in ('payables','reports') and sb.active(c) else None
        supplier = sb.view(c) if section in ("documents","approvals") else None
        documents = [dict(r) for r in c.execute('SELECT id,name,kind,size,created FROM documents ORDER BY created DESC')]
        memory = [dict(r) for r in c.execute('SELECT id,note,created FROM business_memory ORDER BY created DESC')]
        history = c.execute('SELECT start_date FROM customer_settings WHERE singleton=1').fetchone()
        worker = c.execute('SELECT * FROM worker_status WHERE singleton=1').fetchone()
        last_success = c.execute('SELECT finished FROM worker_success WHERE singleton=1').fetchone()
        sources = fi.active(c)
        reports = fi.reports(c)
        import payables
        payable_summary = payables.summary(c)
        import writeback
        approvals = writeback.candidates(c)
        approval_history = writeback.status(c)
        import month_close
        close_reports = month_close.reports(c)
        maps = dict(c.execute('SELECT source,account FROM file_bank_map')) if ca.exists(c, 'file_bank_map') else {}
    import customer_shopify as cs
    page = {'approvals':'approvals.html','payables':'payables.html','reports':'reports.html'}.get(section,'workspace.html')
    return render_template(page, section=section, profile=dict(profile) if profile else None,
        collections=collections, control=control, supplier=supplier, summary=summary, connections=connections, syncs=syncs, work=work, documents=documents,
        memory=memory, start=history[0] if history else date.today().replace(day=1).isoformat(),
        today=date.today().isoformat(), csrf=session['csrf'], providers={p:cc.configured(p) for p in cc.OAUTH},
        shopify_configured=cs.configured(), ai_available=ai_available(), worker=dict(worker) if worker else None,
        last_success=time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(last_success[0])) if last_success else None,
        sources=sources, reports=reports, maps=maps, payables=payable_summary, approvals=approvals, approval_history=approval_history, close_reports=close_reports)


@web.post('/app/setup')
def setup_action():
    user = owner()
    action = request.form.get('action')
    with cc.lock(user), cc.tenant(user) as c:
        init(c)
        profile = c.execute('SELECT * FROM business_profile WHERE singleton=1').fetchone()
        progress = c.execute('SELECT step FROM setup_progress WHERE singleton=1').fetchone()
        permission = ca.permission(c)
        if (progress and progress[0] == 4) or (permission and permission[0] and not progress):
            return redirect('/app')
        step = progress[0] if progress else (2 if profile else 1)
        if action == 'business' and step == 1:
            name = request.form.get('name', '').strip()
            if not 1 <= len(name) <= 160 or any(ord(ch) < 32 for ch in name):
                flash('Please enter your business name.')
                return redirect('/app/setup')
            try:
                year_end = request.form['year_end']
                date.fromisoformat('2000-' + year_end)
                start = date.fromisoformat(request.form['start'])
                business_type = request.form['business_type']
                if (start > date.today() or request.form.get('country') != 'CA'
                    or request.form.get('currency') != 'CAD'
                    or business_type not in ('retail','wholesale','services','manufacturing','other')):
                    raise ValueError()
            except (KeyError, ValueError):
                flash('Check your business details and dates. This beta supports Canada and CAD.')
                return redirect('/app/setup')
            c.execute('INSERT OR REPLACE INTO business_profile VALUES(1,?,?,?,?,?)',
                      (name, 'CA', 'CAD', year_end, time.time()))
            c.execute('INSERT OR REPLACE INTO business_details VALUES(1,?)', (business_type,))
            c.execute('INSERT OR REPLACE INTO customer_settings VALUES(1,?)', (start.isoformat(),))
            step = 2
        elif action == 'back' and step in (2, 3):
            step -= 1
        elif action == 'next' and profile and step == 2:
            step = 3
        elif action == 'activate' and profile and step == 3:
            history = c.execute('SELECT start_date FROM customer_settings WHERE singleton=1').fetchone()
            if not history:
                return redirect('/app/setup')
            start = date.fromisoformat(history[0])
            ai = request.form.get('ai') == 'yes'
            if ai and not ai_available():
                flash('AI is not available yet. You can still start record checks.')
                return redirect('/app/setup')
            c.execute('INSERT OR REPLACE INTO customer_settings VALUES(1,?)', (start.isoformat(),))
            c.execute("UPDATE connections SET next_at=0 WHERE state IN ('ready','retry','queued')")
            ca.configure(c, True, ai)
            queue(c)
            step = 4
        else:
            return redirect('/app/setup')
        c.execute('INSERT OR REPLACE INTO setup_progress VALUES(1,?)', (step,))
        c.commit()
    if step == 4:
        flash('Record checks are active. We will review available records and show the results here.')
        return redirect('/app')
    return redirect('/app/setup')


@web.post('/app/settings')
def settings():
    name = request.form.get('name', '').strip()
    year_end = request.form.get('year_end', '12-31')
    try:
        date.fromisoformat('2000-' + year_end)
        start = date.fromisoformat(request.form['start'])
        if not 1 <= len(name) <= 160 or start > date.today():
            raise ValueError()
    except (ValueError, KeyError):
        abort(400, 'Enter a business name and valid dates.')
    with cc.lock(owner()), cc.tenant(owner()) as c:
        init(c)
        c.execute('INSERT OR REPLACE INTO business_profile VALUES(1,?,?,?,?,?)', (name, 'CA', 'CAD', year_end, time.time()))
        c.execute('INSERT OR REPLACE INTO customer_settings VALUES(1,?)', (start.isoformat(),))
        c.execute("UPDATE connections SET next_at=0 WHERE state IN ('ready','retry','queued')")
        queue(c)
    flash('Business settings saved.')
    return redirect('/app/connections')


@web.post('/app/activate')
def activate():
    with cc.lock(owner()), cc.tenant(owner()) as c:
        init(c)
        active = request.form.get('active') == 'yes'
        if active and not c.execute('SELECT 1 FROM business_profile').fetchone():
            flash('Add your business details first.')
            return redirect('/app/settings')
        ai = request.form.get('ai') == 'yes'
        if ai and not ai_available():
            abort(409, 'AI is not connected yet. You can still activate rules-based accounting.')
        ca.configure(c, active, ai)
        queue(c)
    flash('Countarc activated.' if active else 'Countarc paused.')
    return redirect('/app')


@web.post('/app/import')
def import_records():
    try:
        source = request.form['source']
        raw = request.files['file'].read(fi.LIMIT + 1)
        with cc.lock(owner()), cc.tenant(owner()) as c:
            init(c)
            fi.upload(c, source, raw, request.form.get('confirmed') == 'yes', request.form.get('signed') == 'yes')
            # Deterministic work can finish in this request. AI runs only in the worker.
            permission = ca.permission(c)
            if permission and not permission[1]:
                ca.run(c)
            queue(c)
    except (ValueError, KeyError, ArithmeticError, UnicodeError) as exc:
        flash(str(exc)[:240])
        return redirect('/app/documents')
    flash('Records imported. Records is available in your workspace.')
    return redirect('/app/work')


@web.post('/app/map')
def map_files():
    import sqlite3
    try:
        with cc.lock(owner()), cc.tenant(owner()) as c:
            fi.mapping(c, request.form['source'], request.form['account'])
            queue(c)
    except (KeyError, ValueError, sqlite3.IntegrityError):
        abort(400, 'Choose a statement and its matching accounting account.')
    return redirect('/app/documents')


@web.post('/app/documents')
def upload_document():
    upload = request.files.get('file')
    if not upload:
        abort(400, 'Choose a document.')
    raw = upload.read(fi.LIMIT + 1)
    if not raw or len(raw) > fi.LIMIT:
        abort(400, 'Documents must be between 1 byte and 8 MB.')
    from werkzeug.utils import secure_filename
    name = secure_filename(upload.filename or '')[:180]
    if Path(name).suffix.lower() not in ('.pdf', '.png', '.jpg', '.jpeg', '.csv', '.eml'):
        abort(400, 'Use a PDF, image, CSV or email file.')
    kind = request.form.get('kind', 'receipt')
    if kind not in ('receipt', 'bill', 'statement', 'email'):
        abort(400)
    key = hashlib.sha256(raw).hexdigest()
    with cc.lock(owner()), cc.tenant(owner()) as c:
        init(c)
        c.execute('INSERT OR IGNORE INTO documents VALUES(?,?,?,?,?,?)', (key, name, kind, cc.seal({'data':base64.b64encode(raw).decode()}), len(raw), time.time()))
        queue(c)
        if kind in ('receipt','bill') and sb.active(c):
            sb.process(c,limit=1)
            flash('Document saved. Check the supplier journal for draft entries.')
            return redirect('/app/approvals')
    flash('Document saved. No expense or tax claim was posted.')
    return redirect('/app/documents')


@web.get('/app/documents/<key>')
def download_document(key):
    with cc.tenant(owner()) as c:
        init(c)
        row = c.execute('SELECT name,content FROM documents WHERE id=?', (key,)).fetchone()
    if not row:
        abort(404)
    return Response(base64.b64decode(cc.unseal(row[1])['data']), mimetype='application/octet-stream',
        headers={'Content-Disposition':'attachment; filename="' + row[0] + '"'})


@web.post('/app/memory')
def save_memory():
    note = request.form.get('note', '').strip()
    if not 1 <= len(note) <= 2000:
        abort(400, 'Enter a note of up to 2,000 characters.')
    with cc.lock(owner()), cc.tenant(owner()) as c:
        init(c)
        c.execute('INSERT OR IGNORE INTO business_memory VALUES(?,?,?)', (hashlib.sha256(note.encode()).hexdigest(), note, time.time()))
    flash('Business note saved. Posting permissions are managed separately.')
    return redirect('/app/settings')


@web.get('/app/workpapers.json')
def workpapers():
    with cc.lock(owner()), cc.tenant(owner()) as c:
        return jsonify(fi.reports(c))


@web.get('/healthz')
def health():
    return jsonify(status='ok', application='countarc')


@web.get('/readyz')
def readiness():
    # Keep liveness independent of the database; deployment requires readiness.
    try:
        with cc.registry() as database:
            database.execute('SELECT 1').fetchone()
        from firebase_login import config
        if not (config() or cc.configured('google')):
            return jsonify(status='unavailable',component='authentication'),503
    except Exception as exc:
        print(json.dumps(dict(severity='ERROR',event='readiness_failed',error_type=type(exc).__name__)),flush=True)
        return jsonify(status='unavailable',component='database'),503
    return jsonify(status='ready',application='countarc')


@web.get('/app-config.js')
def app_config():
    return Response('window.COUNTARC_APP_URL=location.origin;', mimetype='text/javascript')


@web.post('/internal/cycle')
def scheduled_cycle():
    # Cloud Scheduler uses a Google-signed identity token, never a URL secret.
    from google.oauth2 import id_token
    from google.auth.transport.requests import Request
    bearer = request.headers.get('Authorization', '')
    expected = os.getenv('COUNTARC_SCHEDULER_EMAIL')
    if not expected or not bearer.startswith('Bearer '):
        abort(401)
    try:
        claims = id_token.verify_oauth2_token(bearer[7:], Request(), os.environ['COUNTARC_PUBLIC_URL'])
        if claims.get('email') != expected or claims.get('email_verified') is not True:
            abort(403)
    except ValueError:
        abort(403)
    from customer_sync import cycle
    result = cycle()
    return jsonify(result), (503 if result['failed'] else 200)



@web.post('/app/supplier/<key>')
def supplier_action(key):
    with cc.lock(owner()), cc.tenant(owner()) as c:
        init(c)
        try:
            if request.form.get('action') == 'reverse':
                sb.reverse(c,key,request.form.get('reason',''))
                flash('Reversal recorded in Countarc. The original remains in the journal.')
            else:
                sb.review(c,key,request.form)
                flash('Recorded in Countarc.' if request.form.get('action')=='record' else 'Review the proposed entry below.')
        except ValueError as exc:
            flash(str(exc)[:240])
    return redirect('/app/approvals#bill-'+key)


@web.get('/app/supplier.json')
def supplier_export():
    with cc.lock(owner()), cc.tenant(owner()) as c:
        init(c)
        if not sb.active(c):
            abort(403)
        rows = sc.journals(c)
        response = jsonify(currency='CAD',unit='cents',positive='debit',negative='credit',
                           journal=sorted(rows,key=lambda x:x['recorded_at']))
        response.headers['Content-Disposition']='attachment; filename="countarc-supplier-journal.json"'
        response.headers['Cache-Control']='no-store'
        return response


@web.post('/app/supplier-control')
def supplier_control():
    action = request.form.get('action')
    with cc.lock(owner()), cc.tenant(owner()) as c:
        init(c)
        if not sb.active(c):
            abort(403)
        try:
            if action=='preview':
                proposal=sc.proposal(c,request.form)
                return render_template('allocation.html', proposal=proposal,
                    revision=ca.digest(proposal),section='payables',csrf=session['csrf'])
            actions={'record':(sc.settle,'Payment applied to the supplier journal.'),
                     'due':(sc.set_due,'Due date updated.'),
                     'undo':(sc.undo,'Payment reversed. Invoice balances restored.'),
                     'period':(sc.period,'Supplier period control updated.')}
            if action not in actions:
                abort(400)
            execute,message=actions[action]
            execute(c,request.form)
            flash(message)
        except ValueError as exc:
            flash(str(exc)[:200])
    return redirect('/app/reports' if action=='period' else '/app/payables')


@web.get('/app/supplier.csv')
def supplier_csv():
    import csv,io
    with cc.lock(owner()),cc.tenant(owner()) as c:
        init(c)
        if not sb.active(c):
            abort(403)
        records=sc.journals(c)
    output=io.StringIO(newline='')
    writer=csv.writer(output)
    writer.writerow(['Effective date','Entry','Reference','Account','Debit CAD','Credit CAD'])
    for r in records:
        for account,n in r['lines']:
            amount=str(abs(n)//100)+'.'+str(abs(n)%100).zfill(2)
            writer.writerow([r.get('date') or r['fields']['date'],r['kind'],r.get('id') or r['document'],
                             account,amount if n>0 else '',amount if n<0 else ''])
    return Response(output.getvalue(),mimetype='text/csv',headers={
        'Content-Disposition':'attachment; filename="countarc-supplier-ledger.csv"','Cache-Control':'no-store'})


@web.post('/app/collections')
def collection_action():
    with cc.lock(owner()),cc.tenant(owner()) as c:
        init(c)
        try:
            cw.record(c,request.form)
            flash('Follow-up updated. No message sent.')
        except ValueError as exc:
            flash(str(exc)[:200])
    return redirect('/app/work')
