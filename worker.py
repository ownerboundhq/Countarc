"""Local durable inbox automation. Only normalized, CAD, source-verified exports."""
import csv, os, time, hashlib, json, sqlite3
from pathlib import Path
from datetime import datetime, timezone
from app import db, ingest, reconcile
ROOT=Path(os.getenv("COUNTARC_INBOX","private/inbox"))
def now(): return datetime.now(timezone.utc).isoformat()
def run():
    ROOT.mkdir(parents=True,exist_ok=True)
    c=db()
    try:
        from onboarding import allow_reads
        if not allow_reads(c): return ([],[],[])
        c.execute("CREATE TABLE IF NOT EXISTS import_runs (digest TEXT,source TEXT,status TEXT,detail TEXT,at TEXT,PRIMARY KEY(digest,source))")
        c.commit()
        for source in ("shopify","wave","bank"):
            folder=ROOT/source; folder.mkdir(exist_ok=True)
            for path in sorted(p for p in folder.iterdir() if p.is_file() and not p.is_symlink() and (p.suffix.lower()==".csv" or (source=="bank" and p.suffix.lower()==".ofx"))):
                with path.open("rb") as stream: raw=stream.read(2_000_001)
                digest=hashlib.sha256(raw).hexdigest()
                if c.execute("SELECT 1 FROM import_runs WHERE digest=? AND source=? AND status='done'",(digest,source)).fetchone(): continue
                try:
                    if len(raw)>2_000_000: raise ValueError("File too large")
                    import io
                    if path.suffix.lower()==".ofx":
                        from bank_ofx import import_ofx
                        import_ofx(c,raw)
                        with c: c.execute("INSERT OR REPLACE INTO import_runs VALUES(?,?,?,?,?)",(digest,source,"done",path.name,now()))
                    else:
                        with c:
                            ingest(c,source,csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
                            c.execute("INSERT OR REPLACE INTO import_runs VALUES(?,?,?,?,?)",(digest,source,"done",path.name,now()))
                except (ValueError,KeyError,ArithmeticError,sqlite3.Error) as e:
                    with c: c.execute("INSERT OR REPLACE INTO import_runs VALUES(?,?,?,?,?)",(digest,source,"failed",str(e),now()))
        return reconcile(c)
    finally: c.close()
if __name__=="__main__":
    while True:
        try: run()
        except Exception as e: print(now(),type(e).__name__,flush=True)
        time.sleep(60)
