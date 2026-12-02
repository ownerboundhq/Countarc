"""Durable, bounded customer cycles; progress survives worker restarts."""
import os
import time
import uuid
import customer_connections as cc


def init(c):
    c.execute("""CREATE TABLE IF NOT EXISTS worker_queue(
      owner TEXT PRIMARY KEY,next_at REAL NOT NULL,lease_until REAL NOT NULL,
      lease_id TEXT,attempts INTEGER NOT NULL,last_error TEXT)""")
    c.commit()


def claim(owner, requested):
    with cc.registry() as c:
        init(c)
        c.execute('BEGIN IMMEDIATE')
        c.execute('INSERT OR IGNORE INTO worker_queue VALUES(?,0,0,NULL,0,NULL)', (owner,))
        now = time.time()
        token = uuid.uuid4().hex
        row = c.execute('SELECT next_at,lease_until,attempts FROM worker_queue WHERE owner=?', (owner,)).fetchone()
        if row[1] > now or (row[0] > now and (not requested or row[2]>0)):
            return None
        c.execute('UPDATE worker_queue SET lease_until=?,lease_id=? WHERE owner=?', (now+900,token,owner))
        return token


def finish(owner, token, failed):
    with cc.registry() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT attempts FROM worker_queue WHERE owner=? AND lease_id=?', (owner,token)).fetchone()
        if not row:
            return
        attempts = row[0]+1 if failed else 0
        delay = min(3600,60*2**min(attempts,6)) if failed else 900
        c.execute('UPDATE worker_queue SET next_at=?,lease_until=0,lease_id=NULL,attempts=?,last_error=? WHERE owner=? AND lease_id=?',
            (time.time()+delay,attempts,'cycle_failed' if failed else None,owner,token))


def cycle():
    result = dict(status='completed',completed=0,failed=0,skipped=0)
    if os.getenv('COUNTARC_WORKER_PAUSED') == 'yes':
        return dict(result,status='paused')
    started = time.monotonic()
    with cc.registry() as c:
        init(c)
        owners = [r[0] for r in c.execute("""SELECT c.id FROM customers c
          LEFT JOIN worker_queue q ON q.owner=c.id
          ORDER BY COALESCE(q.next_at,0),c.id""")]
    for owner in owners:
        if time.monotonic()-started > 180:
            result['status']='remaining_work_queued'
            break
        token=None
        failed=False
        try:
            from workspace import init as workspace_init
            with cc.lock(owner),cc.tenant(owner) as c:
                workspace_init(c)
                request=c.execute('SELECT requested FROM work_requests WHERE singleton=1').fetchone()
                # OAuth callbacks persist newly authorized sources in this state.
                # Use the connection itself as a wake signal, including after a restart.
                queued_source=c.execute(
                    "SELECT 1 FROM connections WHERE state='queued' AND next_at<=? LIMIT 1",
                    (time.time(),),
                ).fetchone()
            token=claim(owner,bool(request or queued_source))
            if token is None:
                result['skipped']+=1
                continue
            began=time.time()
            with cc.lock(owner),cc.tenant(owner) as c:
                c.execute("INSERT OR REPLACE INTO worker_status VALUES(1,?,NULL,'working')",(began,))
            status=cc.tick(owner)
            failed=status=='needs_attention'
            with cc.lock(owner),cc.tenant(owner) as c:
                c.execute("UPDATE worker_status SET finished=?,state=? WHERE singleton=1",(time.time(),status or 'idle'))
                # Never discard a new request submitted while this cycle was running.
                if not failed:
                    c.execute('DELETE FROM work_requests WHERE requested<=?',(began,))
                    if status not in ('paused','inactive'):
                        c.execute('INSERT OR REPLACE INTO worker_success VALUES(1,?)',(time.time(),))
        except Exception as exc:
            failed=True
            print('Customer cycle failed:',type(exc).__name__,flush=True)
            # A broken workspace must not block other customers. Only a worker
            # holding the lease may update the workspace's execution status.
            if token is not None:
                try:
                    with cc.lock(owner),cc.tenant(owner) as c:
                        c.execute("UPDATE worker_status SET finished=?,state='needs_attention' WHERE singleton=1",(time.time(),))
                except Exception as status_exc:
                    print('Customer status update failed:',type(status_exc).__name__,flush=True)
        finally:
            if token is not None:
                try:
                    finish(owner,token,failed)
                except Exception as finish_exc:
                    failed=True
                    # The durable lease expires if the registry is temporarily down.
                    print('Customer lease release failed:',type(finish_exc).__name__,flush=True)
        result['failed' if failed else 'completed']+=1
    if result['failed']:
        result['status']='needs_attention'
    return result


if __name__=='__main__':
    while True:
        try:
            cycle()
        except Exception as exc:
            print("Worker cycle unavailable:",type(exc).__name__,flush=True)
        time.sleep(30)


