"""Authenticated operational workflows shared by the desktop and hosted workspace."""
from flask import Blueprint, session, request, abort, flash, redirect, render_template, jsonify, current_app
import sqlite3
import customer_connections as cc
import customer_accountant as ca
import controller as ctl
import canada
import file_imports as fi
import invoice_mail as mail
import subscriptions as billing
import wave_post as wave
from workspace import owner, init, queue

finance=Blueprint('finance',__name__)


def desktop():
    return current_app.config.get('COUNTARC_DESKTOP',False)


def hosted():
    if desktop():
        abort(404)


def setup(c):
    init(c)
    ctl.init(c)
    mail.init(c)
    billing.init(c)
    wave.init(c)


def active(c):
    p=ca.permission(c)
    return p and p[0] and c.execute("SELECT 1 FROM business_profile WHERE currency='CAD'").fetchone()


def charts(result):
    return {a['id']:a['name'] for r in result['months'] for a in r['accounts']}


@finance.get('/app/finance')
def home():
    user=owner()
    with cc.lock(user),cc.tenant(user) as c:
        setup(c)
        report=ctl.run(c)
        if not report:
            flash('Set up your CAD business and activate Countarc first.')
            return redirect('/app')
        config=ctl.inputs(c)
        feed=fi.active(c)
        sources=[s for s in feed if s.startswith('bank:')]
        mail_status=c.execute('SELECT status FROM mail_auth').fetchone()
        counts=dict(c.execute('SELECT status,COUNT(*) FROM mail_imports GROUP BY status'))
        billing_on=not desktop() and billing.ready()
        state=None
        if billing_on:
            try:
                state=billing.refresh(c)
            except Exception:
                state='unavailable'
        return render_template('finance.html',section='finance',csrf=session['csrf'],r=report,
            gst_drafts=canada.ledger_draft(c,report),config=config,sources=sources,chart=charts(report),headers=canada.HEADERS,
            mail_ready=not desktop() and mail.configured(),mail_status=mail_status,counts=counts,
            billing_on=billing_on,billing_state=state,wave_choices=wave.choices(c) if not desktop() else {},
            receipts=c.execute('SELECT document,state,receipt FROM wave_postings').fetchall())


@finance.get('/app/finance.json')
def export():
    user=owner()
    with cc.lock(user),cc.tenant(user) as c:
        setup(c)
        if not active(c):
            abort(403)
        data=ctl.inputs(c)
        work=ctl.run(c)
        events=[dict(row) for row in c.execute('SELECT * FROM close_events ORDER BY seq')]
        response=jsonify(currency='CAD',units='cents',workpapers=work,close_history=events,gst_drafts=canada.ledger_draft(c,work),
                         gst=data['gst'],payroll=data['payroll'])
        response.headers['Content-Disposition']='attachment; filename="countarc-workpapers.json"'
        return response


