"""Run portal and worker together for a private local pilot.
Requires previously configured credentials and private persistent data directory.
No deployment, production writes or paid services are enabled by this launcher.
"""
import os,threading
from werkzeug.serving import make_server
import customer_connections as cc
import customer_sync
from customer_portal import create_app

def run():
    if os.environ.get("COUNTARC_PUBLIC_URL") not in ("http://localhost:8081","http://127.0.0.1:8081"):
        raise RuntimeError("Local launcher requires loopback URL on port 8081")
    cc.root()
    app=create_app()
    stop=threading.Event()
    def worker():
        while not stop.is_set():
            try: customer_sync.cycle()
            except Exception as e: print("Worker failed:",type(e).__name__,flush=True)
            stop.wait(30)
    server=make_server("127.0.0.1",8081,app,threaded=True)
    thread=threading.Thread(target=worker,daemon=True);thread.start()
    print("Countarc private pilot: http://localhost:8081",flush=True)
    try: server.serve_forever()
    finally: stop.set();server.server_close();thread.join(timeout=35)
if __name__=="__main__": run()
