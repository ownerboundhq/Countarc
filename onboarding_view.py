"""Customer-facing setup page for the local pilot."""
from flask import render_template_string,request,redirect,abort
import onboarding as setup

PAGE="""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Set up Countarc</title>
<style>body{font:16px system-ui;color:#172c39;background:#f4f7f8;margin:0}main{max-width:700px;margin:32px auto;padding:20px}section{background:white;border:1px solid #dce4e8;border-radius:14px;padding:22px;margin:16px 0}h1{letter-spacing:-1.5px}h2{font-size:20px;margin:0 0 16px}label{display:block;font-weight:600;margin-top:14px}input:not([type=checkbox]),select{box-sizing:border-box;font:inherit;width:100%;padding:10px;border:1px solid #a6b4bd;border-radius:7px;margin-top:5px;background:white;color:inherit}button{font:inherit;font-weight:600;padding:12px 20px;background:#173747;color:white;border:0;border-radius:8px;cursor:pointer}small,p{line-height:1.5}small{color:#455d6a}a{color:#184c66}.check{display:flex;gap:12px;align-items:flex-start;padding:12px 0;border-bottom:1px solid #edf0f2}.mark{font-weight:700;min-width:72px}.ok{color:#14613d}.pending{color:#8b5011}.error{border:1px solid #c67c70;background:#fff4f2;padding:12px;border-radius:8px}.hint{background:#e8f0f4;padding:12px;border-radius:8px}.inline{display:inline-block;margin-right:10px}</style>
<main><a href="/">Countarc</a><h1>Meet your accountant.</h1><p>Tell us about your business, connect your records, and review what Countarc can do. No bank passwords or API keys are requested here.</p>
{% if error %}<p class=error role=alert>{{error}}</p>{% endif %}
<form method=post><input type=hidden name=csrf value="{{csrf}}"><input type=hidden name=action value=save>
<section><h2>1. Your business</h2>
<label for=business_name>Business name</label><input id=business_name name=business_name required maxlength=150 value="{{p.business_name or ''}}" autocomplete=organization>
<label for=province>Province or territory</label><select id=province name=province required><option value="">Select</option>{% for item in provinces %}<option value="{{item}}" {% if p.province==item %}selected{% endif %}>{{item}}</option>{% endfor %}</select>
<label for=year_end>Fiscal year end</label><input id=year_end name=year_end placeholder="MM-DD (e.g. 12-31)" required value="{{p.year_end or ''}}">
<label for=tax_status>GST/HST registration</label><select id=tax_status name=tax_status>{% for k,v in [('unsure','Not sure — review later'),('registered','Registered'),('not_registered','Not registered')] %}<option value="{{k}}" {% if p.tax_status==k %}selected{% endif %}>{{v}}</option>{% endfor %}</select>
<label for=start_date>Start reviewing records from</label><input id=start_date type=date name=start_date required max="{{today}}" value="{{p.start_date or ''}}"><small>Usually the first day after your last reconciled accounting period. Ask your accountant if unsure.</small></section>
<section><h2>2. Your financial systems</h2>
<label for=provider>Accounting software</label><select id=provider name=provider required><option value="">Select</option>{% for k,v in providers.items() %}<option value="{{k}}" {% if p.provider==k %}selected{% endif %}>{{v}}{% if k not in supported %} (not yet supported){% endif %}</option>{% endfor %}</select>
<label for=sales_source>How do you record sales?</label><select id=sales_source name=sales_source required><option value="">Select</option>{% for k,v in [('shopify','Shopify'),('other','Another commerce or POS system'),('none','Invoices only / no commerce platform')] %}<option value="{{k}}" {% if p.sales_source==k %}selected{% endif %}>{{v}}</option>{% endfor %}</select>
<label for=bank_source>Bank statement format</label><select id=bank_source name=bank_source>{% for k,v in [('ofx','OFX bank export (recommended for pilot)'),('csv','Normalized CSV export')] %}<option value="{{k}}" {% if p.bank_source==k %}selected{% endif %}>{{v}}</option>{% endfor %}</select>
<small>Live bank connections and one-click accounting sign-in are not available in this local pilot. A local administrator configures supported read-only integrations.</small></section>
<section><h2>3. Permission</h2><label><input type=checkbox name=read_consent value=yes {% if p.read_consent %}checked{% endif %}> Allow Countarc to read my financial records in this local pilot.</label><label><input type=checkbox name=shadow_consent value=yes {% if p.shadow_consent %}checked{% endif %}> Allow verified routine settlements in Countarc's separate working ledger.</label><p class=hint>Countarc will not modify your accounting software, file taxes or move money. Saving changes pauses the pilot until setup is reviewed again.</p><button>Save setup</button></section></form>
{% if saved %}<section><h2>Your launch checklist</h2><p>{{done}} of {{checks|length}} checks ready. This is readiness for the limited local settlement pilot, not production accounting.</p>{% for c in checks %}<div class=check><span class="mark {{'ok' if c.ok else 'pending'}}">{{'Ready' if c.ok else 'To do'}}</span><div><strong>{{c.name}}</strong><br><small>{{c.detail}}</small></div></div>{% endfor %}
<p>For bank and Shopify exports, use the <a href="/">import page</a> after granting read permission.</p><form method=post><input type=hidden name=csrf value="{{csrf}}">{% if p.active %}<button name=action value=pause>Pause pilot</button><p><a href='/assessment'>View initial assessment →</a></p><p>{{'Authorized for the local pilot; worker must be running.' if ready else 'Paused by missing readiness evidence; fix the checklist.'}}</p>{% else %}<button name=action value=activate {% if not ready %}disabled style="opacity:.5;cursor:not-allowed"{% endif %}>Start local shadow pilot</button>{% endif %}</form></section>{% endif %}
</main></html>"""