@finance.post('/app/finance')
def action():
    user=owner()
    form=request.form
    op=form.get('action')
    if op in ('checkout','portal','gmail','remove_mail','wave','preview_wave','post_wave'):
        hosted()
    with cc.lock(user),cc.tenant(user) as c:
        setup(c)
        if not active(c):
            abort(403)
        try:
            if op in ('checkout','portal'):
                return redirect(billing.session_url(c,user,op=='portal'),303)
            if op=='gmail':
                if form.get('consent')!='yes':
                    raise ValueError('Review the Gmail read permission.')
                return redirect(mail.start(user,session['browser']))
            if op=='remove_mail':
                with c:
                    c.execute('DELETE FROM mail_auth')
                flash('Local Gmail credentials removed. You can revoke Google access in your Google account.')
            elif op=='wave':
                row=wave.connection(c)
                if not row or form['document'] not in wave.choices(c):
                    raise ValueError('Check your Wave connection and the paid expense.')
                return render_template('wave_review.html',chart=wave.accounts(c,row),document=form['document'],
                                       section='finance',csrf=session['csrf'])
            elif op=='preview_wave':
                candidate=wave.preview(c,form)
                return render_template('wave_review.html',candidate=candidate,revision=ca.digest(candidate),
                                       section='finance',csrf=session['csrf'])
            elif op=='post_wave':
                wave.post(c,form)
                flash('Wave returned a receipt. Verify the entry in Wave before closing.')
            elif op=='decision':
                ctl.decision(c,form)
                flash('Review recorded. The earlier close remains in the archive.')
            elif op in canada.HEADERS:
                canada.upload(c,op,request.files['file'].read(fi.LIMIT+1),form)
                flash('Workpaper prepared. No filing or payment was made.')
            elif op=='gst_account':
                line=form['line']
                key=form['account']
                eligible={'101':('income',),'103':('liability',),'106':('asset','liability')}
                matches=[a for m in ctl.run(c)['months'] for a in m['accounts'] if a['id']==key]
                if not matches or form.get('confirmed')!='yes' or matches[-1]['type'] not in eligible.get(line,()):
                    raise ValueError('Check the source account type and confirm its exclusive use.')
                a=matches[-1]
                ctl.save(c,'gst_account',key,dict(line=line,name=a['name'],type=a['type']))
            elif op in ('bank','class'):
                account=form['account']
                name=charts(ctl.run(c)).get(account)
                if not name:
                    raise ValueError('Account no longer present.')
                if op=='bank':
                    source=form['source']
                    if not source.startswith('bank:') or source not in fi.active(c):
                        raise ValueError('Choose a bank statement.')
                    if any(k!=account and b.get('source')==source for k,b in ctl.inputs(c)['bank'].items()):
                        raise ValueError('Statement already mapped. Clear the previous mapping first.')
                    ctl.save(c,op,account,dict(name=name,source=source))
                else:
                    if form['group'] not in ('operating','investing','financing'):
                        raise ValueError('Choose a cash flow classification.')
                    ctl.save(c,op,account,dict(name=name,group=form['group']))
                queue(c)
            elif op=='clear':
                if form['kind'] not in ('bank','class','gst_account'):
                    abort(400)
                ctl.save(c,form['kind'],form['account'],{})
            else:
                abort(400)
        except (ValueError,KeyError,ArithmeticError,sqlite3.IntegrityError) as exc:
            flash(str(exc)[:180] if type(exc)==ValueError else 'Review the input and current source status.')
        except Exception:
            flash('Provider unavailable. Check the connection and any existing transaction before proceeding.')
    return redirect('/app/finance')


@finance.get('/oauth/gmail/callback')
def callback():
    hosted()
    user=owner()
    try:
        state=cc.consume('gmail',request.args.get('state'),session['browser'],user)
        with cc.lock(user),cc.tenant(user) as c:
            setup(c)
            if not active(c):
                abort(403)
            mail.connect(c,request.args['code'],state['verifier'])
            queue(c)
        flash('Gmail connected. The worker will check the Countarc label.')
    except Exception:
        flash('Gmail connection failed. Start authorization again.')
    return redirect('/app/finance')


@finance.get('/app/close-archive.json')
def archive():
    user=owner()
    with cc.lock(user),cc.tenant(user) as c:
        setup(c)
        if not active(c):
            abort(403)
        ctl.run(c)
        records=[]
        for period,revision,blob,created in c.execute('SELECT * FROM retained_closes ORDER BY created'):
            body=cc.unseal(blob)
            if ca.digest(body)!=revision:
                abort(409)
            records.append(dict(period=period,revision=revision,created=created,body=body))
        response=jsonify(currency='CAD',unit='cents',retained=records)
        response.headers['Content-Disposition']='attachment; filename="countarc-close-archive.json"'
        return response


@finance.get('/app/statements/<period>')
def print_statements(period):
    user=owner()
    with cc.lock(user),cc.tenant(user) as c:
        setup(c)
        if not active(c):
            abort(403)
        report=ctl.run(c)
        annual=period.startswith('FY-')
        key=period[3:] if annual else period
        month=next((m for m in report['months'] if m['month']==key),None)
        year=next((y for y in report['years'] if y['ending']==key and y['status']=='prepared'),None)
        if not month or (annual and not year):
            abort(404)
        status=next(x for x in report['closes'] if x['period']==period)
        statements=year if annual else month
        first=str(int(key[:4])-1)+key[4:] if annual else ''
        rows=[m for m in report['months'] if first<m['month']<=key] if annual else [month]
        accounts={}
        for m in rows:
            for a in m['accounts']:
                bucket=accounts.setdefault((a['type'],a['id']),dict(name=a['name'],movement=0))
                bucket['movement']+=a['movement']
        company=c.execute('SELECT name FROM business_profile WHERE singleton=1').fetchone()[0]
        return render_template('statements.html',name=company,period=period,status=status,annual=annual,
            s=statements,accounts=accounts,chart=month['accounts'],first=rows[0]['month'],
            equity=month['equity_including_cumulative_earnings'],issues=month['issues'])
