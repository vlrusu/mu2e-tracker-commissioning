"""Read-only PostgreSQL worker; CONFIG is supplied over encrypted SSH stdin."""
import datetime,gzip,json,sys,psycopg2
conn=psycopg2.connect(host='mu2e-dcs-01.fnal.gov',port=5434,dbname='dcs_archive',user='dcs_writer',connect_timeout=10,options='-c default_transaction_read_only=on -c statement_timeout=45000 -c timezone=UTC')
conn.set_session(readonly=True)
def enc(x):return x.isoformat() if isinstance(x,(datetime.datetime,datetime.date)) else str(x)
with conn,conn.cursor() as q:
 q.execute('SHOW transaction_read_only');assert q.fetchone()[0]=='on'
 q.execute('SELECT clock_timestamp()');now=q.fetchone()[0]
 if CONFIG['mode']=='minutes':
  start=datetime.datetime.fromisoformat(CONFIG['start']);q.execute("SELECT id,name,psu,channel FROM public.trk_channel WHERE name LIKE '%.vhv_v' ORDER BY id");channels=q.fetchall()
  q.execute("""SELECT channel_id,date_trunc('minute',time),count(*),min(value),max(value),min(time),max(time) FROM public.trk_value WHERE time>=%s AND time<%s AND channel_id=ANY(%s) GROUP BY channel_id,date_trunc('minute',time) ORDER BY channel_id,2""",(start,now,[r[0] for r in channels]));out=dict(end=now,channels=channels,rows=q.fetchall())
 elif CONFIG['mode']=='raw':
  out=[]
  for w in CONFIG['windows']:
   q.execute('SELECT time,value FROM public.trk_value WHERE channel_id=%s AND time>=%s AND time<%s ORDER BY time',(w['cid'],w['start'],w['end']));out.append(dict(**w,samples=q.fetchall()))
 else:raise ValueError('Unknown read mode')
sys.stdout.buffer.write(gzip.compress(json.dumps(out,default=enc,separators=(',',':')).encode()))
conn.close()