def register(app,db,csrf):
    @app.route("/onboarding",methods=["GET","POST"])
    def onboarding_page():
        c=db()
        try:
            error=None
            if request.method=="POST":
                try:
                    action=request.form.get("action")
                    if action=="save": setup.save(c,request.form)
                    elif action=="activate":
                        setup.activate(c)
                        return redirect("/assessment")
                    elif action=="pause": setup.pause(c)
                    else: abort(400)
                    return redirect("/onboarding")
                except ValueError as e: error=str(e)
            saved=setup.profile(c)
            p=saved or {}
            if error and request.form.get("action")=="save":
                p={k:request.form.get(k,"") for k in setup.FIELDS}
                p.update(read_consent=request.form.get("read_consent")=="yes",shadow_consent=request.form.get("shadow_consent")=="yes")
            checks=setup.readiness(c,saved) if saved else []
            return render_template_string(PAGE,p=p,saved=saved,checks=checks,done=sum(x["ok"] for x in checks),ready=bool(checks) and all(x["ok"] for x in checks),providers=setup.PROVIDERS,supported=setup.SUPPORTED,provinces=setup.PROVINCES,today=setup.date.today().isoformat(),csrf=csrf,error=error),400 if error else 200
        finally: c.close()

ASSESSMENT="""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Your initial assessment · Countarc</title><style>body{font:16px system-ui;background:#f4f7f8;color:#172c39;margin:0}main{max-width:760px;margin:32px auto;padding:20px}section{background:white;padding:22px;border:1px solid #dce4e8;border-radius:14px;margin:16px 0}h1{letter-spacing:-1px}h2{font-size:20px}a{color:#184c66}td,th{padding:8px;text-align:left}small{color:#455d6a}strong{color:#173747}</style><main><a href="/">Countarc</a> · <a href="/onboarding">Setup</a><h1>Your initial financial assessment</h1>{% if not report %}<section><h2>Complete setup first</h2><p>No authorized assessment available.</p><a href="/onboarding">Review setup</a></section>{% elif report.state!='complete' %}<section><h2>{{'Assessment queued' if report.state=='queued' else 'Assessment needs retry'}}</h2><p>{% if report.active %}The local accountant worker will process this when running and readiness checks pass.{% else %}Your pilot is paused.{% endif %}</p><a href="/assessment">Refresh status</a></section>{% else %}<p>Completed {{report.updated}} · point-in-time snapshot{% if not report.active %} · pilot paused{% endif %}</p>{% set b=report.body %}<section><h2>What your accountant reviewed</h2><p>Records from {{b.start}} onward.</p><table><tr><th>Source</th><th>Records</th><th>Observed dates</th></tr>{% for s in b.sources %}<tr><td>{{s.source}}</td><td>{{s.count}}</td><td>{{s.first}} – {{s.last}}</td></tr>{% endfor %}</table><p>{{b.account_count}} accounting accounts · {{b.invoice_count}} invoice snapshots</p></section><section><h2>Settlement review</h2><p><strong>{{b.verified_count}} of {{b.payout_count}}</strong> payouts verified</p><p>{{b.unverified_count}} payouts not verified · CAD {{'%.2f'|format(b.unverified_cents/100)}} in unverified payout amounts</p><p>{{b.unmatched_bank}} unmatched bank deposits · {{b.unbalanced_entries}} unbalanced imported journal entries</p></section><section><h2>Needs attention</h2>{% for issue in b.issues %}<p>{{issue.kind|replace('_',' ')}}: {{issue.count}}</p>{% else %}<p>No open issues discovered in the supported checks. This does not establish that the books are complete.</p>{% endfor %}</section><section><h2>Scope and next steps</h2>{% for item in b.limitations %}<p>{{item}}</p>{% endfor %}<a href="/">See current accountant activity</a></section>{% endif %}</main></html>"""

def register_assessment(app,db):
    @app.route("/assessment")
    def assessment_page():
        from initial_assessment import latest
        c=db()
        try: return render_template_string(ASSESSMENT,report=latest(c))
        finally: c.close()
