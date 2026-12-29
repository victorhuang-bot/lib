from fastapi import FastAPI, Request, Response, HTTPException, Form
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from ipaddress import ip_address
from pathlib import Path
import base64
import logging
import sqlite3, os, sys, secrets, hashlib, hmac, base64, io, json, asyncio, csv, re
try:
    import psycopg
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
except Exception:
    psycopg=None
    ConnectionPool=None

from datetime import datetime, timedelta, date, timezone
from zoneinfo import ZoneInfo
from app.school_tasks import confirmed_rows as school_confirmed_rows, register_school_routes
from app.services.gmail_service import send_email as gmail_send_email, gmail_config, gmail_diagnostics
import qrcode
from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.utils import ImageReader

BASE = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv('DATA_DIR', str(BASE / 'data')))
DB = DATA_DIR / 'app.db'
DATABASE_URL = (os.getenv('DATABASE_URL') or '').strip()
# Render production must never silently open a local SQLite database.
# Fail at import/startup before any application data can be read or initialized.
_PRODUCTION_RUNTIME = (
    (os.getenv('APP_ENV') or '').strip().lower() in ('production', 'prod')
    or (os.getenv('RENDER') or '').strip().lower() == 'true'
    or bool((os.getenv('RENDER_SERVICE_ID') or '').strip())
)
if _PRODUCTION_RUNTIME and not DATABASE_URL:
    raise RuntimeError('Production PostgreSQL DATABASE_URL is required; SQLite fallback is forbidden')
if _PRODUCTION_RUNTIME and (psycopg is None or ConnectionPool is None):
    raise RuntimeError('Production PostgreSQL driver/pool is required; SQLite fallback is forbidden')
USE_POSTGRES = bool(DATABASE_URL)
APP_VERSION='V19.5-dev'

QUANTITY_LABELS = {
    '公文送出':'公文－總館送出', '公文收回':'公文－分館送出',
    '圖書送出':'圖書－倉庫送出', '圖書收回':'圖書－分館送出',
}

_PREFILL_CACHE = {}
_PREFILL_CACHE_TTL_SECONDS = 45

def _prefill_cache_get(key):
    import time
    item=_PREFILL_CACHE.get(key)
    if not item:
        return None
    ts,value=item
    if time.time()-ts > _PREFILL_CACHE_TTL_SECONDS:
        _PREFILL_CACHE.pop(key,None)
        return None
    return value

def _prefill_cache_set(key,value):
    import time
    _PREFILL_CACHE[key]=(time.time(),value)

def _prefill_cache_clear(service_date=None):
    if service_date is None:
        _PREFILL_CACHE.clear()
        return
    for k in list(_PREFILL_CACHE):
        if isinstance(k,tuple) and service_date in k:
            _PREFILL_CACHE.pop(k,None)

# V18.3.9: Neon connection pool.
# min_size=0 lets Neon scale to zero when truly idle; max_size limits free-tier pressure.
class _PostgresPoolLogFilter(logging.Filter):
    _movingmatch_pool_redaction = True

    def filter(self, record):
        # Pool workers log driver exceptions independently of db(). Preserve
        # severity, but never emit connection arguments or exception traces.
        record.msg = 'POSTGRES_POOL_DIAGNOSTIC'
        record.args = ()
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        return True


_pool_logger = logging.getLogger('psycopg.pool')
if not any(getattr(item, '_movingmatch_pool_redaction', False) for item in _pool_logger.filters):
    _pool_logger.addFilter(_PostgresPoolLogFilter())

_PG_POOL = None
def pg_pool():
    global _PG_POOL
    if not USE_POSTGRES:
        return None
    if ConnectionPool is None:
        raise RuntimeError('DATABASE_URL 已設定，但 psycopg_pool 未安裝')
    if _PG_POOL is None:
        _PG_POOL=ConnectionPool(
            conninfo=DATABASE_URL,
            min_size=0,
            max_size=5,
            timeout=25,
            max_idle=60,
            kwargs={
                'row_factory': dict_row,
                'connect_timeout': 12
            },
            open=True
        )
    return _PG_POOL
APP_ENV = os.getenv('APP_ENV','development').lower()
APP_BASE_URL = os.getenv('APP_BASE_URL','https://lib.moving-match.com').rstrip('/')
DEMO_RESET_LINKS = os.getenv('DEMO_RESET_LINKS','false').lower() == 'true'
DEMO_ACTIVE_BRANCHES = int(os.getenv('DEMO_ACTIVE_BRANCHES','3'))

ADMIN_USERNAME = os.getenv('ADMIN_USERNAME','moving')
SECRETARY_USERNAME = os.getenv('SECRETARY_USERNAME','lib')
RESET_EMAIL = os.getenv('RESET_EMAIL','lib@moving-match.com')

# V18.3 PostgreSQL Edition official roster
OFFICIAL_ROSTER = {1: [('K14', '李科永'), ('K13', '士林'), ('KOB2', '社子島'), ('L32', '關渡宮'), ('L12', '稻香'), ('L23', '秀山'), ('L11', '北投'), ('L14', '清江'), ('L15', '吉利'), ('L21', '永明'), ('L13', '石牌'), ('K12', '天母'), ('K11', '葫蘆堵'), ('F12', '大同'), ('KOB', '百齡智慧'), ('A13', '三民')], 2: [('AFB2', '小巨蛋'), ('DFB', '行天宮'), ('COB', '東區地下街智慧圖書館'), ('A14', '中崙'), ('E12', '城中'), ('C23', '龍安'), ('E11', '王貫英'), ('EOB2', '古亭智慧'), ('E31', '南機場'), ('GOB', '太陽圖書'), ('EFB2', '小南門'), ('F11', '延平'), ('F13', '建成'), ('D12', '長安'), ('F21', '蘭州'), ('AOB', '松山機場')], 3: [('C01', '總館'), ('C01M', '視聽室'), ('B11', '永春'), ('BFB', '臺北市政府'), ('B13', '六合'), ('B12', '三興'), ('EFB', '臺北車站'), ('D11', '中山'), ('D21', '恆安'), ('A12', '民生'), ('A15', '啟明'), ('A11', '松山替'), ('AFB', '松山車站')], 4: [('B14', '廣慈'), ('I21', '龍華'), ('I31', '北原'), ('I11', '南港'), ('IFB', '南港車站'), ('I22', '親子美育'), ('I12', '舊莊'), ('J12', '東湖'), ('J11', '內湖'), ('J13', '西湖'), ('J14', '西中'), ('D13', '大直')], 5: [('H23', '萬芳'), ('H14', '萬興'), ('H12', '木柵'), ('H22', '安康'), ('H16', '力行'), ('H15', '文山'), ('H17', '景新'), ('H11', '景美'), ('C11', '道藩'), ('C22', '成功'), ('CFB', '信義安和'), ('C21', '延吉')], 6: [('G14', '萬華'), ('G13', '西園'), ('G11', '龍山'), ('G21', '柳鄉'), ('G12', '東園')]}
OFFICIAL_BRANCH_CODES = {c for stops in OFFICIAL_ROSTER.values() for c,_ in stops}

# V18.3.2 official default route-driver mapping.
DEFAULT_ROUTE_DRIVER_NAMES = {
    1: '許春芳',
    2: '陳錦隆',
    3: '彭運土',
    4: '林聖原',
    5: '張閔傑',
    6: '陳錦隆',
}

def initial_secret(name, development_default):
    value=os.getenv(name)
    if value:
        return value
    if APP_ENV != 'production':
        return development_default
    raise RuntimeError(f'Missing required production environment variable: {name}')

STATIC = BASE / 'app' / 'static'
app = FastAPI(title='圖書物流配送暨電子簽收管理系統 MVP')
app.mount('/static', StaticFiles(directory=STATIC), name='static')

subscribers = set()

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
def now():
    # All newly written operational timestamps use Taiwan Standard Time (UTC+8).
    return datetime.now(TAIPEI_TZ).isoformat(timespec='seconds')

def future_iso(**kwargs):
    # Expiry timestamps MUST use the same timezone/format as now().
    # Mixing naive server UTC datetime.now() with Asia/Taipei now() caused
    # newly-created driver activation QR codes to be judged expired immediately.
    return (datetime.now(TAIPEI_TZ) + timedelta(**kwargs)).isoformat(timespec='seconds')

def report_time(v):
    """Display report timestamps in Taiwan Standard Time.
    Legacy Render records were stored as naive UTC; aware values keep their timezone.
    """
    if not v: return ''
    try:
        dt=datetime.fromisoformat(str(v).replace('Z','+00:00'))
        if dt.tzinfo is None:
            dt=dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TAIPEI_TZ).strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        return str(v)

def today():
    # Delivery and signing dates roll over at 00:00 Taiwan time, not 08:00.
    return datetime.now(TAIPEI_TZ).date().isoformat()
class _PgCursor:
    def __init__(self, cur):
        self.cur=cur
        self._lastrowid=None
    def fetchone(self):
        r=self.cur.fetchone()
        if r and isinstance(r,dict) and len(r)==1 and 'id' in r:
            self._lastrowid=r['id']
        return r
    def fetchall(self): return self.cur.fetchall()
    @property
    def rowcount(self): return self.cur.rowcount
    @property
    def lastrowid(self):
        if self._lastrowid is None:
            r=self.cur.fetchone()
            if r:
                self._lastrowid=(r.get('id') if isinstance(r,dict) else r[0])
        return self._lastrowid
    def __iter__(self): return iter(self.cur)

class _PgCompat:
    def __init__(self, url):
        self.pool=pg_pool()
        self._direct=False
        try:
            self.con=self.pool.getconn(timeout=12)
        except Exception as error:
            if type(error).__name__ != 'PoolTimeout':
                raise
            # A pool timeout can be caused by a stalled pool worker, not Neon.
            # Make one bounded direct attempt; never use SQLite in production.
            logging.getLogger('movingmatch.database').warning(
                'PostgreSQL pool timed out; attempting bounded direct connection')
            self.con=psycopg.connect(url, connect_timeout=8, row_factory=dict_row)
            self._direct=True
        self.con.row_factory=dict_row
        # Neon pooler rejects statement_timeout as a startup parameter.
        # Apply it only after a connection is acquired.
        try:
            with self.con.cursor() as cur:
                cur.execute("SET statement_timeout TO '10s'")
        except Exception:
            # Timeout configuration must never prevent the app from starting.
            try: self.con.rollback()
            except Exception: pass
    def _q(self, sql):
        # Application SQL uses sqlite qmark parameters; psycopg uses %s.
        return sql.replace('?', '%s')
    def execute(self, sql, params=()):
        st=sql.strip()
        if st.upper().startswith('PRAGMA '):
            class Empty:
                rowcount=0
                lastrowid=None
                def fetchone(self): return None
                def fetchall(self): return []
                def __iter__(self): return iter([])
            return Empty()
        if st.upper()=='BEGIN IMMEDIATE':
            st='BEGIN'
        cur=self.con.cursor()
        # Auto-return generated identity id where application asks for lastrowid.
        m=re.match(r'\s*INSERT\s+INTO\s+([A-Za-z_][A-Za-z0-9_]*)',st,re.I)
        identity_tables={'users','password_resets','drivers','driver_devices','driver_activation_tokens',
          'branches','daily_routes','deliveries','corrections','audit_logs','daily_reports',
          'email_recipients','email_logs','delivery_exceptions','global_closures','route_handoffs',
          'delivery_driver_assignments','route_segment_signatures','routes','branch_signers'}
        if m and m.group(1).lower() in identity_tables and ' RETURNING ' not in st.upper():
            st=st.rstrip().rstrip(';')+' RETURNING id'
        cur.execute(self._q(st), params)
        return _PgCursor(cur)
    def executescript(self, script):
        # Convert the SQLite bootstrap DDL to PostgreSQL identity columns.
        script=re.sub(r'\bid INTEGER PRIMARY KEY\b',
                      'id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY',
                      script)
        for stmt in script.split(';'):
            if stmt.strip():
                self.execute(stmt)
    def commit(self): self.con.commit()
    def rollback(self): self.con.rollback()
    def close(self):
        if getattr(self,'con',None) is not None:
            try:
                # Never return an aborted transaction to the pool.
                try:
                    if self.con.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                        self.con.rollback()
                except Exception:
                    pass
                if self._direct:
                    self.con.close()
                else:
                    self.pool.putconn(self.con)
            finally:
                self.con=None

def db():
    if USE_POSTGRES:
        if psycopg is None or ConnectionPool is None:
            raise RuntimeError('DATABASE_URL 已設定，但 PostgreSQL driver/pool 尚未安裝')
        for attempt in range(3):
            try:
                return _PgCompat(DATABASE_URL)
            except Exception as error:
                # Never log exception messages or traceback: libpq errors can
                # contain credentials and the complete connection string.
                # SQLSTATE is a safe, actionable diagnostic when available.
                sqlstate=getattr(error, 'sqlstate', None)
                category=type(error).__name__
                logging.getLogger('movingmatch.database').warning(
                    'PostgreSQL connection attempt %s/3 failed; category=%s sqlstate=%s',
                    attempt+1, category if category in (
                        'PoolTimeout','OperationalError','InterfaceError',
                        'ConnectionTimeout','ProgrammingError') else 'Other',
                    sqlstate if isinstance(sqlstate,str) and len(sqlstate)==5 else 'none'
                )
                if attempt < 2:
                    import time
                    time.sleep(2*(attempt+1))
        # Never fall back to SQLite in production.
        raise RuntimeError('POSTGRES_CONNECTION_UNAVAILABLE; SQLite fallback is forbidden') from None
    # Local development fallback only.
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con=sqlite3.connect(DB, timeout=30); con.row_factory=sqlite3.Row
    con.execute('PRAGMA foreign_keys=ON')
    try:
        con.execute('PRAGMA journal_mode=WAL')
    except sqlite3.OperationalError as error:
        # Two processes can race while enabling WAL on a brand-new database.
        # WAL is an optimization; BEGIN IMMEDIATE still serializes bootstrap.
        if error.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            con.close()
            raise
    return con

def public_base_url(req: Request):
    if APP_BASE_URL:
        return APP_BASE_URL
    proto=req.headers.get('x-forwarded-proto') or req.url.scheme
    host=req.headers.get('x-forwarded-host') or req.headers.get('host')
    if host:
        return f'{proto}://{host}'.rstrip('/')
    return str(req.base_url).rstrip('/')

def hash_secret(s, salt=None):
    salt = salt or secrets.token_bytes(16)
    dig = hashlib.pbkdf2_hmac('sha256', s.encode(), salt, 120000)
    return base64.b64encode(salt).decode()+'$'+base64.b64encode(dig).decode()
def verify_secret(s, stored):
    try:
        a,b=stored.split('$'); salt=base64.b64decode(a); exp=base64.b64decode(b)
        got=hashlib.pbkdf2_hmac('sha256', s.encode(), salt, 120000)
        return hmac.compare_digest(exp,got)
    except: return False
def thash(s): return hashlib.sha256(s.encode()).hexdigest()

def email_provider_config():
    cfg=gmail_config(); diag=gmail_diagnostics()
    return {
        'provider':'gmail_api',
        'host':'gmail.googleapis.com',
        'port':443,
        'user':cfg['gmail_user'],
        'from':cfg['from_address'],
        'from_name':cfg['from_name'],
        'tls':True,
        'password_configured':False,
        'client_id_configured':bool(cfg['client_id']),
        'client_secret_configured':bool(cfg['client_secret']),
        'refresh_token_configured':bool(cfg['refresh_token']),
        'oauth_configured':diag['oauth_configured'],
        'configured':diag['configured'],
        'checks':diag['checks'],
        'source':{k:('Render' if os.getenv(k) else ('系統預設' if k in ('GOOGLE_GMAIL_USER','EMAIL_FROM_ADDRESS','EMAIL_FROM_NAME') else '未設定')) for k in diag['checks']},
        'missing':diag['missing'],
        'connection':'HTTPS / OAuth 2.0',
        'scope':'https://www.googleapis.com/auth/gmail.send',
    }


def email_delivery_identifier(email_type, period, to_list, cc_list=None, bcc_list=None):
    values=[email_type or '',period or '']+sorted((to_list or [])+(cc_list or [])+(bcc_list or []))
    return hashlib.sha256('|'.join(values).encode('utf-8')).hexdigest()


def email_log_create(c, email_type, subject, to_list, cc_list, bcc_list, sender, triggered_by, period='', delivery_identifier=None):
    recipients=','.join((to_list or [])+(cc_list or [])+(bcc_list or []))
    legacy_report_type='DAILY' if email_type=='daily_report' else ('MONTHLY' if email_type=='monthly_report' else email_type.upper())
    cur=c.execute('''INSERT INTO email_logs(report_type,period,recipients,status,error_message,created_at,email_type,subject,to_addresses,cc_addresses,bcc_addresses,sender,provider,message_id,triggered_by,delivery_identifier)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                  (legacy_report_type,period,recipients,'sending',None,now(),email_type,subject,','.join(to_list or []),','.join(cc_list or []),','.join(bcc_list or []),sender,'gmail_api',None,triggered_by,delivery_identifier))
    return cur.lastrowid


def email_log_finish(c, lid, result):
    if result.get('success'):
        c.execute("UPDATE email_logs SET status='sent',sent_at=?,provider='gmail_api',message_id=?,error_message=NULL WHERE id=?",(now(),result.get('message_id'),lid))
    else:
        c.execute("UPDATE email_logs SET status='failed',provider='gmail_api',message_id=NULL,error_message=? WHERE id=?",((result.get('error') or 'Gmail API send failed')[:2000],lid))


def init_db():
    """Explicit, schema-only initialization. Never called during module import."""
    from app.schema import initialize_schema
    c=db()
    try:
        initialize_schema(c, USE_POSTGRES, (
            migrate_branch_signers, migrate_corrections_for_repeat_requests,
            migrate_email_logs_gmail_api, migrate_route_secretary_signatures,
            migrate_document_return_final, migrate_v1929, migrate_carried_item_units,
        ))
    finally:
        c.close()


def seed_demo_data():
    """Explicit local fixture bootstrap; never available for PostgreSQL/production."""
    if APP_ENV not in ('development', 'test') or USE_POSTGRES:
        raise RuntimeError('Demo bootstrap requires local SQLite development/test mode')
    # Require an explicit dedicated target; never use the tracked data/app.db.
    if not os.getenv('DATA_DIR') or DB.resolve() == (BASE / 'data' / 'app.db').resolve():
        raise RuntimeError('Demo bootstrap requires a dedicated DATA_DIR')
    c=db()
    try:
        from app.schema import BASE_SCHEMA, SchemaTransaction
        c.execute('BEGIN IMMEDIATE')
        tables = re.findall(r'CREATE TABLE IF NOT EXISTS (\w+)\(', BASE_SCHEMA)
        for table in tables + ['branch_signers', 'delivery_items']:
            if c.execute('SELECT 1 FROM '+table+' LIMIT 1').fetchone():
                raise RuntimeError('Demo bootstrap refuses existing data')
        _seed_demo_data(SchemaTransaction(c, False))
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()


def _seed_demo_data(c):
    if not c.execute('SELECT 1 FROM users').fetchone():
        admin_password=initial_secret('ADMIN_INITIAL_PASSWORD','85017306')
        secretary_password=initial_secret('SECRETARY_INITIAL_PASSWORD','03751080')
        branch_pin=initial_secret('DEMO_BRANCH_PIN','1234')
        c.execute('INSERT INTO users(username,password_hash,role,email) VALUES(?,?,?,?)',(ADMIN_USERNAME,hash_secret(admin_password),'ADMIN',RESET_EMAIL))
        c.execute('INSERT INTO users(username,password_hash,role,email) VALUES(?,?,?,?)',(SECRETARY_USERNAME,hash_secret(secretary_password),'SECRETARY',RESET_EMAIL))
        for i in range(1,7): c.execute('INSERT INTO routes(id,code,name) VALUES(?,?,?)',(i,str(i),f'路線{i}'))
        names=['松山分館','民生分館','中山分館','北投分館','石牌分館','大安分館','士林分館','萬華分館','信義分館','內湖分館','南港分館','文山分館']
        for i in range(1,81):
            name=names[i-1] if i<=len(names) else f'示範分館{i:02d}'
            route=((i-1)%6)+1; order=((i-1)//6)+1; tok=secrets.token_urlsafe(24)
            active=1 if i<=DEMO_ACTIVE_BRANCHES else 0
            c.execute('INSERT INTO branches(code,name,route_id,stop_order,active,pin_hash,access_token_hash,qr_created_at) VALUES(?,?,?,?,?,?,?,?)',(f'B{i:03d}',name,route,order,active,hash_secret(branch_pin),thash(tok),now()))
            # raw bootstrap token only for demo retrieval is derived by rotation endpoint; initial QR regenerated below through helper table impossible, so store demo token in audit
            c.execute('INSERT INTO audit_logs(actor_type,role,action,entity_type,entity_id,after_json,created_at) VALUES(?,?,?,?,?,?,?)',('SYSTEM','SYSTEM','SEED_BRANCH_TOKEN','BRANCH',str(i),json.dumps({'token':tok}),now()))
        c.commit()
    migrate_official_routes_and_branches(c)
    migrate_default_route_drivers(c)
    stabilize_accounts_and_today_drivers(c)
    ensure_today(c)


def migrate_branch_signers(c):
    # Serialize this explicit additive migration across PostgreSQL instances.
    if USE_POSTGRES: c.execute('SELECT pg_advisory_xact_lock(194001)')
    from app.schema import SchemaTransaction
    SchemaTransaction(c, USE_POSTGRES).executescript("""CREATE TABLE IF NOT EXISTS branch_signers(id INTEGER PRIMARY KEY, branch_id BIGINT NOT NULL REFERENCES branches(id), name TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(branch_id,name));""")
    c.commit()


def migrate_carried_item_units(c):
    """Additive migration: preserve all existing carried-item rows."""
    if USE_POSTGRES:
        c.execute("ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS unit TEXT DEFAULT '件'")
    else:
        cols={r['name'] for r in c.execute('PRAGMA table_info(delivery_items)').fetchall()}
        if 'unit' not in cols:
            c.execute("ALTER TABLE delivery_items ADD COLUMN unit TEXT DEFAULT '件'")

def migrate_email_logs_gmail_api(c):
    cols=[
        ('email_type','TEXT'),('subject','TEXT'),('to_addresses','TEXT'),('cc_addresses','TEXT'),
        ('bcc_addresses','TEXT'),('sender','TEXT'),('provider','TEXT'),('message_id','TEXT'),
        ('triggered_by','TEXT'),('delivery_identifier','TEXT')
    ]
    if USE_POSTGRES:
        for name,typ in cols:
            c.execute(f'ALTER TABLE email_logs ADD COLUMN IF NOT EXISTS {name} {typ}')
        c.execute('CREATE INDEX IF NOT EXISTS idx_email_logs_delivery_identifier ON email_logs(delivery_identifier,status)')
    else:
        existing={r['name'] for r in c.execute('PRAGMA table_info(email_logs)').fetchall()}
        for name,typ in cols:
            if name not in existing: c.execute(f'ALTER TABLE email_logs ADD COLUMN {name} {typ}')
        c.execute('CREATE INDEX IF NOT EXISTS idx_email_logs_delivery_identifier ON email_logs(delivery_identifier,status)')
    c.commit()

def migrate_route_secretary_signatures(c):
    """Idempotent PostgreSQL migration for route secretary signatures.

    Avoids running ALTER TABLE on every boot when the columns already exist.
    If a schema change is genuinely needed, allow DDL more time than the normal
    10s query timeout while keeping lock acquisition bounded.
    """
    if not USE_POSTGRES:
        columns={r['name'] for r in c.execute('PRAGMA table_info(daily_routes)').fetchall()}
        for name in ('secretary_signature','secretary_signed_at'):
            if name not in columns: c.execute('ALTER TABLE daily_routes ADD COLUMN '+name+' TEXT')
        c.commit()
        return
    try:
        rows=c.execute(
            """SELECT column_name
               FROM information_schema.columns
               WHERE table_schema=current_schema()
                 AND table_name='daily_routes'
                 AND column_name IN ('secretary_signature','secretary_signed_at')"""
        ).fetchall()
        existing={r['column_name'] for r in rows}
        if 'secretary_signature' in existing and 'secretary_signed_at' in existing:
            return

        # Startup DDL may legitimately take longer than the ordinary app query timeout.
        # Keep lock wait bounded so a busy DB doesn't hang startup indefinitely.
        c.execute("SET LOCAL statement_timeout TO '60s'")
        c.execute("SET LOCAL lock_timeout TO '8s'")

        if 'secretary_signature' not in existing:
            c.execute("ALTER TABLE daily_routes ADD COLUMN IF NOT EXISTS secretary_signature TEXT")
        if 'secretary_signed_at' not in existing:
            c.execute("ALTER TABLE daily_routes ADD COLUMN IF NOT EXISTS secretary_signed_at TEXT")
    except Exception as e:
        # If another deploy completed the same migration concurrently, re-check schema.
        try:
            rows=c.execute(
                """SELECT column_name
                   FROM information_schema.columns
                   WHERE table_schema=current_schema()
                     AND table_name='daily_routes'
                     AND column_name IN ('secretary_signature','secretary_signed_at')"""
            ).fetchall()
            existing={r['column_name'] for r in rows}
            if 'secretary_signature' in existing and 'secretary_signed_at' in existing:
                return
        except Exception:
            pass
        raise

def migrate_corrections_for_repeat_requests(c):
    if USE_POSTGRES:
        return
    row=c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='corrections'").fetchone()
    sql=(row['sql'] or '') if row else ''
    if 'delivery_id INTEGER UNIQUE' in sql or 'UNIQUE' in sql.upper():
        c.execute('ALTER TABLE corrections RENAME TO corrections_old')
        c.execute('CREATE TABLE corrections(id INTEGER PRIMARY KEY, delivery_id INTEGER, requested_by_driver_id INTEGER, requested_at TEXT, fields_json TEXT, driver_note TEXT, status TEXT, resolved_at TEXT)')
        c.execute('INSERT INTO corrections(id,delivery_id,requested_by_driver_id,requested_at,fields_json,driver_note,status,resolved_at) SELECT id,delivery_id,requested_by_driver_id,requested_at,fields_json,driver_note,status,resolved_at FROM corrections_old')
        c.execute('DROP TABLE corrections_old')
        c.commit()

def migrate_document_return_final(c):
    """V19.2.8: add branch-owned document return quantity."""
    if USE_POSTGRES:
        rows=c.execute("""SELECT column_name FROM information_schema.columns
                          WHERE table_schema=current_schema() AND table_name='deliveries'
                            AND column_name='document_return_final'""").fetchall()
        if not rows:
            c.execute("SET LOCAL statement_timeout TO '60s'")
            c.execute("SET LOCAL lock_timeout TO '8s'")
            c.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS document_return_final INTEGER")
    else:
        existing={r['name'] for r in c.execute('PRAGMA table_info(deliveries)').fetchall()}
        if 'document_return_final' not in existing:
            c.execute('ALTER TABLE deliveries ADD COLUMN document_return_final INTEGER')
    c.commit()

def migrate_v1929(c):
    """V19.2.27: void metadata, carried items and editable receipt time."""
    cols=[('receipt_at','TEXT'),('voided_at','TEXT'),('voided_by','INTEGER'),('void_reason','TEXT'),('admin_closed_at','TEXT'),('admin_closed_by','INTEGER'),('admin_close_reason','TEXT')]
    if USE_POSTGRES:
        rows=c.execute("""SELECT column_name FROM information_schema.columns
                          WHERE table_schema=current_schema() AND table_name='deliveries'""").fetchall()
        existing={r['column_name'] for r in rows}
        missing=[(name,typ) for name,typ in cols if name not in existing]
        if missing:
            c.execute("SET LOCAL statement_timeout TO '60s'")
            c.execute("SET LOCAL lock_timeout TO '8s'")
            for name,typ in missing:
                c.execute(f'ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS {name} {typ}')
        # V19.2.27: Oregon/Singapore may auto-deploy the same commit concurrently
        # while sharing one Neon database. PostgreSQL's CREATE TABLE IF NOT EXISTS
        # can still race at pg_type creation, so serialize this schema creation.
        c.execute("SET LOCAL statement_timeout TO '60s'")
        c.execute("SELECT pg_advisory_xact_lock(19290)")
        exists=c.execute("SELECT to_regclass('public.delivery_items') AS rel").fetchone()
        if not exists or not exists.get('rel'):
            c.execute("""CREATE TABLE delivery_items(
                id BIGSERIAL PRIMARY KEY,
                delivery_id INTEGER NOT NULL,
                item_type TEXT NOT NULL,
                item_name TEXT DEFAULT '',
                quantity INTEGER NOT NULL DEFAULT 0,
                created_by INTEGER,
                updated_at TEXT
            )""")
    else:
        existing={r['name'] for r in c.execute('PRAGMA table_info(deliveries)').fetchall()}
        for name,typ in cols:
            if name not in existing:
                c.execute(f'ALTER TABLE deliveries ADD COLUMN {name} {typ}')
        c.execute("""CREATE TABLE IF NOT EXISTS delivery_items(
            id INTEGER PRIMARY KEY,
            delivery_id INTEGER NOT NULL,
            item_type TEXT NOT NULL,
            item_name TEXT DEFAULT '',
            quantity INTEGER NOT NULL DEFAULT 0,
            created_by INTEGER,
            updated_at TEXT
        )""")
    c.execute('CREATE INDEX IF NOT EXISTS idx_delivery_items_delivery_id ON delivery_items(delivery_id)')
    c.commit()

def repair_shilin_identity(c):
    """Preserve the original branch identity; never merge historical records."""
    old=c.execute("SELECT * FROM branches WHERE code='K13S'").fetchone()
    current=c.execute("SELECT * FROM branches WHERE code='K13'").fetchone()
    if old and not current:
        c.execute("UPDATE branches SET code='K13',name='士林' WHERE id=?",(old['id'],))
        audit(c,'SYSTEM',None,'SYSTEM','REPAIR_SHILIN_CODE','BRANCH',old['id'],
              before={'code':'K13S','name':old['name']},after={'code':'K13','name':'士林'})
    elif old and current and old['active']:
        c.execute('UPDATE branches SET active=0 WHERE id=?',(old['id'],))
        audit(c,'SYSTEM',None,'SYSTEM','SHILIN_IDENTITY_CONFLICT','BRANCH',old['id'],
              before={'active':old['active']},after={'active':0,'canonical_branch_id':current['id']},
              reason='K13 與 K13S 同時存在；保留兩者歷史，不自動合併，須人工檢查舊站待配送資料')


def migrate_official_routes_and_branches(c):
    lock_schedule_writes(c)
    repair_shilin_identity(c)
    branch_pin=os.getenv('DEMO_BRANCH_PIN') or ('1234' if APP_ENV!='production' else None)
    for rid in range(1,7):
        row=c.execute('SELECT id FROM routes WHERE id=?',(rid,)).fetchone()
        if row: c.execute('UPDATE routes SET code=?,name=?,active=1 WHERE id=?',(str(rid),f'路線{rid}',rid))
        else: c.execute('INSERT INTO routes(id,code,name,active) VALUES(?,?,?,1)',(rid,str(rid),f'路線{rid}'))
    for rid,stops in OFFICIAL_ROSTER.items():
        for order,(code,name) in enumerate(stops,1):
            row=c.execute('SELECT id FROM branches WHERE code=?',(code,)).fetchone()
            if row:
                c.execute('UPDATE branches SET name=?,route_id=?,stop_order=?,active=1 WHERE id=?',(name,rid,order,row['id']))
            else:
                if not branch_pin: raise RuntimeError('Missing required production environment variable: DEMO_BRANCH_PIN')
                raw=secrets.token_urlsafe(24)
                cur=c.execute('INSERT INTO branches(code,name,route_id,stop_order,active,pin_hash,access_token_hash,qr_created_at) VALUES(?,?,?,?,1,?,?,?)',
                              (code,name,rid,order,hash_secret(branch_pin),thash(raw),now()))
                bid=cur.lastrowid
                c.execute('INSERT INTO audit_logs(actor_type,role,action,entity_type,entity_id,after_json,created_at) VALUES(?,?,?,?,?,?,?)',
                          ('SYSTEM','SYSTEM','SEED_OFFICIAL_BRANCH_TOKEN','BRANCH',str(bid),json.dumps({'token':raw},ensure_ascii=False),now()))
    # Old B001-B080 demo branches are disabled, never deleted.
    c.execute("UPDATE branches SET active=0 WHERE code LIKE 'B___' AND length(code)=4")
    c.execute("INSERT INTO app_settings(key,value) VALUES('OFFICIAL_ROSTER_V183_PG',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(now(),))
    c.commit()


def migrate_default_route_drivers(c):
    # Keep support/legacy drivers; add the five official drivers if missing.
    driver_ids={}
    for rid,name in DEFAULT_ROUTE_DRIVER_NAMES.items():
        row=c.execute('SELECT id FROM drivers WHERE name=? ORDER BY active DESC,id LIMIT 1',(name,)).fetchone()
        if not row:
            cur=c.execute('INSERT INTO drivers(name,active) VALUES(?,1)',(name,))
            did=cur.lastrowid
        else:
            did=row['id']
            c.execute('UPDATE drivers SET active=1 WHERE id=?',(did,))
        driver_ids[rid]=did
        c.execute(
            "INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (f'DEFAULT_ROUTE_DRIVER_{rid}',str(did))
        )

    # Apply defaults to today's route only if that route has not started.
    d=today()
    for rid,did in driver_ids.items():
        dr=c.execute(
            'SELECT id,driver_signed_at FROM daily_routes WHERE service_date=? AND route_id=?',
            (d,rid)
        ).fetchone()
        if not dr:
            continue
        started=c.execute(
            """SELECT 1 FROM deliveries
               WHERE daily_route_id=? AND
                 (document_original IS NOT NULL OR outbound_original IS NOT NULL OR
                  branch_signed_at IS NOT NULL OR driver_confirmed_at IS NOT NULL)
               LIMIT 1""",
            (dr['id'],)
        ).fetchone()
        if not started and not dr['driver_signed_at']:
            c.execute('UPDATE daily_routes SET driver_id=? WHERE id=?',(did,dr['id']))

    c.execute(
        "INSERT INTO app_settings(key,value) VALUES('DEFAULT_ROUTE_DRIVERS_V1832',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (now(),)
    )
    c.commit()


def stabilize_accounts_and_today_drivers(c):
    """
    V18.3.4 startup-safe migration:
    - Ensure both ADMIN / SECRETARY accounts exist without overwriting existing passwords.
    - One-time force today's 6 routes to the requested official default drivers.
    - Deactivate old demo/test drivers instead of deleting them, preserving historical references.
    """
    # Core accounts: create only when missing.
    admin=c.execute("SELECT id FROM users WHERE username=?",(ADMIN_USERNAME,)).fetchone()
    if not admin:
        pw=initial_secret('ADMIN_INITIAL_PASSWORD','85017306')
        c.execute(
            'INSERT INTO users(username,password_hash,role,email,is_active) VALUES(?,?,?,?,1)',
            (ADMIN_USERNAME,hash_secret(pw),'ADMIN',RESET_EMAIL)
        )
    sec=c.execute("SELECT id FROM users WHERE username=?",(SECRETARY_USERNAME,)).fetchone()
    if not sec:
        pw=initial_secret('SECRETARY_INITIAL_PASSWORD','03751080')
        c.execute(
            'INSERT INTO users(username,password_hash,role,email,is_active) VALUES(?,?,?,?,1)',
            (SECRETARY_USERNAME,hash_secret(pw),'SECRETARY',RESET_EMAIL)
        )

    # Independent secretariat account. Never overwrite a changed password.
    office=c.execute("SELECT id FROM users WHERE username=?",('secretariat',)).fetchone()
    if not office:
        pw=initial_secret('SECRETARIAT_INITIAL_PASSWORD',secrets.token_urlsafe(24))
        c.execute('INSERT INTO users(username,password_hash,role,email,is_active) VALUES(?,?,?,?,1)',
                  ('secretariat',hash_secret(pw),'SECRETARIAT',RESET_EMAIL))

    # One-time correction for the already-created current day.
    # This intentionally fixes today's old 王/李/陳/林/張 assignment.
    key='FORCE_TODAY_DEFAULT_DRIVERS_V1834'
    if not c.execute('SELECT 1 FROM app_settings WHERE key=?',(key,)).fetchone():
        d=today()
        for rid in range(1,7):
            did=default_driver_id(c,rid)
            dr=c.execute(
                'SELECT id FROM daily_routes WHERE service_date=? AND route_id=?',
                (d,rid)
            ).fetchone()
            if dr:
                c.execute('UPDATE daily_routes SET driver_id=? WHERE id=?',(did,dr['id']))
        c.execute(
            'INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
            (key,now())
        )

    # Keep historical integrity: old demo/test drivers are only deactivated.
    legacy_names=('王先生','李先生','陳先生','林先生','張先生','測試司機')
    placeholders=','.join('?' for _ in legacy_names)
    c.execute(
        f"UPDATE drivers SET active=0 WHERE name IN ({placeholders})",
        legacy_names
    )
    c.commit()

def default_driver_id(c, route_id):
    row=c.execute(
        'SELECT value FROM app_settings WHERE key=?',
        (f'DEFAULT_ROUTE_DRIVER_{route_id}',)
    ).fetchone()
    if row:
        try:
            did=int(row['value'])
            if c.execute('SELECT 1 FROM drivers WHERE id=? AND active=1',(did,)).fetchone():
                return did
        except Exception:
            pass

    name=DEFAULT_ROUTE_DRIVER_NAMES.get(int(route_id))
    if name:
        row=c.execute(
            'SELECT id FROM drivers WHERE name=? AND active=1 ORDER BY id LIMIT 1',
            (name,)
        ).fetchone()
        if row:
            return row['id']

    row=c.execute('SELECT id FROM drivers WHERE active=1 ORDER BY id LIMIT 1').fetchone()
    if not row:
        raise RuntimeError('No active driver available')
    return row['id']

def apply_demo_branch_limit(c):
    raise RuntimeError('Destructive demo cleanup is disabled; no reset interface is provided')


def reset_test_day_once(c):
    raise RuntimeError('Destructive test reset is disabled; no reset interface is provided')


def is_report_locked(c, service_date=None):
    d=service_date or today()
    r=c.execute("SELECT status FROM daily_reports WHERE service_date=?",(d,)).fetchone()
    return bool(r and r['status'] in ('LOCKED','AMENDING'))

def manual_document_workday(c, service_date, branch_id=None):
    """Existing calendar: Mon-Fri, global closures (including configured holidays)
    and branch STOP. A branch's fixed weekdays deliberately do not restrict this.
    ADD never overrides a closed day or weekend for manual document postponement.
    """
    if date.fromisoformat(service_date).isoweekday() > 5:
        return False
    if c.execute('SELECT 1 FROM global_closures WHERE service_date=?', (service_date,)).fetchone():
        return False
    if branch_id is not None:
        entry = c.execute('SELECT exception_type FROM delivery_exceptions WHERE service_date=? AND branch_id=?',
                          (service_date, branch_id)).fetchone()
        if entry and entry['exception_type'] != 'ADD':
            return False
    return True


def branch_expected_on(c,b,service_date):
    if not b['active']:
        return False
    if c.execute('SELECT 1 FROM global_closures WHERE service_date=?',(service_date,)).fetchone():
        return False
    ex=c.execute('SELECT exception_type FROM delivery_exceptions WHERE service_date=? AND branch_id=?',(service_date,b['id'])).fetchone()
    if ex:
        return ex['exception_type']=='ADD'
    weekday=str(date.fromisoformat(service_date).isoweekday())
    days=[x.strip() for x in (b['delivery_weekdays'] or '').split(',') if x.strip()]
    return bool(b['active']) and weekday in days

# A disabled branch may still have real receipts or in-progress work. Keep
# those rows eligible for reconciliation and historical reporting.
INACTIVE_UNSTARTED_SQL = """(x.status IN ('WAITING_SECRETARY','WAITING_DRIVER','VOID') OR
        (x.status='WAITING_BRANCH' AND x.outbound_original IS NULL AND x.outbound_final IS NULL))
    AND x.branch_signature IS NULL AND x.branch_signed_at IS NULL
    AND x.receipt_at IS NULL AND x.driver_confirmed_at IS NULL
    AND x.correction_signature IS NULL
    AND EXISTS(SELECT 1 FROM branches disabled WHERE disabled.id=x.branch_id AND disabled.active=0)"""
OPERATING_DELIVERY_SQL = f"NOT ({INACTIVE_UNSTARTED_SQL})"


def lock_schedule_writes(c):
    # All schedule/prefill/dispatch writers share this transaction lock.
    if USE_POSTGRES:
        c.execute('SELECT pg_advisory_xact_lock(194020)')
    elif not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')


def activate_today_prefills(c, commit=True):
    """Promote saved outbound prefills on the service date, not the night before.
    Never copy quantities, infer zero for blanks, or reopen signed/closed work.
    """
    day=today()
    sql="""SELECT x.id,x.status,x.outbound_final FROM deliveries x
        JOIN branches b ON b.id=x.branch_id AND b.active=1
        JOIN daily_routes dr ON dr.id=x.daily_route_id AND dr.status='ACTIVE'
        LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id
        WHERE x.service_date=? AND x.status IN ('WAITING_SECRETARY','WAITING_DRIVER')
        AND x.outbound_final IS NOT NULL AND x.outbound_final>=0
        AND x.branch_signed_at IS NULL AND x.branch_signature IS NULL
        AND x.driver_confirmed_at IS NULL AND x.receipt_at IS NULL
        AND x.correction_signature IS NULL
        AND dr.driver_signature IS NULL AND dr.driver_signed_at IS NULL
        AND dr.secretary_signature IS NULL AND dr.secretary_signed_at IS NULL
        AND NOT EXISTS(SELECT 1 FROM route_segment_signatures ss WHERE ss.daily_route_id=dr.id AND ss.driver_id=COALESCE(a.driver_id,dr.driver_id))
        AND NOT EXISTS(SELECT 1 FROM global_closures gc WHERE gc.service_date=x.service_date)
        AND NOT EXISTS(SELECT 1 FROM delivery_exceptions ex WHERE ex.service_date=x.service_date AND ex.branch_id=x.branch_id AND ex.exception_type<>'ADD')
        AND EXISTS(SELECT 1 FROM audit_logs al WHERE al.entity_type='DELIVERY'
          AND al.entity_id=CAST(x.id AS TEXT) AND al.action='PREFILL_TOMORROW_OUTBOUND')"""
    if not c.execute(sql,(day,)).fetchone():
        return 0
    lock_schedule_writes(c)
    if is_report_locked(c,day):
        if commit: c.commit()
        return 0
    rows=c.execute(sql,(day,)).fetchall()
    for row in rows:
        c.execute("UPDATE deliveries SET status='WAITING_BRANCH',row_version=row_version+1 WHERE id=?",(row['id'],))
        audit(c,'SYSTEM',None,'SYSTEM','DRIVER_PREFILL_READY','DELIVERY',row['id'],
              before={'status':row['status']},after={'status':'WAITING_BRANCH','service_date':day,'qty':row['outbound_final']})
    if commit: c.commit()
    return len(rows)


def rebuild_service_date(c, service_date, commit=True):
    lock_schedule_writes(c)
    # Idempotent / concurrency-safe day builder for PostgreSQL.
    # It is safe for dashboard, prefill and schedule refresh to call this repeatedly.
    try:
        date.fromisoformat(service_date)
    except:
        raise ValueError('service_date must be YYYY-MM-DD')

    if is_report_locked(c, service_date):
        if commit: c.commit()
        return

    route_map={}
    routes=c.execute('SELECT * FROM routes WHERE active=1 ORDER BY id').fetchall()
    for r in routes:
        dr=c.execute(
            'SELECT * FROM daily_routes WHERE service_date=? AND route_id=?',
            (service_date,r['id'])
        ).fetchone()
        if not dr:
            driver=default_driver_id(c,r['id'])
            if USE_POSTGRES:
                c.execute(
                    '''INSERT INTO daily_routes(service_date,route_id,driver_id)
                       VALUES(?,?,?)
                       ON CONFLICT(service_date,route_id) DO NOTHING''',
                    (service_date,r['id'],driver)
                )
            else:
                try:
                    c.execute(
                        'INSERT INTO daily_routes(service_date,route_id,driver_id) VALUES(?,?,?)',
                        (service_date,r['id'],driver)
                    )
                except Exception:
                    pass
            dr=c.execute(
                'SELECT * FROM daily_routes WHERE service_date=? AND route_id=?',
                (service_date,r['id'])
            ).fetchone()
        if dr and dr['status']=='ACTIVE' and not dr['driver_signed_at'] and not dr['driver_signature'] and not dr['secretary_signed_at'] and not dr['secretary_signature']:
            route_map[r['id']]=dr['id']

    branches=c.execute('SELECT * FROM branches ORDER BY id').fetchall()
    for b in branches:
        expected=branch_expected_on(c,b,service_date)
        existing=c.execute(
            'SELECT * FROM deliveries WHERE service_date=? AND branch_id=?',
            (service_date,b['id'])
        ).fetchone()

        if expected and not existing and b['route_id'] in route_map:
            if USE_POSTGRES:
                c.execute(
                    '''INSERT INTO deliveries(service_date,daily_route_id,branch_id,status)
                       VALUES(?,?,?,?)
                       ON CONFLICT(service_date,branch_id) DO NOTHING''',
                    (service_date,route_map[b['route_id']],b['id'],'WAITING_SECRETARY')
                )
            else:
                try:
                    c.execute(
                        'INSERT INTO deliveries(service_date,daily_route_id,branch_id,status) VALUES(?,?,?,?)',
                        (service_date,route_map[b['route_id']],b['id'],'WAITING_SECRETARY')
                    )
                except Exception:
                    pass

        # Existing deliveries are not recreated on schedule changes.
        # Explicit schedule operations own cancellation.
    if service_date==today():
        activate_today_prefills(c,commit=False)
    if commit: c.commit()

def next_service_date():
    return (date.fromisoformat(today()) + timedelta(days=1)).isoformat()

def ensure_today(c):
    rebuild_service_date(c,today())


def audit(c, actor_type, actor_id, role, action, etype, eid, before=None, after=None, reason=None):
    c.execute('INSERT INTO audit_logs(actor_type,actor_id,role,action,entity_type,entity_id,before_json,after_json,reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',(actor_type,str(actor_id or ''),role,action,etype,str(eid),json.dumps(before,ensure_ascii=False) if before is not None else None,json.dumps(after,ensure_ascii=False) if after is not None else None,reason,now()))

@app.on_event('startup')
def validate_startup_schema():
    # Startup is read-only: explicit init/migrate must precede serving requests.
    from app.schema import validate_schema
    c=db()
    try:
        validate_schema(c)
        # One-time, idempotent account provisioning for existing production databases.
        # Preserve all existing users and any password the secretariat has changed.
        if not c.execute("SELECT 1 FROM users WHERE username=?", ('secretariat',)).fetchone():
            initial_password = initial_secret('SECRETARIAT_INITIAL_PASSWORD', secrets.token_urlsafe(24))
            c.execute(
                'INSERT INTO users(username,password_hash,role,email,is_active) VALUES(?,?,?,?,1)',
                ('secretariat', hash_secret(initial_password), 'SECRETARIAT', RESET_EMAIL)
            )
            c.commit()
    finally:
        c.close()

def current_user(req):
    auth=req.headers.get('Authorization','')
    tok=auth[7:] if auth.startswith('Bearer ') else req.cookies.get('session')
    if not tok: return None
    c=db(); r=c.execute('SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?',(thash(tok),now())).fetchone(); c.close(); return dict(r) if r else None

def require_user(req, roles=None):
    u=current_user(req)
    if not u: raise HTTPException(401,'UNAUTHENTICATED')
    if u['role']=='SECRETARIAT':
        # Same operational permissions as SECRETARY on the seven secretariat
        # pages, but no branch/driver administration or security management.
        path=req.url.path
        method=req.method
        operational_prefixes=(
            '/api/dashboard/', '/api/pending-', '/api/secretary/',
            '/api/schedule-exceptions', '/api/deliveries/',
            '/api/history/', '/api/reports/', '/api/email/',
            '/api/route-handoffs', '/api/events', '/api/emergency-dispatch', '/api/office-driver-info',
        )
        read_only_directories=(
            '/api/branches', '/api/drivers', '/api/routes',
            '/api/daily-routes',
        )
        allowed=(
            any(path.startswith(prefix) for prefix in operational_prefixes)
            or (method=='GET' and path in read_only_directories)
            or (path.startswith('/api/routes/') and (
                path.endswith('/signed-summary')
                or path.endswith('/secretary-sign')
                or path.endswith('/driver-signatures')
            ))
            or (path.startswith('/api/daily-routes/') and
                method=='GET' and path.endswith('/handoff-options'))
            or path in ('/api/account/change-password','/api/account/security')
        )
        if not allowed:
            raise HTTPException(403,'FORBIDDEN')
        # Preserve ADMIN-only operations even inside permitted page prefixes.
        if roles and 'SECRETARY' not in roles and 'SECRETARIAT' not in roles:
            raise HTTPException(403,'FORBIDDEN')
    elif roles and u['role'] not in roles:
        raise HTTPException(403,'FORBIDDEN')
    return u

async def publish(event):
    dead=[]
    for q in list(subscribers):
        try:q.put_nowait(event)
        except:dead.append(q)
    for q in dead: subscribers.discard(q)


@app.get('/api/dashboard/monthly-route-cumulative')
def dashboard_monthly_route_cumulative(req:Request, month:str=''):
    require_user(req,['ADMIN','SECRETARY'])
    try:
        first=date.fromisoformat((month or today()[:7])+'-01')
    except:
        raise HTTPException(400,'月份格式錯誤')
    nxt=date(first.year+1,1,1) if first.month==12 else date(first.year,first.month+1,1)
    c=db()
    try:
        rows=c.execute(
            f"""SELECT dr.service_date, dr.route_id,
                      COALESCE(SUM(x.document_final),0) document_qty,
                      SUM(CASE WHEN {PENDING_DOCUMENT_SQL} THEN 1 ELSE 0 END) document_corrections_pending,
                      COALESCE(SUM(COALESCE(x.document_return_final,0)),0) document_return_qty,
                      COALESCE(SUM(x.outbound_final),0) outbound_qty,
                      COALESCE(SUM(COALESCE(x.inbound_final,0)),0) inbound_qty
               FROM daily_routes dr
               JOIN deliveries x ON x.daily_route_id=dr.id
               WHERE dr.service_date>=? AND dr.service_date<? AND x.status<>'VOID' AND (x.service_date<'{today()}' OR {OPERATING_DELIVERY_SQL})
               GROUP BY dr.service_date,dr.route_id
               ORDER BY dr.service_date,dr.route_id""",
            (first.isoformat(),nxt.isoformat())
        ).fetchall()
        daily={}
        route_totals={str(i):{'document':0,'document_return':0,'outbound':0,'inbound':0} for i in range(1,7)}
        grand={'document':0,'document_return':0,'outbound':0,'inbound':0}
        for r in rows:
            item={'route_id':int(r['route_id']),'document_corrections_pending':int(r['document_corrections_pending']),
                  'document':int(r['document_qty'] or 0),
                  'document_return':int(r['document_return_qty'] or 0),
                  'outbound':int(r['outbound_qty'] or 0),
                  'inbound':int(r['inbound_qty'] or 0)}
            ds=str(r['service_date'])
            daily.setdefault(ds,[]).append(item)
            rt=route_totals.setdefault(str(item['route_id']),{'document':0,'document_return':0,'outbound':0,'inbound':0})
            for k in ('document','document_return','outbound','inbound'):
                rt[k]+=item[k]; grand[k]+=item[k]
        return {'month':first.strftime('%Y-%m'),
                'daily':[{'date':d,'routes':daily[d]} for d in sorted(daily)],
                'route_totals':route_totals,
                'grand_total':grand}
    finally:
        c.close()


@app.get('/health')
def health(): return {'ok':True,'environment':APP_ENV}

@app.middleware('http')
async def no_cache_versioned_assets(request:Request, call_next):
    response=await call_next(request)
    if request.url.path=='/' or request.url.path.startswith('/static/') or request.url.path.startswith('/api/secretary/documents/prefill-v4'):
        response.headers['Cache-Control']='no-store, no-cache, must-revalidate, max-age=0'
        response.headers['X-App-Version']=APP_VERSION
    return response

@app.get('/api/version')
def api_version():
    return {'version':APP_VERSION,'database':'postgresql' if USE_POSTGRES else 'sqlite','prefill_api':'v4'}

@app.get('/', response_class=HTMLResponse)
def home():
    return HTMLResponse((STATIC/'index.html').read_text(encoding='utf-8'),headers={'Cache-Control':'no-store, no-cache, must-revalidate, max-age=0'})
@app.get('/branch', response_class=HTMLResponse)
@app.get('/branch/desktop', response_class=HTMLResponse)
def branch_desktop_page():
    return HTMLResponse('<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>分館簽收</title><p>請使用所屬分館專屬網址或掃描固定 QR Code。若無網址，請聯絡管理員。</p></html>',headers={'Cache-Control':'no-store'})

@app.get('/branch/{token}', response_class=HTMLResponse)
def branch_page(token:str):
    from html import escape
    c=db()
    try:
        b=c.execute('SELECT name FROM branches WHERE access_token_hash=? AND active=1',(thash(token),)).fetchone()
    finally:
        c.close()
    if not b:
        return HTMLResponse('<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>分館簽收</title><p>QR Code 無效或已停用，請聯絡管理員。</p></html>',
                            status_code=404,headers={'Cache-Control':'no-store'})
    page=(STATIC/'branch.html').read_text(encoding='utf-8')
    page=page.replace('__BRANCH_TOKEN__',escape(token,quote=True),1)
    page=page.replace('__BRANCH_NAME__',escape(b['name'],quote=True),1)
    return HTMLResponse(page,headers={'Cache-Control':'no-store'})
DRIVER_PAGE_HEADERS = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'}
DRIVER_PUBLIC_ID_PATTERN = r'[A-Za-z0-9_-]{24}'


def legacy_driver_link(c, token):
    return c.execute("""SELECT d.id,d.name FROM driver_activation_tokens t
        JOIN drivers d ON d.id=t.driver_id WHERE t.token_hash=? AND t.revoked_at IS NULL AND d.active=1""",
        (thash(token),)).fetchone() if re.fullmatch(r'[A-Za-z0-9_-]{1,128}',token) else None


def driver_public_id(c, driver_id):
    c.execute("""INSERT INTO driver_login_links(driver_id,public_id) VALUES(?,?)
        ON CONFLICT(driver_id) DO NOTHING""",(driver_id,secrets.token_urlsafe(18)))
    return c.execute('SELECT public_id FROM driver_login_links WHERE driver_id=?',(driver_id,)).fetchone()['public_id']


@app.get('/activate-driver/{token}')
def driver_activate_page(token:str):
    c=db()
    try:
        driver=legacy_driver_link(c,token)
        if not driver:
            raise HTTPException(404,'請向管理員確認司機登入網址')
        public_id=driver_public_id(c,driver['id'])
        c.commit()
    finally:
        c.close()
    return RedirectResponse('/driver/'+public_id,status_code=303,headers=DRIVER_PAGE_HEADERS)


@app.get('/driver', response_class=HTMLResponse)
def driver_page():
    return HTMLResponse((STATIC/'driver.html').read_text(encoding='utf-8'),headers=DRIVER_PAGE_HEADERS)


@app.get('/driver/{public_id}', response_class=HTMLResponse)
def driver_login_page(public_id:str):
    from html import escape
    driver=None
    if re.fullmatch(DRIVER_PUBLIC_ID_PATTERN,public_id):
        c=db()
        try:
            driver=c.execute("""SELECT d.id,d.name FROM driver_login_links l JOIN drivers d ON d.id=l.driver_id
                WHERE l.public_id=? AND d.active=1""",(public_id,)).fetchone()
        finally:
            c.close()
    page=(STATIC/'driver.html').read_text(encoding='utf-8')
    return HTMLResponse(page.replace('__DRIVER_LOGIN_ID__',public_id if driver else '',1)
        .replace('__DRIVER_NAME__',escape(driver['name'],quote=True) if driver else '',1),headers=DRIVER_PAGE_HEADERS)


@app.get('/reset-password', response_class=HTMLResponse)
def reset_page(): return (STATIC/'reset.html').read_text(encoding='utf-8')

def _login_db(username,password):
    c=db()
    try:
        u=c.execute('SELECT * FROM users WHERE username=? AND is_active=1',(username,)).fetchone()
        if not u or not verify_secret(password,u['password_hash']):
            raise HTTPException(401,'帳號或密碼錯誤')
        tok=secrets.token_urlsafe(32)
        c.execute('INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)',(thash(tok),u['id'],future_iso(hours=12)))
        audit(c,'USER',u['id'],u['role'],'LOGIN','USER',u['id'])
        c.commit()
        return {'ok':True,'role':u['role'],'token':tok}
    except:
        try: c.rollback()
        except: pass
        raise
    finally:
        c.close()

@app.post('/api/auth/login')
async def login(req:Request):
    p=await req.json()
    result=await asyncio.to_thread(_login_db,p.get('username',''),p.get('password',''))
    r=JSONResponse(result)
    r.set_cookie('session',result['token'],httponly=True,samesite='lax',secure=(APP_ENV=='production'),max_age=43200)
    return r
@app.post('/api/auth/logout')
def logout(req:Request):
    auth=req.headers.get('Authorization',''); tok=auth[7:] if auth.startswith('Bearer ') else req.cookies.get('session'); c=db();
    if tok:c.execute('DELETE FROM sessions WHERE token_hash=?',(thash(tok),));c.commit()
    c.close(); r=JSONResponse({'ok':True});r.delete_cookie('session');return r
@app.get('/api/auth/me')
def me(req:Request):
    u=current_user(req); return {'user': {'username':u['username'],'role':u['role']} if u else None}
@app.post('/api/auth/password/forgot')
async def forgot(req:Request):
    p=await req.json(); username=(p.get('username') or '').strip(); c=db(); u=c.execute('SELECT * FROM users WHERE username=?',(username,)).fetchone(); demo=None
    if u:
        raw=secrets.token_urlsafe(32); c.execute('INSERT INTO password_resets(user_id,token_hash,expires_at,created_at) VALUES(?,?,?,?)',(u['id'],thash(raw),future_iso(minutes=30),now())); c.commit()
        reset_url=APP_BASE_URL+f'/reset-password?token={raw}'
        if APP_ENV!='production' or DEMO_RESET_LINKS: demo=reset_url
        cfg=gmail_config(); subject='圖書物流系統密碼重設'; body=f'帳號：{username}\n\n請於 30 分鐘內使用以下連結重設密碼：\n{reset_url}\n\n若非本人操作，請忽略此信。'
        lid=email_log_create(c,'password_reset',subject,[RESET_EMAIL],[],[],cfg['from_address'],'SYSTEM',period=today())
        c.commit()
        result=await asyncio.to_thread(gmail_send_email,[RESET_EMAIL],subject,body,None,[],[],None,'password_reset:'+str(u['id'])+':'+str(raw))
        email_log_finish(c,lid,result); c.commit()
    c.close(); return {'ok':True,'message':'若帳號存在，系統已寄送重設連結。','demo_reset_url':demo}
@app.post('/api/auth/password/reset')
async def reset(req:Request):
    p=await req.json(); c=db(); r=c.execute('SELECT * FROM password_resets WHERE token_hash=? AND used_at IS NULL AND expires_at>?',(thash(p.get('token','')),now())).fetchone()
    if not r: c.close(); raise HTTPException(400,'重設連結無效或已過期')
    c.execute('UPDATE users SET password_hash=? WHERE id=?',(hash_secret(p.get('new_password','')),r['user_id'])); c.execute('UPDATE password_resets SET used_at=? WHERE id=?',(now(),r['id'])); c.execute('DELETE FROM sessions WHERE user_id=?',(r['user_id'],)); c.commit(); c.close(); return {'ok':True}


@app.post('/api/account/change-password')
async def change_own_password(req:Request):
    u=require_user(req,['ADMIN','SECRETARY','SECRETARIAT']); p=await req.json(); current=p.get('current_password',''); newp=p.get('new_password',''); confirm=p.get('confirm_password','')
    if newp!=confirm: raise HTTPException(400,'兩次新密碼不一致')
    if len(newp)<8: raise HTTPException(400,'新密碼至少 8 碼')
    c=db(); fresh=c.execute('SELECT * FROM users WHERE id=?',(u['id'],)).fetchone()
    if not fresh or not verify_secret(current,fresh['password_hash']): c.close(); raise HTTPException(400,'目前密碼錯誤')
    c.execute('UPDATE users SET password_hash=? WHERE id=?',(hash_secret(newp),u['id'])); c.execute('DELETE FROM sessions WHERE user_id=? AND token_hash!=?',(u['id'], thash((req.headers.get('Authorization','')[7:] if req.headers.get('Authorization','').startswith('Bearer ') else req.cookies.get('session','')))))
    audit(c,'USER',u['id'],u['role'],'CHANGE_OWN_PASSWORD','USER',u['id']); c.commit(); c.close(); return {'ok':True}

@app.post('/api/account/reset-secretary-password')
async def reset_secretary_password(req:Request):
    u=require_user(req,['ADMIN']); p=await req.json(); admin_password=p.get('admin_password',''); newp=p.get('new_password',''); confirm=p.get('confirm_password','')
    if newp!=confirm: raise HTTPException(400,'兩次新密碼不一致')
    if len(newp)<8: raise HTTPException(400,'新密碼至少 8 碼')
    c=db(); admin=c.execute('SELECT * FROM users WHERE id=?',(u['id'],)).fetchone()
    if not admin or not verify_secret(admin_password,admin['password_hash']): c.close(); raise HTTPException(400,'管理者密碼驗證失敗')
    target=(p.get('target_username') or SECRETARY_USERNAME).strip()
    if target not in (SECRETARY_USERNAME,'secretariat'): c.close(); raise HTTPException(400,'不可重設此帳號')
    sec=c.execute('SELECT * FROM users WHERE username=?',(target,)).fetchone()
    if not sec: c.close(); raise HTTPException(404,'找不到總館帳號')
    c.execute('UPDATE users SET password_hash=? WHERE id=?',(hash_secret(newp),sec['id'])); c.execute('DELETE FROM sessions WHERE user_id=?',(sec['id'],)); audit(c,'USER',u['id'],u['role'],'RESET_SECRETARY_PASSWORD','USER',sec['id']); c.commit(); c.close(); return {'ok':True}

@app.get('/api/account/security')
def account_security(req:Request):
    u=require_user(req,['ADMIN','SECRETARY','SECRETARIAT']); c=db(); rows=[dict(x) for x in c.execute("SELECT username,role,email,is_active FROM users WHERE role IN ('ADMIN','SECRETARY','SECRETARIAT') ORDER BY id").fetchall()]; c.close(); return {'current':{'username':u['username'],'role':u['role']},'accounts':rows}

def route_code_order(column='r.code'):
    """Order numeric route codes by value, then other codes by binary text."""
    collation='"C"' if USE_POSTGRES else '"BINARY"'
    numeric=f"({column} <> '' AND ltrim({column},'0123456789') = '')"
    digits=f"ltrim({column},'0')"
    # Compare significant digit count and then digits without integer overflow.
    return (f"CASE WHEN {numeric} THEN 0 ELSE 1 END, "
            f"CASE WHEN {numeric} THEN length({digits}) END, "
            f"(CASE WHEN {numeric} THEN {digits} END) COLLATE {collation}, "
            f"{column} COLLATE {collation}")


@app.get('/api/dashboard/today')
def dashboard(req:Request):
    require_user(req,['ADMIN','SECRETARY','SECRETARIAT']); c=db(); ensure_today(c)
    rows=c.execute(f"SELECT status,COUNT(*) n FROM deliveries x WHERE service_date=? AND status<>'VOID' AND {OPERATING_DELIVERY_SQL} GROUP BY status",(today(),)).fetchall(); counts={r['status']:r['n'] for r in rows}; total=sum(counts.values()); completed=counts.get('STOP_COMPLETED',0)+counts.get('LATE_BRANCH_PENDING',0)+counts.get('ADMIN_CLOSED',0)
    routes=c.execute(f'''SELECT dr.id,r.code,r.name,d.name driver,
        (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}) total,
        (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status IN ('STOP_COMPLETED','LATE_BRANCH_PENDING','ADMIN_CLOSED')) completed,
        dr.status
        FROM daily_routes dr
        JOIN routes r ON r.id=dr.route_id
        LEFT JOIN drivers d ON d.id=dr.driver_id
        WHERE dr.service_date=?
        ORDER BY {route_code_order()}''',(today(),)).fetchall()
    c.close(); return {'date':today(),'total':total,'completed':completed,'waiting_branch':counts.get('WAITING_BRANCH',0),'late_pending':counts.get('LATE_BRANCH_PENDING',0),'waiting_driver':counts.get('WAITING_DRIVER',0),'waiting_driver_confirm':counts.get('WAITING_DRIVER_CONFIRM',0)+counts.get('WAITING_DRIVER_RECONFIRM',0),'waiting_correction':counts.get('WAITING_BRANCH_CORRECTION',0),'routes':[dict(x) for x in routes]}
@app.get('/api/dashboard/deliveries')
def dashboard_deliveries(req:Request, status:str|None=None, route:str|None=None, search:str|None=None):
    require_user(req,['ADMIN','SECRETARY','SECRETARIAT']); c=db(); activate_today_prefills(c); q=f'''SELECT x.*,CASE WHEN {PENDING_DOCUMENT_SQL} THEN 1 ELSE 0 END document_corrections_pending,b.code branch_code,b.name branch_name,r.code route_code,d.name driver_name,sd.name support_driver FROM deliveries x JOIN branches b ON b.id=x.branch_id JOIN daily_routes dr ON dr.id=x.daily_route_id JOIN routes r ON r.id=dr.route_id LEFT JOIN drivers d ON d.id=dr.driver_id LEFT JOIN delivery_driver_assignments da ON da.delivery_id=x.id LEFT JOIN drivers sd ON sd.id=da.driver_id AND da.driver_id<>dr.driver_id WHERE x.service_date=? AND {OPERATING_DELIVERY_SQL}'''; args=[today()]
    if status:q+=' AND x.status=?';args.append(status)
    if route:q+=' AND r.code=?';args.append(route)
    if search:q+=' AND b.name LIKE ?';args.append('%'+search+'%')
    q+=f' ORDER BY {route_code_order()},b.stop_order'; rows=[dict(x) for x in c.execute(q,args).fetchall()];c.close();return rows

@app.get('/api/branches')
def branches(req:Request):
    require_user(req,['ADMIN','SECRETARY']); c=db(); rows=[dict(x) for x in c.execute("SELECT b.id,b.code,b.name,r.code route_code,b.route_id,b.stop_order,b.active,b.qr_created_at,b.address,b.phone,b.contact_name,b.contact_info,b.delivery_weekdays,b.delivery_frequency,CASE WHEN b.pin_hash IS NULL THEN '未設定' ELSE '已設定' END pin_status FROM branches b JOIN routes r ON r.id=b.route_id ORDER BY b.active DESC,r.code,b.stop_order").fetchall()];c.close();return rows

def raw_branch_token(c,bid):
    # Official branches use SEED_OFFICIAL_BRANCH_TOKEN; demo branches use
    # SEED_BRANCH_TOKEN. Always verify against the current stored hash so a
    # rotated or stale audit token can never be returned as a working QR.
    branch=c.execute('SELECT access_token_hash FROM branches WHERE id=?',(bid,)).fetchone()
    if not branch or not branch['access_token_hash']:
        return None
    rows=c.execute("""SELECT after_json FROM audit_logs
        WHERE entity_type='BRANCH' AND entity_id=?
          AND action IN ('SEED_BRANCH_TOKEN','SEED_OFFICIAL_BRANCH_TOKEN','ROTATE_BRANCH_QR')
        ORDER BY id DESC""",(str(bid),)).fetchall()
    for row in rows:
        try:
            token=json.loads(row['after_json'] or '{}').get('token')
        except (ValueError,TypeError):
            continue
        if isinstance(token,str) and token and hmac.compare_digest(thash(token),branch['access_token_hash']):
            return token
    return None
@app.get('/api/branches/qr-export')
def export_active_branch_qr(req:Request):
    # Only authenticated administrators/secretaries can retrieve live QR URLs.
    # Read-only: does not rotate tokens, modify PINs, or alter branch settings.
    require_user(req,['ADMIN','SECRETARY'])
    c=db()
    try:
        rows=c.execute("""SELECT b.id,b.code,b.name,r.code AS route_code
            FROM branches b JOIN routes r ON r.id=b.route_id
            WHERE b.active=1
            ORDER BY r.code,b.stop_order,b.code""").fetchall()
        base=public_base_url(req)
        result=[]
        for b in rows:
            token=raw_branch_token(c,b['id'])
            result.append({'code':b['code'],'name':b['name'],
                'route':b['route_code'],
                'status':'有效' if token else '無法驗證',
                'url':base+'/branch/'+token if token else ''})
        return {'count':len(result),'branches':result,
                'excluded_codes':[]}
    finally:
        c.close()

@app.get('/api/branches/{bid}/qr')
def branch_qr(req:Request,bid:int):
    require_user(req,['ADMIN','SECRETARY'])
    c=db()
    b=c.execute('SELECT * FROM branches WHERE id=?',(bid,)).fetchone()
    raw=raw_branch_token(c,bid)
    c.close()
    if not b or not raw:
        raise HTTPException(404,'找不到分館固定 QR')
    url=public_base_url(req)+'/branch/'+raw
    im=qrcode.make(url)
    bio=io.BytesIO()
    im.save(bio,'PNG')
    png_data_url='data:image/png;base64,'+base64.b64encode(bio.getvalue()).decode('ascii')
    return {'branch':b['name'],'url':url,'png_data_url':png_data_url}
@app.get('/api/branches/{bid}/qr.png')
def branch_qr_png(req:Request,bid:int):
    require_user(req,['ADMIN','SECRETARY']); c=db(); raw=raw_branch_token(c,bid); c.close();
    if not raw: raise HTTPException(404)
    im=qrcode.make(public_base_url(req)+'/branch/'+raw); bio=io.BytesIO(); im.save(bio,'PNG'); return Response(bio.getvalue(),media_type='image/png')
@app.post('/api/branches/{bid}/qr/rotate')
async def rotate_qr(req:Request,bid:int):
    u=require_user(req,['ADMIN','SECRETARY']); c=db(); raw=secrets.token_urlsafe(24); c.execute('UPDATE branches SET access_token_hash=?,qr_created_at=? WHERE id=?',(thash(raw),now(),bid)); audit(c,'USER',u['id'],u['role'],'ROTATE_BRANCH_QR','BRANCH',bid,after={'token':raw});c.commit();c.close(); await publish({'type':'branch.qr_rotated','branch_id':bid});return {'ok':True}
@app.post('/api/branches/{bid}/pin')
async def set_branch_pin(req:Request,bid:int):
    u=require_user(req,['ADMIN','SECRETARY']); p=await req.json(); pin=p.get('pin','');
    if len(pin)!=4 or not pin.isdigit():raise HTTPException(400,'PIN需為4位數字')
    c=db();c.execute('UPDATE branches SET pin_hash=? WHERE id=?',(hash_secret(pin),bid));audit(c,'USER',u['id'],u['role'],'RESET_BRANCH_PIN','BRANCH',bid);c.commit();c.close();return {'ok':True}


@app.get('/api/qr.png')
def generic_qr(req:Request, data:str):
    require_user(req,['ADMIN','SECRETARY']); im=qrcode.make(data); bio=io.BytesIO(); im.save(bio,'PNG'); return Response(bio.getvalue(),media_type='image/png')

@app.get('/api/drivers')
def drivers(req:Request):
    require_user(req,['ADMIN','SECRETARY']);c=db();rows=[dict(x) for x in c.execute("SELECT id,name,active,CASE WHEN pin_hash IS NULL THEN 0 ELSE 1 END pin_set FROM drivers ORDER BY active DESC,id").fetchall()];c.close();return rows
@app.get('/api/drivers/{did}/login-link')
@app.post('/api/drivers/{did}/activation')
def driver_login_link(req:Request,did:int):
    require_user(req,['ADMIN'])
    c=db()
    try:
        if not c.execute('SELECT id FROM drivers WHERE id=?',(did,)).fetchone():
            raise HTTPException(404,'找不到司機')
        public_id=driver_public_id(c,did)
        c.commit()
    finally:
        c.close()
    url=public_base_url(req)+'/driver/'+public_id
    im=qrcode.make(url)
    bio=io.BytesIO()
    im.save(bio,'PNG')
    return JSONResponse({'url':url,'png_data_url':'data:image/png;base64,'+
        base64.b64encode(bio.getvalue()).decode('ascii'),'reusable':True},headers=DRIVER_PAGE_HEADERS)


@app.get('/api/driver-activation/{token}')
def activation_info(token:str):
    c=db()
    try:
        driver=legacy_driver_link(c,token)
        if not driver:
            raise HTTPException(410,'請向管理員確認司機登入網址')
        return JSONResponse({'driver':driver['name'],'reusable':True,'pin_required':True},headers=DRIVER_PAGE_HEADERS)
    finally:
        c.close()


DRIVER_COOKIE='driver_session'
DRIVER_SESSION_HOURS=12
DRIVER_LOGIN_WINDOW=900
DRIVER_LOGIN_ERROR='無法登入，請核對專屬網址與 PIN，或稍後再試。'
DRIVER_ACCOUNT_LIMIT=5
DRIVER_SOURCE_LIMIT=30
DRIVER_SHARED_SOURCE_LIMIT=120
COMMON_DRIVER_PINS={'0000','1111','1234','2345','4321','9876','1212','1230','2580','1122','1000','2000','2001','2020','2024','2025','2026'}
DUMMY_DRIVER_PIN_HASH=hash_secret('unconfigured')


def lock_driver_login(c, key):
    if USE_POSTGRES:
        c.execute('SELECT pg_advisory_xact_lock(63001,hashtext(?))',(key,))
    elif not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')


def driver_source_key(req):
    # Uvicorn's wildcard proxy setting can accept the caller's leftmost XFF.
    # Keep a shared bucket on Render until both public ingress paths are verified.
    if os.getenv('RENDER_SERVICE_ID') or os.getenv('RENDER','').strip().lower()=='true':
        if os.getenv('DRIVER_RENDER_TRUST_CF_IP')!='1':
            return 'source:shared-ingress'
        addresses=req.headers.getlist('cf-connecting-ip')
        host=addresses[0] if len(addresses)==1 else ''
    else:
        host=req.client.host if req.client else ''
    try:
        addr=ip_address(host)
        host=str(getattr(addr,'ipv4_mapped',None) or addr)
    except ValueError:
        return 'source:shared-ingress'
    return 'source:'+thash(host)


def login_limit(c, key, stamp):
    row=c.execute('SELECT attempts,expires_at FROM driver_login_limits WHERE scope_key=?',(key,)).fetchone()
    return (row['attempts'],row['expires_at']) if row and row['expires_at']>stamp else (0,stamp+DRIVER_LOGIN_WINDOW)


def save_login_limit(c, key, attempts, expiry):
    c.execute("""INSERT INTO driver_login_limits(scope_key,attempts,expires_at) VALUES(?,?,?)
        ON CONFLICT(scope_key) DO UPDATE SET attempts=excluded.attempts,expires_at=excluded.expires_at""",
        (key,attempts,expiry))


def verify_driver_pin(pin, stored):
    if stored and stored.startswith('pbkdf2-sha256-v2$'):
        try:
            _,salt,digest=stored.split('$')
            got=hashlib.pbkdf2_hmac('sha256',pin.encode(),base64.b64decode(salt),600000)
            return hmac.compare_digest(got,base64.b64decode(digest))
        except (TypeError,ValueError):
            return False
    return verify_secret(pin,stored or DUMMY_DRIVER_PIN_HASH) and bool(stored)


def hash_driver_pin(pin):
    salt=secrets.token_bytes(16)
    digest=hashlib.pbkdf2_hmac('sha256',pin.encode(),salt,600000)
    return 'pbkdf2-sha256-v2$'+base64.b64encode(salt).decode()+'$'+base64.b64encode(digest).decode()


def authenticate_driver_login(public_id,pin,source_key,legacy_token):
    c=db()
    try:
        stamp=int(datetime.now(timezone.utc).timestamp())
        expired='SELECT scope_key FROM driver_login_limits WHERE expires_at<=? LIMIT 50'
        if USE_POSTGRES:
            expired+=' FOR UPDATE SKIP LOCKED'
        c.execute('DELETE FROM driver_login_limits WHERE scope_key IN ('+expired+')',(stamp,))
        c.commit()
        lock_driver_login(c,source_key)
        stamp=int(datetime.now(timezone.utc).timestamp())
        source_attempts,source_expiry=login_limit(c,source_key,stamp)
        source_limit=DRIVER_SHARED_SOURCE_LIMIT if source_key=='source:shared-ingress' else DRIVER_SOURCE_LIMIT
        if source_attempts>=source_limit:
            raise HTTPException(429,DRIVER_LOGIN_ERROR)
        save_login_limit(c,source_key,source_attempts+1,source_expiry)
        driver_id=None
        if legacy_token is not None:
            row=legacy_driver_link(c,legacy_token)
            driver_id=row['id'] if row else None
        elif re.fullmatch(DRIVER_PUBLIC_ID_PATTERN,public_id):
            row=c.execute('SELECT driver_id FROM driver_login_links WHERE public_id=?',(public_id,)).fetchone()
            driver_id=row['driver_id'] if row else None
        key='driver:'+str(driver_id) if driver_id is not None else None
        if key:
            lock_driver_login(c,key)
        failures,expiry=login_limit(c,key,stamp) if key else (0,0)
        if failures>=DRIVER_ACCOUNT_LIMIT:
            c.commit()
            raise HTTPException(401,DRIVER_LOGIN_ERROR)
        driver=c.execute('SELECT active,pin_hash FROM drivers WHERE id=?',(driver_id,)).fetchone() if key else None
        valid_pin=bool(re.fullmatch(r'[0-9]{4,12}',pin))
        verified=verify_driver_pin(pin if valid_pin else '',driver['pin_hash'] if driver and driver['active'] else None)
        if not (valid_pin and verified):
            if key:
                next_expiry=stamp+DRIVER_LOGIN_WINDOW if failures+1==DRIVER_ACCOUNT_LIMIT else expiry
                save_login_limit(c,key,failures+1,next_expiry)
            audit(c,'DRIVER' if key else 'ANONYMOUS',driver_id,'DRIVER',
                  'DRIVER_LOGIN_COOLDOWN' if key and failures+1>=DRIVER_ACCOUNT_LIMIT else 'DRIVER_LOGIN_FAILED',
                  'DRIVER',driver_id if key else '',after={'source':source_key})
            c.commit()
            raise HTTPException(401,DRIVER_LOGIN_ERROR)
        raw=secrets.token_urlsafe(32)
        expiry_at=future_iso(hours=DRIVER_SESSION_HOURS)
        c.execute('INSERT INTO driver_sessions(token_hash,driver_id,expires_at) VALUES(?,?,?)',
                  (thash(raw),driver_id,expiry_at))
        c.execute('DELETE FROM driver_login_limits WHERE scope_key=?',(key,))
        audit(c,'DRIVER',driver_id,'DRIVER','DRIVER_LOGIN_SUCCEEDED','DRIVER',driver_id,after={'source':source_key})
        c.commit()
        return raw,expiry_at
    finally:
        c.close()


@app.post('/api/driver/unlock')
@app.post('/api/driver-activation/{legacy_token}')
async def driver_unlock(req:Request,legacy_token:str|None=None):
    if (_PRODUCTION_RUNTIME and req.url.scheme!='https') or req.headers.get('sec-fetch-site') in ('cross-site','same-site'):
        raise HTTPException(403,DRIVER_LOGIN_ERROR)
    if req.headers.get('content-type','').split(';',1)[0]!='application/json':
        raise HTTPException(400,DRIVER_LOGIN_ERROR)
    try:
        payload=await req.json()
    except ValueError:
        payload={}
    if not isinstance(payload,dict):
        payload={}
    pin=payload.get('pin')
    public_id=payload.get('login_id')
    raw,expiry_at=await run_in_threadpool(authenticate_driver_login,public_id if isinstance(public_id,str) else '',
        pin if isinstance(pin,str) else '',driver_source_key(req),legacy_token)
    response=JSONResponse({'ok':True,'expires_at':expiry_at},headers=DRIVER_PAGE_HEADERS)
    response.set_cookie(DRIVER_COOKIE,raw,max_age=DRIVER_SESSION_HOURS*3600,httponly=True,
        secure=_PRODUCTION_RUNTIME or req.url.scheme=='https',samesite='strict',path='/api/driver')
    return response


def driver_session_token(req):
    if req.cookies.get(DRIVER_COOKIE) and req.method not in ('GET','HEAD','OPTIONS'):
        origin=req.headers.get('origin')
        if req.headers.get('sec-fetch-site') in ('cross-site','same-site') or (
                origin and origin not in (str(req.base_url).rstrip('/'),APP_BASE_URL)):
            raise HTTPException(403,'無法驗證請求來源')
    auth=req.headers.get('Authorization','')
    return req.cookies.get(DRIVER_COOKIE) or (auth[7:] if auth.startswith('Bearer ') else '')


def driver_auth(req):
    raw=driver_session_token(req)
    c=db()
    try:
        r=c.execute("""SELECT s.*,l.public_id FROM driver_sessions s JOIN drivers d ON d.id=s.driver_id
            LEFT JOIN driver_login_links l ON l.driver_id=s.driver_id
            LEFT JOIN driver_devices old ON old.id=s.device_id
            WHERE s.token_hash=? AND s.expires_at>? AND d.active=1 AND old.revoked_at IS NULL""",
            (thash(raw),now())).fetchone() if raw else None
    finally:
        c.close()
    if not r:
        raise HTTPException(401,'DRIVER_UNAUTHENTICATED')
    return dict(r)


@app.get('/api/driver/session')
def driver_session(req:Request):
    session=driver_auth(req)
    return JSONResponse({'login_id':session['public_id'],'expires_at':session['expires_at']},headers=DRIVER_PAGE_HEADERS)


@app.post('/api/driver/logout')
def driver_logout(req:Request):
    raw=driver_session_token(req)
    if raw:
        c=db()
        try:
            c.execute('DELETE FROM driver_sessions WHERE token_hash=?',(thash(raw),))
            c.commit()
        finally:
            c.close()
    response=JSONResponse({'ok':True},headers=DRIVER_PAGE_HEADERS)
    response.delete_cookie(DRIVER_COOKIE,path='/api/driver',httponly=True,samesite='strict',
                           secure=_PRODUCTION_RUNTIME or req.url.scheme=='https')
    return response


DOCUMENT_CORRECTION_EVENT = """SELECT al.action FROM audit_logs al
    WHERE al.entity_type='DELIVERY' AND al.entity_id=CAST(x.id AS TEXT)
      AND al.action IN ('BRANCH_DOCUMENT_PROPOSED','DRIVER_DOCUMENT_CONFIRMED')
    ORDER BY al.id DESC LIMIT 1"""


PENDING_DOCUMENT_SQL = ("x.status IN ('WAITING_DRIVER_CONFIRM','WAITING_DRIVER_RECONFIRM') "
                        f"AND ({DOCUMENT_CORRECTION_EVENT})='BRANCH_DOCUMENT_PROPOSED'")
# Pending proposals live in the audit log. Reports read the last effective values.
REPORT_DOCUMENT_SQL = "x.document_final"
DELIVERY_QUANTITY_FIELDS = ('document', 'document_return', 'outbound', 'inbound')


OFFICE_DRIVER_INFO_SQL = """EXISTS(SELECT 1 FROM audit_logs ai WHERE ai.entity_type='DELIVERY'
    AND ai.entity_id=CAST(x.id AS TEXT) AND ai.action='OFFICE_DRIVER_INFO_SUBMITTED')"""
OFFICE_DRIVER_ROUTE_SQL = """EXISTS(SELECT 1 FROM audit_logs ai WHERE ai.entity_type='DAILY_ROUTE'
    AND ai.entity_id=CAST(dr.id AS TEXT) AND ai.action='OFFICE_DRIVER_INFO_BACKFILL')"""
BRANCH_RECEIPT_ROUTE_SQL = """EXISTS(SELECT 1 FROM audit_logs ai WHERE ai.entity_type='DAILY_ROUTE'
    AND ai.entity_id=CAST(dr.id AS TEXT) AND ai.action='BRANCH_RECEIPT_PENDING')"""
HISTORICAL_DRIVER_ROUTE_SQL = f"(({OFFICE_DRIVER_ROUTE_SQL}) OR ({BRANCH_RECEIPT_ROUTE_SQL}))"
BRANCH_RECEIPT_SQL = """EXISTS(SELECT 1 FROM audit_logs ar WHERE ar.entity_type='DELIVERY'
    AND ar.entity_id=CAST(x.id AS TEXT) AND ar.action IN ('BRANCH_SIGN','BRANCH_LATE_SIGN'))"""
DRIVER_DONE_SQL = f"""(x.status IN ('STOP_COMPLETED','ADMIN_CLOSED')
    OR (x.status='LATE_BRANCH_PENDING' AND NOT ({OFFICE_DRIVER_INFO_SQL})))"""


def office_driver_info_submitted(c, delivery_id):
    return c.execute("""SELECT 1 FROM audit_logs WHERE entity_type='DELIVERY'
        AND entity_id=? AND action='OFFICE_DRIVER_INFO_SUBMITTED' LIMIT 1""",(str(delivery_id),)).fetchone() is not None


def office_driver_info_rows(c, day):
    return c.execute(f"""SELECT x.*,r.code route_code,b.code branch_code,b.name branch_name,
        dr.driver_id original_driver_id,COALESCE(a.driver_id,dr.driver_id) owner_id,
        d.name owner_name,dr.status route_status,dr.driver_signed_at route_driver_signed_at,
        dr.driver_signature route_driver_signature,dr.secretary_signed_at,dr.secretary_signature
        FROM deliveries x JOIN branches b ON b.id=x.branch_id
        JOIN daily_routes dr ON dr.id=x.daily_route_id JOIN routes r ON r.id=dr.route_id
        LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id
        LEFT JOIN drivers d ON d.id=COALESCE(a.driver_id,dr.driver_id)
        WHERE x.service_date=? AND b.active=1 AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}
        ORDER BY {route_code_order()},b.stop_order,x.id""",(day,)).fetchall()


def office_driver_info_eligible(c, row, locked):
    if (locked or row['route_status']=='DRIVER_SIGNED' or row['route_driver_signed_at']
        or row['route_driver_signature'] or row['secretary_signed_at'] or row['secretary_signature']
        or row['branch_signed_at'] or row['branch_signature'] or row['correction_signature']
        or row['corrected_at'] or row['driver_confirmed_at'] or row['owner_id'] is None):
        return False
    return row['status'] in ('WAITING_SECRETARY','WAITING_DRIVER') or (
        row['status']=='WAITING_BRANCH' and row['service_date']<today() and office_driver_info_submitted(c,row['id']))


def office_driver_info_draft(c, row):
    event=c.execute("""SELECT action,after_json,reason FROM audit_logs WHERE entity_type='DELIVERY'
        AND entity_id=? AND action IN ('OFFICE_DRIVER_INFO_DRAFT','OFFICE_DRIVER_INFO_SUBMITTED')
        ORDER BY id DESC LIMIT 1""",(str(row['id']),)).fetchone()
    if event and event['action']=='OFFICE_DRIVER_INFO_DRAFT':
        draft=json.loads(event['after_json'])
        if draft['row_version']==row['row_version']:
            return draft | {'reason':event['reason']}
    return None


def office_driver_info_date(day):
    try:
        return date.fromisoformat(day).isoformat()==day and current_branch_history_date(day)
    except (TypeError,ValueError):
        return False


@app.get('/api/office-driver-info')
def get_office_driver_info(req:Request, service_date:str|None=None):
    require_user(req,['ADMIN','SECRETARY','SECRETARIAT'])
    day=service_date or today()
    if not office_driver_info_date(day):
        raise HTTPException(400,'請選擇今日或最近 12 個月內的配送日期')
    c=db()
    try:
        locked=is_report_locked(c,day)
        return {'service_date':day,'today':today(),'stops':[
            {key:row[key] for key in ('id','route_code','branch_code','branch_name','status','row_version','owner_name')}
            | {'quantities':delivery_quantities(row),'note':row['note_final'],
               'eligible':office_driver_info_eligible(c,row,locked),'draft':office_driver_info_draft(c,row),
               'quantity_sources':delivery_quantity_sources(c,row)}
            for row in office_driver_info_rows(c,day)]}
    finally:
        c.close()


@app.post('/api/office-driver-info/{did}')
async def save_office_driver_info(did:int, req:Request):
    user=require_user(req,['ADMIN','SECRETARY','SECRETARIAT'])
    payload=await req.json()
    if (not isinstance(payload,dict) or set(payload)-{'service_date','mode','row_version','reason','note',*DELIVERY_QUANTITY_FIELDS}
        or payload.get('mode') not in ('draft','submit') or type(payload.get('row_version')) is not int
        or not office_driver_info_date(payload.get('service_date'))):
        raise HTTPException(400,'代填資料格式錯誤')
    reason=payload.get('reason')
    if not isinstance(reason,str) or not reason.strip():
        raise HTTPException(400,'代填原因必填')
    reason=reason.strip()
    note=payload.get('note')
    if len(reason)>500 or (note is not None and (not isinstance(note,str) or len(note)>1000)):
        raise HTTPException(400,'請縮短代填原因或備註')
    supplied={key:branch_document_quantity(payload[key]) for key in DELIVERY_QUANTITY_FIELDS if payload.get(key) is not None}
    day=payload['service_date']
    submit=payload['mode']=='submit'
    c=db()
    try:
        lock_schedule_writes(c)
        row=next((stop for stop in office_driver_info_rows(c,day) if stop['id']==did),None)
        if not row:
            raise HTTPException(404,'找不到可代填的配送')
        if row['row_version']!=payload['row_version']:
            raise HTTPException(409,'配送版本已變更，請重新載入後再存檔')
        if not office_driver_info_eligible(c,row,is_report_locked(c,day)):
            raise HTTPException(409,'本站目前無法代填，已簽收請使用數量更正流程')
        before=delivery_quantities(row)
        quantities=before | supplied
        note=note if note is not None and note.strip() else row['note_final']
        historical=day<today()
        status=row['status']
        if submit:
            if any(quantities[key] is None for key in ('document','outbound')):
                raise HTTPException(400,'請核實公文－總館送出及圖書－倉庫送出數量，沒有請填 0')
            status='LATE_BRANCH_PENDING' if historical else 'WAITING_BRANCH'
            c.execute("""UPDATE deliveries SET document_original=COALESCE(document_original,?),
              outbound_original=COALESCE(outbound_original,?),document_final=?,document_return_final=?,
              outbound_final=?,inbound_final=?,note_final=?,status=?,row_version=row_version+1 WHERE id=?""",
              (quantities['document'],quantities['outbound'],*quantities.values(),note,status,did))
            if historical:
                audit(c,'USER',user['id'],user['role'],'OFFICE_DRIVER_INFO_BACKFILL','DAILY_ROUTE',
                    row['daily_route_id'],after={'delivery_id':did,'service_date':day})
        else:
            c.execute('UPDATE deliveries SET row_version=row_version+1 WHERE id=?',(did,))
        ownership={'original_driver_id':row['original_driver_id'],'responsible_driver_id':row['owner_id'],
                   'service_date':day,'route_id':row['daily_route_id']}
        audit(c,'USER',user['id'],user['role'],
              'OFFICE_DRIVER_INFO_SUBMITTED' if submit else 'OFFICE_DRIVER_INFO_DRAFT','DELIVERY',did,
              before=ownership | {'quantities':before,'note':row['note_final'],'status':row['status'],'row_version':row['row_version']},
              after=ownership | {'quantities':quantities,'note':note,'status':status,'row_version':row['row_version']+1},
              reason=reason)
        c.commit()
    finally:
        c.close()
    if submit:
        await publish({'type':'delivery.updated','id':did})
    return {'ok':True,'status':status,'row_version':row['row_version']+1}


def delivery_quantities(delivery):
    return {key: delivery[f'{key}_final'] for key in DELIVERY_QUANTITY_FIELDS}


def require_complete_branch_quantities(quantities):
    labels = {'document':'公文－總館送出', 'document_return':'公文－分館送出',
              'outbound':'圖書－倉庫送出', 'inbound':'圖書－分館送出'}
    missing = [labels[key] for key in DELIVERY_QUANTITY_FIELDS if quantities[key] is None]
    if missing:
        raise HTTPException(400, '請填寫' + '、'.join(missing) + '（沒有收送請填 0）')


def branch_quantity_history(c, delivery):
    fields = ','.join(f'{key}_final' for key in DELIVERY_QUANTITY_FIELDS)
    rows = c.execute(f"""SELECT {fields} FROM deliveries
        WHERE branch_id=? AND service_date<? AND status='STOP_COMPLETED'
          AND branch_signed_at IS NOT NULL AND driver_confirmed_at IS NOT NULL
        ORDER BY service_date DESC,id DESC LIMIT 30""",
        (delivery['branch_id'], delivery['service_date'])).fetchall()
    history = {}
    for key in DELIVERY_QUANTITY_FIELDS:
        samples = [row[f'{key}_final'] for row in rows
                   if row[f'{key}_final'] is not None and row[f'{key}_final'] >= 0]
        if len(samples) >= 5:
            history[key] = {'min': min(samples), 'max': max(samples)}
    return history


def delivery_quantity_sources(c, delivery):
    event_fields = {
        'PREFILL_DOCUMENT': ('document', '總館預填'),
        'SET_DOCUMENT': ('document', '總館填寫'),
        'BATCH_SET_DOCUMENT': ('document', '總館批次填寫'),
        'PREFILL_TOMORROW_OUTBOUND': ('outbound', '司機預填'),
        'SET_OR_EDIT_OUTBOUND': ('outbound', '司機填寫'),
        'DRIVER_SET_LATE_INBOUND': ('inbound', '司機先行記錄'),
    }
    current = delivery_quantities(delivery)
    sources = {}
    rows = c.execute("""SELECT action,after_json FROM audit_logs
        WHERE (entity_type='DELIVERY' AND entity_id=?)
           OR (entity_type='DAY' AND entity_id=? AND action='ZERO_ALL_DOCUMENTS')
        ORDER BY id DESC""", (str(delivery['id']), delivery['service_date'])).fetchall()
    for row in rows:
        action = row['action']
        if action == 'ZERO_ALL_DOCUMENTS' and not delivery['branch_signed_at']:
            values, label = {'document': 0}, '總館批次填 0'
        elif action in event_fields:
            key, label = event_fields[action]
            saved = json.loads(row['after_json'])
            values = {key: saved.get('inbound' if key == 'inbound' else 'qty')}
        elif action in ('OFFICE_DRIVER_INFO_SUBMITTED', 'BRANCH_SIGN', 'BRANCH_LATE_SIGN',
                        'DRIVER_DOCUMENT_CONFIRMED'):
            saved = json.loads(row['after_json'])
            if action == 'OFFICE_DRIVER_INFO_SUBMITTED':
                values, label = saved['quantities'], '管理者代填'
            else:
                values, label = saved, '分館簽收紀錄'
        else:
            continue
        for key, value in current.items():
            if value is not None and key not in sources and values.get(key) == value:
                sources[key] = label
    return {key: sources.get(key, '既有配送紀錄') for key, value in current.items()
            if value is not None}


def verify_branch_quantity_review(payload, quantities):
    # Older clients do not send a review snapshot. Current clients send the four
    # effective quantities, including explicit nulls, with their row version.
    if 'quantity_review' in payload:
        review = payload['quantity_review']
        if (type(payload.get('row_version')) is not int or not isinstance(review, dict)
                or any(value is not None and type(value) is not int for value in review.values())
                or review != quantities):
            raise HTTPException(409, '核對數量已變更，請重新核對後簽名')


BRANCH_DOCUMENT_EVENTS = """SELECT 1 FROM audit_logs al
    WHERE al.entity_type='DELIVERY' AND al.entity_id=CAST(x.id AS TEXT)
      AND al.action='BRANCH_DOCUMENT_PROPOSED'"""


def has_branch_document_signature(c, delivery_id):
    return c.execute("SELECT 1 FROM deliveries WHERE id=? AND (branch_signed_at IS NOT NULL OR branch_signature IS NOT NULL)",
                     (delivery_id,)).fetchone() is not None


def pending_document_correction(c, delivery):
    if delivery['status'] not in ('WAITING_DRIVER_CONFIRM','WAITING_DRIVER_RECONFIRM'):
        return None
    event=c.execute("""SELECT id,action,after_json,reason,created_at FROM audit_logs
        WHERE entity_type='DELIVERY' AND entity_id=?
          AND action IN ('BRANCH_DOCUMENT_PROPOSED','DRIVER_DOCUMENT_CONFIRMED')
        ORDER BY id DESC LIMIT 1""",(str(delivery['id']),)).fetchone()
    if event and event['action']=='BRANCH_DOCUMENT_PROPOSED':
        return dict(event) | json.loads(event['after_json'])
    return None


def can_correct_branch_document(c, delivery):
    return (delivery['status'] in ('WAITING_DRIVER_CONFIRM','WAITING_DRIVER_RECONFIRM','STOP_COMPLETED','WAITING_BRANCH_CORRECTION')
            and bool(delivery['branch_signed_at'] or delivery['branch_signature'])
            and current_branch_history_date(delivery['service_date'])
            and not pending_document_correction(c,delivery))


def office_quantity_draft(c, delivery):
    row=c.execute("""SELECT after_json,reason FROM audit_logs
        WHERE entity_type='DELIVERY' AND entity_id=? AND action='OFFICE_QUANTITY_CORRECTION_DRAFT'
        ORDER BY id DESC LIMIT 1""",(str(delivery['id']),)).fetchone()
    if row:
        proposed=json.loads(row['after_json'])
        if proposed.get('row_version')==delivery['row_version']:
            return {'quantities':proposed['quantities'],'reason':row['reason']}
    return None


def can_propose_office_quantity_draft(c, delivery):
    return (can_correct_branch_document(c,delivery)
            and bool(c.execute('SELECT 1 FROM branches WHERE id=? AND active=1',
                               (delivery['branch_id'],)).fetchone()))


def office_pending_quantity_drafts(c, *, branch_id=None, service_date=None, route_id=None):
    # Only current-version, actionable drafts count. Old drafts remain in Audit Log.
    where=["x.service_date>=?", "x.service_date<=?",
           "EXISTS(SELECT 1 FROM audit_logs a WHERE a.entity_type='DELIVERY' "
           "AND a.entity_id=CAST(x.id AS TEXT) AND a.action='OFFICE_QUANTITY_CORRECTION_DRAFT')"]
    params=[branch_history_earliest(),today()]
    for column,value in (('branch_id',branch_id),('service_date',service_date),('daily_route_id',route_id)):
        if value is not None:
            where.append('x.'+column+'=?'); params.append(value)
    rows=c.execute("SELECT x.* FROM deliveries x WHERE "+' AND '.join(where)
                   +" ORDER BY x.service_date DESC,x.id DESC",tuple(params)).fetchall()
    return [x for x in rows if can_propose_office_quantity_draft(c,x) and office_quantity_draft(c,x)]


@app.post('/api/deliveries/{did}/office-quantity-draft')
async def save_office_quantity_draft(did:int, req:Request):
    u=require_user(req,['ADMIN','SECRETARY','SECRETARIAT'])
    p=await req.json()
    if (not isinstance(p,dict) or set(p)-{'row_version','quantities','reason','cancel'}
            or type(p.get('row_version')) is not int or type(p.get('cancel',False)) is not bool):
        raise HTTPException(400,'更正資料格式錯誤')
    reason=branch_document_reason(p)
    if len(reason)>1000:
        raise HTTPException(400,'更正原因不可超過 1000 字')
    cancel=p.get('cancel',False)
    submitted=p.get('quantities',{})
    if not isinstance(submitted,dict) or set(submitted)-set(DELIVERY_QUANTITY_FIELDS):
        raise HTTPException(400,'更正數量欄位錯誤')
    quantities={key:branch_document_quantity(value) for key,value in submitted.items()}
    if cancel and quantities:
        raise HTTPException(400,'撤回時不可提供更正數量')
    c=db()
    try:
        lock_schedule_writes(c)
        x=c.execute('SELECT * FROM deliveries WHERE id=?',(did,)).fetchone()
        if not x: raise HTTPException(404,'找不到配送資料')
        if not can_propose_office_quantity_draft(c,x):
            raise HTTPException(409,'此配送目前無法代提更正（須已簽收且未有待司機確認的更正）')
        if p['row_version']!=x['row_version']:
            raise HTTPException(409,'配送資料已更新，請重新整理')
        previous=office_quantity_draft(c,x)
        before=delivery_quantities(x)
        quantities={key:value for key,value in quantities.items() if value!=before[key]}
        if cancel and not previous:
            raise HTTPException(409,'目前沒有可撤回的建議更正')
        if not cancel and not quantities:
            raise HTTPException(400,'請至少更正一項數量')
        version=x['row_version']+1
        # The draft is an audit event, not a signed receipt. Only the optimistic
        # concurrency version changes; signed quantities/status/signatures stay intact.
        c.execute('UPDATE deliveries SET row_version=? WHERE id=?',(version,did))
        audit(c,'USER',u['id'],u['role'],
              'OFFICE_QUANTITY_CORRECTION_CANCELLED' if cancel else 'OFFICE_QUANTITY_CORRECTION_DRAFT',
              'DELIVERY',did,before={'quantities':before,'previous_draft':previous,'row_version':x['row_version']},
              after={'quantities':quantities,'office_draft':not cancel,'row_version':version},reason=reason)
        c.commit()
    except Exception:
        c.rollback(); raise
    finally:
        c.close()
    await publish({'type':'delivery.updated','id':did})
    return {'ok':True,'row_version':version,'office_quantity_draft':None if cancel else {'quantities':quantities,'reason':reason}}


def branch_document_quantity(value):
    if type(value) is not int or not 0 <= value <= 2147483647:
        raise HTTPException(400,'數量必須是非負整數')
    return value


def branch_document_reason(payload):
    reason=payload.get('reason')
    if not isinstance(reason,str) or not reason.strip():
        raise HTTPException(400,'數量更正原因必填')
    return reason.strip()


def office_document_revisions(c, entity_type, entity_id):
    return c.execute("""SELECT id,before_json FROM audit_logs WHERE entity_type=? AND entity_id=?
        AND action='OFFICE_DOCUMENT_REVIEW_INVALIDATED' ORDER BY id DESC""",
        (entity_type,str(entity_id))).fetchall()


def reopen_document_office_review(c, session, delivery):
    route_id=delivery['daily_route_id']
    route=c.execute("""SELECT secretary_signature,secretary_signed_at FROM daily_routes WHERE id=?""",
                    (route_id,)).fetchone()
    service_date=delivery['service_date']
    report=c.execute("""SELECT secretary_signature,secretary_signed_at,status,locked_at
                        FROM daily_reports WHERE service_date=?""",(service_date,)).fetchone()
    after={'delivery_id':delivery['id'],'service_date':service_date}
    audit(c,'BRANCH',session['branch_id'],'BRANCH','OFFICE_DOCUMENT_REVIEW_INVALIDATED','DAILY_ROUTE',
          route_id,before=dict(route),after=after)
    if route['secretary_signature'] or route['secretary_signed_at']:
        c.execute("UPDATE daily_routes SET secretary_signature=NULL,secretary_signed_at=NULL WHERE id=?",(route_id,))
    audit(c,'BRANCH',session['branch_id'],'BRANCH','OFFICE_DOCUMENT_REVIEW_INVALIDATED','DAY',
          service_date,before=dict(report) if report else {},after=after)
    if report and report['status'] in ('LOCKED','AMENDING'):
        c.execute("""UPDATE daily_reports SET status='AMENDING',secretary_signature=NULL,
                     secretary_signed_at=NULL,locked_at=NULL WHERE service_date=?""",(service_date,))


def validate_office_document_review(c, entity_type, entity_id, payload):
    revisions=office_document_revisions(c,entity_type,entity_id)
    if not revisions:
        return
    if payload.get('review_revision')!=revisions[0]['id']:
        raise HTTPException(409,'數量更正版本已變更，請重新載入並複核')
    if any(json.loads(r['before_json']).get('secretary_signature')==payload['signature'] for r in revisions):
        raise HTTPException(400,'請為本次複核重新手寫簽名')
    validate_branch_signature(payload['signature'])


@app.get('/api/driver/today')
def driver_today(req:Request):
    s=driver_auth(req); c=db(); activate_today_prefills(c); rows=[dict(x) for x in c.execute(f'''SELECT x.*,b.name branch_name,b.code branch_code,r.code route_code, CASE WHEN dda.driver_id<>dr.driver_id THEN 1 ELSE 0 END is_support FROM deliveries x JOIN branches b ON b.id=x.branch_id JOIN daily_routes dr ON dr.id=x.daily_route_id JOIN routes r ON r.id=dr.route_id LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id WHERE ((x.service_date=? AND {OPERATING_DELIVERY_SQL}) OR ({PENDING_DOCUMENT_SQL}) OR (x.status='STOP_COMPLETED' AND x.service_date>=? AND x.service_date<=? AND (x.corrected_at IS NOT NULL OR EXISTS(SELECT 1 FROM audit_logs al WHERE al.entity_type='DELIVERY' AND al.entity_id=CAST(x.id AS TEXT) AND al.action='DRIVER_DOCUMENT_CONFIRMED'))) OR (x.status='WAITING_DRIVER_CONFIRM' AND ({OFFICE_DRIVER_INFO_SQL} OR ({BRANCH_RECEIPT_SQL} AND x.service_date>=? AND x.service_date<=?)))) AND COALESCE(dda.driver_id,dr.driver_id)=? AND x.status<>'VOID' ORDER BY r.code,b.stop_order''',(today(),branch_history_earliest(),today(),branch_history_earliest(),today(),s['driver_id'])).fetchall()]
    rows=[row for row in rows if not (row['service_date']<today() and row['status']=='STOP_COMPLETED' and c.execute('SELECT 1 FROM driver_history_archives WHERE daily_route_id=? AND driver_id=? AND active=1',(row['daily_route_id'],s['driver_id'])).fetchone())]
    for row in rows:
        row['historical']=row['service_date']<today()
        proposal=pending_document_correction(c,row)
        if proposal:
            row['document_correction']={
                key:proposal[key] for key in ('id','reason','signer')
            } | {key:proposal[key] for key in DELIVERY_QUANTITY_FIELDS if key in proposal}
    c.close();return rows
@app.get('/api/driver/history')
def driver_history(req:Request, month:str|None=None):
    session=driver_auth(req)
    day=today()
    year,mon=map(int,day[:7].split('-'))
    serial=year*12+mon-1
    months=[date((serial-i)//12,(serial-i)%12+1,1).strftime('%Y-%m') for i in range(12)]
    selected=month if month is not None else months[0]
    if selected not in months:
        raise HTTPException(400,'僅支援最近 12 個月')
    start=selected+'-01'
    selected_serial=int(selected[:4])*12+int(selected[5:])-1
    end=date((selected_serial+1)//12,(selected_serial+1)%12+1,1).isoformat()
    c=db()
    try:
        rows=c.execute(f'''SELECT x.id,x.service_date,x.status,x.document_final,x.document_return_final,
            x.outbound_final,x.inbound_final,x.signer_name,x.correction_signer_name,
            x.branch_signed_at,x.driver_confirmed_at,x.corrected_at,x.note_final,
            b.name branch_name,r.code route_code,
            CASE WHEN dda.driver_id<>dr.driver_id THEN 1 ELSE 0 END is_support
            FROM deliveries x JOIN branches b ON b.id=x.branch_id
            JOIN daily_routes dr ON dr.id=x.daily_route_id JOIN routes r ON r.id=dr.route_id
            LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id
            WHERE x.service_date>=? AND x.service_date<? AND x.service_date<=?
              AND COALESCE(dda.driver_id,dr.driver_id)=? AND x.status<>'VOID'
              AND (x.service_date<? OR {OPERATING_DELIVERY_SQL})
            ORDER BY x.service_date DESC,r.code,b.stop_order,x.id''',
            (start,end,day,session['driver_id'],day)).fetchall()
        records=[]
        for row in rows:
            item=dict(row)
            proposal=pending_document_correction(c,row)
            if proposal:
                item['document_correction']={key:proposal[key] for key in ('reason','signer',*DELIVERY_QUANTITY_FIELDS) if key in proposal}
            records.append(item)
        return JSONResponse({'month':selected,'months':months,'total':len(records),'records':records},
                            headers=DRIVER_PAGE_HEADERS)
    finally:
        c.close()


@app.get('/api/driver/tomorrow-prefill')
def driver_tomorrow_prefill(req:Request):
    session=driver_auth(req)
    day=next_service_date()
    c=db()
    try:
        rebuild_service_date(c,day)
        rows=[dict(x) for x in c.execute("""SELECT x.id,x.service_date,x.status,x.outbound_final,
                 b.name branch_name,b.code branch_code,r.code route_code
                 FROM deliveries x JOIN branches b ON b.id=x.branch_id
                 JOIN daily_routes dr ON dr.id=x.daily_route_id JOIN routes r ON r.id=dr.route_id
                 LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id
                 WHERE x.service_date=? AND COALESCE(dda.driver_id,dr.driver_id)=?
                 AND b.active=1 AND x.status<>'VOID'
                 ORDER BY r.code,b.stop_order""",(day,session['driver_id'])).fetchall()]
        return {'service_date':day,'rows':rows}
    finally:
        c.close()

@app.patch('/api/driver/deliveries/{did}/tomorrow-prefill')
async def driver_save_tomorrow_prefill(did:int,req:Request):
    session=driver_auth(req)
    payload=await req.json()
    raw=payload.get('qty')
    if isinstance(raw,bool) or raw is None or not str(raw).isdigit():
        raise HTTPException(400,'請輸入非負整數箱數')
    qty=int(raw)
    if qty>1000000: raise HTTPException(400,'箱數超出合理範圍')
    day=next_service_date()
    c=db()
    try:
        lock_schedule_writes(c)
        x=c.execute("""SELECT x.*,COALESCE(dda.driver_id,dr.driver_id) driver_id
            FROM deliveries x JOIN daily_routes dr ON dr.id=x.daily_route_id
            LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id
            WHERE x.id=?""",(did,)).fetchone()
        if not x or x['driver_id']!=session['driver_id']:
            raise HTTPException(403,'沒有此站操作權限')
        if x['service_date']!=day:
            raise HTTPException(409,'僅可預填明日配送數量')
        if x['status'] not in ('WAITING_SECRETARY','WAITING_DRIVER','WAITING_BRANCH') or x['branch_signed_at'] or x['driver_confirmed_at']:
            raise HTTPException(409,'此配送已開始簽收或取消，不可預填')
        if is_report_locked(c,day):
            raise HTTPException(409,'明日日報已鎖定')
        c.execute("""UPDATE deliveries SET outbound_original=COALESCE(outbound_original,?),
            outbound_final=?,row_version=row_version+1 WHERE id=?""",(qty,qty,did))
        audit(c,'DRIVER',session['driver_id'],'DRIVER','PREFILL_TOMORROW_OUTBOUND','DELIVERY',did,
              before={'qty':x['outbound_final']},after={'qty':qty,'service_date':day})
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()
    await publish({'type':'delivery.updated','id':did})
    return {'ok':True,'qty':qty,'service_date':day}

@app.patch('/api/driver/deliveries/{did}/outbound')
async def outbound(did:int,req:Request):
    s=driver_auth(req);p=await req.json();qty=branch_document_quantity(p.get('qty'));c=db(); lock_schedule_writes(c);
    if is_report_locked(c): c.close(); raise HTTPException(409,'今日日報已鎖定')
    x=c.execute(f'''SELECT x.*,COALESCE(dda.driver_id,dr.driver_id) driver_id FROM deliveries x JOIN daily_routes dr ON dr.id=x.daily_route_id LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id WHERE x.id=? AND {OPERATING_DELIVERY_SQL}''',(did,)).fetchone()
    if not x or x['driver_id']!=s['driver_id']:c.close();raise HTTPException(403)
    if x['service_date']!=today():c.close();raise HTTPException(409,'僅可修改今日配送站點')
    if x['status'] not in ('WAITING_DRIVER','WAITING_SECRETARY','WAITING_BRANCH') or x['branch_signed_at'] or x['branch_signature']:c.close();raise HTTPException(409,'分館簽收後不可再修改送出數量')
    if 'row_version' in p and p['row_version']!=x['row_version']:c.close();raise HTTPException(409,'配送資料已更新，請重新整理並核對箱數')
    status='WAITING_BRANCH'; c.execute('UPDATE deliveries SET outbound_original=?,outbound_final=?,status=?,row_version=row_version+1 WHERE id=?',(qty,qty,status,did));audit(c,'DRIVER',s['driver_id'],'DRIVER','SET_OR_EDIT_OUTBOUND','DELIVERY',did,before={'qty':x['outbound_final']},after={'qty':qty});c.commit();c.close();await publish({'type':'delivery.updated','id':did});return {'ok':True}
@app.patch('/api/driver/deliveries/{did}/inbound')
async def driver_save_inbound(did:int,req:Request):
    s=driver_auth(req)
    p=await req.json()
    raw=p.get('qty')
    if isinstance(raw,bool) or raw is None or not str(raw).isdigit():
        raise HTTPException(400,'請輸入非負整數箱數')
    qty=int(raw)
    if qty>1000000:
        raise HTTPException(400,'箱數超出合理範圍')
    c=db()
    lock_schedule_writes(c)
    x=c.execute('''SELECT x.*,COALESCE(dda.driver_id,dr.driver_id) driver_id
                   FROM deliveries x JOIN daily_routes dr ON dr.id=x.daily_route_id
                   LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id
                   WHERE x.id=?''',(did,)).fetchone()
    if not x or x['driver_id']!=s['driver_id']:
        c.close();raise HTTPException(403,'沒有此站操作權限')
    if x['service_date']!=today():
        c.close();raise HTTPException(409,'僅可修改今日配送站點')
    if x['status']!='LATE_BRANCH_PENDING' or x['branch_signed_at'] or x['branch_signature']:
        c.close();raise HTTPException(409,'僅可在分館尚未補簽時儲存圖書－分館送出數量')
    if is_report_locked(c,x['service_date']):
        c.close();raise HTTPException(409,'該日日報已鎖定')
    cur=c.execute('UPDATE deliveries SET inbound_final=?,row_version=row_version+1 WHERE id=? AND status=? AND branch_signed_at IS NULL AND branch_signature IS NULL',
              (qty,did,'LATE_BRANCH_PENDING'))
    if cur.rowcount==0:
        c.close();raise HTTPException(409,'此站已完成簽收，請重新整理')
    audit(c,'DRIVER',s['driver_id'],'DRIVER','DRIVER_SET_LATE_INBOUND','DELIVERY',did,
          before={'inbound':x['inbound_final']},after={'inbound':qty,'service_date':x['service_date']})
    c.commit();c.close()
    await publish({'type':'delivery.updated','id':did})
    return {'ok':True,'qty':qty,'status':'LATE_BRANCH_PENDING'}

@app.post('/api/driver/deliveries/{did}/confirm')
async def confirm(did:int,req:Request):
    s=driver_auth(req)
    body=await req.body()
    try:
        p=await req.json() if body else {}
    except ValueError:
        raise HTTPException(400,'確認資料格式錯誤')
    if not isinstance(p,dict):
        raise HTTPException(400,'確認資料格式錯誤')
    c=db()
    try:
        lock_schedule_writes(c)
        x=c.execute('''SELECT x.*,COALESCE(dda.driver_id,dr.driver_id) driver_id FROM deliveries x JOIN daily_routes dr ON dr.id=x.daily_route_id LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id WHERE x.id=?''',(did,)).fetchone()
        if not x or x['driver_id']!=s['driver_id']:
            raise HTTPException(403)
        proposal=pending_document_correction(c,x)
        if not proposal and can_propose_office_quantity_draft(c,x) and office_quantity_draft(c,x):
            raise HTTPException(409,'總館已代提更正，請等分館重新簽名後再確認')
        if not proposal and is_report_locked(c,x['service_date']):
            raise HTTPException(409,'該日日報已鎖定')
        if not proposal and p.get('document_correction_id') is not None:
            raise HTTPException(409,'此數量更正已處理，請重新整理')
        if (not proposal and x['service_date']!=today() and not office_driver_info_submitted(c,did)
                and not (current_branch_history_date(x['service_date']) and x['branch_signed_at']
                         and c.execute(f'SELECT 1 FROM deliveries x WHERE x.id=? AND {BRANCH_RECEIPT_SQL}',(did,)).fetchone())):
            raise HTTPException(409,'僅可完成今日配送簽收或待確認的數量更正')
        if x['status'] not in ('WAITING_DRIVER_CONFIRM','WAITING_DRIVER_RECONFIRM'):
            raise HTTPException(409,'目前狀態不可完成本站')
        if 'row_version' in p and p['row_version']!=x['row_version']:
            raise HTTPException(409,'配送資料已更新，請重新載入並核對四項數量')
        reviewed=delivery_quantities(x)
        if proposal:
            reviewed.update({key:proposal[key] for key in DELIVERY_QUANTITY_FIELDS if key in proposal})
        verify_branch_quantity_review(p,reviewed)
        if proposal:
            if p.get('document_correction_id')!=proposal['id']:
                raise HTTPException(409,'數量更正待確認，請重新整理並核對更正數量')
            before=delivery_quantities(x)
            quantities=before | {key:proposal[key] for key in DELIVERY_QUANTITY_FIELDS if key in proposal}
            values=tuple(quantities.values())
            c.execute("""UPDATE deliveries SET document_final=?,document_return_final=?,
                         outbound_final=?,inbound_final=? WHERE id=?""",(*values,did))
            if not proposal.get('first_signature'):
                c.execute("""UPDATE deliveries SET correction_reason=?,correction_signer_name=?,
                    correction_signature=?,corrected_at=? WHERE id=?""",
                    (proposal['reason'],proposal['signer'],proposal['signature'],proposal['created_at'],did))
            if proposal.get('request_id'):
                c.execute("UPDATE corrections SET status='RESOLVED',resolved_at=? WHERE id=? AND status='PENDING'",
                          (now(),proposal['request_id']))
            audit(c,'DRIVER',s['driver_id'],'DRIVER','DRIVER_DOCUMENT_CONFIRMED','DELIVERY',did,
                  before=before,after=quantities | {'proposal_id':proposal['id']})
        stamp=now()
        c.execute("UPDATE deliveries SET status='STOP_COMPLETED',driver_confirmed_at=?,row_version=row_version+1 WHERE id=?",(stamp,did))
        if proposal:
            # A different driver's segment may have been signed while this stop was pending.
            signed=route_driver_signatures(c,x['daily_route_id'])
            if signed['all_signed']:
                c.execute(f"""UPDATE daily_routes SET status='DRIVER_SIGNED',driver_signed_at=COALESCE(driver_signed_at,?)
                    WHERE id=? AND NOT EXISTS(SELECT 1 FROM deliveries x WHERE daily_route_id=? AND {OPERATING_DELIVERY_SQL}
                    AND x.status<>'VOID' AND NOT {DRIVER_DONE_SQL})""",
                    (stamp,x['daily_route_id'],x['daily_route_id']))
        audit(c,'DRIVER',s['driver_id'],'DRIVER','CONFIRM_STOP','DELIVERY',did)
        c.commit()
    finally:
        c.close()
    await publish({'type':'delivery.updated','id':did})
    return {'ok':True}
@app.post('/api/driver/deliveries/{did}/defer-branch-sign')
async def defer_branch_sign(did:int,req:Request):
    s=driver_auth(req); c=db(); lock_schedule_writes(c)
    if is_report_locked(c): c.close(); raise HTTPException(409,'今日日報已鎖定')
    x=c.execute(f'''SELECT x.*,COALESCE(dda.driver_id,dr.driver_id) driver_id FROM deliveries x JOIN daily_routes dr ON dr.id=x.daily_route_id LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id WHERE x.id=? AND {OPERATING_DELIVERY_SQL}''',(did,)).fetchone()
    if not x or x['driver_id']!=s['driver_id']: c.close(); raise HTTPException(403)
    if x['service_date']!=today(): c.close(); raise HTTPException(409,'僅可完成今日配送簽收')
    if x['status']!='WAITING_BRANCH': c.close(); raise HTTPException(409,'只有尚未分館簽收的站點可改為隔日補簽')
    if x['branch_signed_at'] or x['branch_signature']: c.close(); raise HTTPException(409,'此站已有分館簽名，不能改為隔日補簽')
    c.execute("UPDATE deliveries SET status='LATE_BRANCH_PENDING',driver_confirmed_at=COALESCE(driver_confirmed_at,?),row_version=row_version+1 WHERE id=?",(now(),did))
    audit(c,'DRIVER',s['driver_id'],'DRIVER','DEFER_BRANCH_SIGN','DELIVERY',did,after={'status':'LATE_BRANCH_PENDING'})
    c.commit(); c.close(); await publish({'type':'delivery.updated','id':did}); return {'ok':True}

@app.post('/api/driver/deliveries/{did}/request-correction')
async def request_correction(did:int,req:Request):
    s=driver_auth(req); p=await req.json(); c=db(); lock_schedule_writes(c)
    if is_report_locked(c): c.close(); raise HTTPException(409,'今日日報已鎖定')
    x=c.execute('''SELECT x.*,COALESCE(dda.driver_id,dr.driver_id) driver_id FROM deliveries x JOIN daily_routes dr ON dr.id=x.daily_route_id LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id WHERE x.id=?''',(did,)).fetchone()
    if not x or x['driver_id']!=s['driver_id']:c.close();raise HTTPException(403)
    if x['status'] not in ('WAITING_DRIVER_CONFIRM','WAITING_DRIVER_RECONFIRM'):c.close();raise HTTPException(409,'目前狀態不可要求分館更正')
    if c.execute("SELECT 1 FROM corrections WHERE delivery_id=? AND status='PENDING'",(did,)).fetchone():c.close();raise HTTPException(409,'此筆已有待分館處理的更正要求')
    if pending_document_correction(c,x):c.close();raise HTTPException(409,'請先確認分館提出的數量更正')
    if can_propose_office_quantity_draft(c,x) and office_quantity_draft(c,x):c.close();raise HTTPException(409,'總館已代提更正，請等分館重新簽名')
    fields=['document_return','inbound']
    c.execute('INSERT INTO corrections(delivery_id,requested_by_driver_id,requested_at,fields_json,driver_note,status) VALUES(?,?,?,?,?,?)',(did,s['driver_id'],now(),json.dumps(fields),p.get('note',''),'PENDING'));audit(c,'DRIVER',s['driver_id'],'DRIVER','REQUEST_CORRECTION','DELIVERY',did,after={'fields':fields,'note':p.get('note','')});c.execute("UPDATE deliveries SET status='WAITING_BRANCH_CORRECTION',row_version=row_version+1 WHERE id=?",(did,));c.commit();c.close();await publish({'type':'delivery.updated','id':did});return {'ok':True}
@app.get('/api/driver/items/today')
def driver_items_today(req:Request):
    ss=driver_auth(req); c=db()
    rows=[dict(x) for x in c.execute("""SELECT di.delivery_id,di.item_type,di.item_name,di.quantity
        FROM delivery_items di JOIN deliveries x ON x.id=di.delivery_id
        JOIN daily_routes dr ON dr.id=x.daily_route_id
        LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id
        WHERE x.service_date=? AND x.status<>'VOID' AND COALESCE(dda.driver_id,dr.driver_id)=?
        ORDER BY di.delivery_id,di.id""",(today(),ss['driver_id'])).fetchall()]
    c.close(); return rows

def route_driver_signatures(c,rid):
    owners=c.execute(f"""SELECT DISTINCT COALESCE(a.driver_id,dr.driver_id) driver_id FROM deliveries x JOIN daily_routes dr ON dr.id=x.daily_route_id LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id WHERE dr.id=? AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}""",(rid,)).fetchall()
    signatures=[dict(x) for x in c.execute("""SELECT s.driver_id,d.name driver_name,s.signature,s.signed_at FROM route_segment_signatures s JOIN drivers d ON d.id=s.driver_id WHERE s.daily_route_id=? ORDER BY s.signed_at""",(rid,)).fetchall()]
    signed={x['driver_id'] for x in signatures}
    return {'signatures':signatures,'driver_count':len(owners),'signed_count':sum(x['driver_id'] in signed for x in owners),'all_signed':bool(owners) and all(x['driver_id'] in signed for x in owners)}

@app.get('/api/driver/routes/today')
def driver_routes_today(req:Request):
    s=driver_auth(req);c=db();activate_today_prefills(c)
    rows=[dict(x) for x in c.execute(f"""SELECT dr.id,dr.service_date,r.code,r.name,dr.driver_id,dr.status,dr.driver_signed_at,dr.driver_signature,dr.secretary_signature,dr.secretary_signed_at,
      (SELECT COUNT(*) FROM deliveries x LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL} AND COALESCE(a.driver_id,dr.driver_id)=?) total,
      (SELECT COUNT(*) FROM deliveries x LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id WHERE x.daily_route_id=dr.id AND {DRIVER_DONE_SQL} AND COALESCE(a.driver_id,dr.driver_id)=?) completed
      FROM daily_routes dr JOIN routes r ON r.id=dr.route_id WHERE (dr.service_date=? OR (dr.service_date<? AND dr.status<>'DRIVER_SIGNED' AND {HISTORICAL_DRIVER_ROUTE_SQL}))
      AND EXISTS(SELECT 1 FROM deliveries x LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL} AND COALESCE(a.driver_id,dr.driver_id)=?) ORDER BY r.code""",(s['driver_id'],s['driver_id'],today(),today(),s['driver_id'])).fetchall()]
    rows=[row for row in rows if not (row['service_date']<today() and c.execute('SELECT 1 FROM driver_history_archives WHERE daily_route_id=? AND driver_id=? AND active=1',(row['id'],s['driver_id'])).fetchone())]
    for row in rows:
        row['historical']=row['service_date']<today()
        row['is_support']=row['driver_id']!=s['driver_id']
        row['segment_signed_at']=next((v['signed_at'] for v in route_driver_signatures(c,row['id'])['signatures'] if v['driver_id']==s['driver_id']),None)
    c.close();return rows

# Historical signature archives are per actual driver segment, not per route owner.
# No delivery status, quantities, signature or report fields are changed.
def history_archive_rows(c, route=None):
    params=[branch_history_earliest(),today()]
    route_filter=''
    if route:
        route_filter=' AND r.code=?'
        params.append(route)
    return [dict(x) for x in c.execute(f"""SELECT dr.id daily_route_id,dr.service_date,r.code route_code,
        d.id driver_id,d.name driver_name,
        COUNT(*) total,SUM(CASE WHEN {DRIVER_DONE_SQL} THEN 1 ELSE 0 END) completed,
        COALESCE(h.active,0) archived,h.reason,h.archived_at,
        CASE WHEN dr.secretary_signed_at IS NOT NULL OR dr.secretary_signature IS NOT NULL
          OR EXISTS(SELECT 1 FROM daily_reports rp WHERE rp.service_date=dr.service_date AND rp.status IN ('LOCKED','AMENDING'))
          THEN 1 ELSE 0 END locked
        FROM daily_routes dr JOIN routes r ON r.id=dr.route_id
        JOIN deliveries x ON x.daily_route_id=dr.id LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id
        JOIN drivers d ON d.id=COALESCE(a.driver_id,dr.driver_id)
        LEFT JOIN driver_history_archives h ON h.daily_route_id=dr.id AND h.driver_id=d.id
        WHERE dr.service_date>=? AND dr.service_date<? {route_filter}
        AND dr.status<>'DRIVER_SIGNED' AND dr.driver_signature IS NULL AND dr.driver_signed_at IS NULL
        AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}
        AND NOT EXISTS(SELECT 1 FROM route_segment_signatures ss WHERE ss.daily_route_id=dr.id AND ss.driver_id=d.id)
        GROUP BY dr.id,dr.service_date,r.code,d.id,d.name,h.active,h.reason,h.archived_at,dr.secretary_signed_at,dr.secretary_signature
        ORDER BY dr.service_date DESC,r.code,d.name""",tuple(params)).fetchall()]


@app.get('/api/history/driver-archives')
def history_driver_archives(req:Request, route:str|None=None):
    require_user(req,['ADMIN'])
    c=db()
    try: return history_archive_rows(c,route)
    finally: c.close()


@app.post('/api/history/driver-archives')
async def change_history_driver_archives(req:Request):
    u=require_user(req,['ADMIN'])
    p=await req.json()
    if not isinstance(p,dict):
        raise HTTPException(400,'格式錯誤')
    action=p.get('action')
    reason=p.get('reason')
    selections=p.get('segments')
    if action not in ('archive','restore') or not isinstance(reason,str) or not reason.strip() or len(reason)>500:
        raise HTTPException(400,'請選擇封存或恢復並填寫原因（最多500字）')
    if not isinstance(selections,list) or not 1<=len(selections)<=200:
        raise HTTPException(400,'請選擇1至200筆歷史司機路線')
    keys=[]
    for item in selections:
        if not isinstance(item,dict) or any(type(item.get(k)) is not int or item[k]<=0 for k in ('daily_route_id','driver_id')):
            raise HTTPException(400,'路線或司機格式錯誤')
        keys.append((item['daily_route_id'],item['driver_id']))
    if len(set(keys))!=len(keys):
        raise HTTPException(400,'不可重複選取')
    c=db()
    try:
        lock_schedule_writes(c)
        rows={(row['daily_route_id'],row['driver_id']):row for row in history_archive_rows(c)}
        target=1 if action=='archive' else 0
        for key in keys:
            row=rows.get(key)
            if not row or row['archived']==target:
                raise HTTPException(409,'路線已簽名、超出歷史範圍或封存狀態已變動，請重新查詢')
        for rid,did in keys:
            before=rows[(rid,did)]
            if target:
                c.execute("""INSERT INTO driver_history_archives(daily_route_id,driver_id,active,reason,archived_at,archived_by)
                  VALUES(?,?,1,?,?,?) ON CONFLICT(daily_route_id,driver_id) DO UPDATE SET
                  active=1,reason=excluded.reason,archived_at=excluded.archived_at,archived_by=excluded.archived_by""",
                  (rid,did,reason.strip(),now(),u['id']))
            else:
                c.execute('UPDATE driver_history_archives SET active=0 WHERE daily_route_id=? AND driver_id=?',(rid,did))
            audit(c,'USER',u['id'],u['role'],'DRIVER_HISTORY_ARCHIVE' if target else 'DRIVER_HISTORY_RESTORE',
                  'DAILY_ROUTE',rid,before={'driver_id':did,'archived':before['archived']},
                  after={'driver_id':did,'archived':target,'service_date':before['service_date']},reason=reason.strip())
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally: c.close()
    await publish({'type':'route.updated'})
    return {'ok':True,'changed':len(keys)}


@app.get('/api/driver/routes/history-pending')
def driver_history_pending_routes(req:Request):
    session=driver_auth(req)
    c=db()
    try:
        rows=[dict(row) for row in c.execute(f"""SELECT dr.id,dr.service_date,r.code,
            COUNT(*) total,SUM(CASE WHEN {DRIVER_DONE_SQL} THEN 1 ELSE 0 END) completed,
            CASE WHEN dr.secretary_signed_at IS NOT NULL OR dr.secretary_signature IS NOT NULL
                 OR EXISTS(SELECT 1 FROM daily_reports rp WHERE rp.service_date=dr.service_date
                    AND rp.status IN ('LOCKED','AMENDING')) THEN 1 ELSE 0 END locked
            FROM daily_routes dr JOIN routes r ON r.id=dr.route_id
            JOIN deliveries x ON x.daily_route_id=dr.id
            LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id
            WHERE dr.service_date>=? AND dr.service_date<?
              AND dr.status<>'DRIVER_SIGNED' AND dr.driver_signature IS NULL
              AND dr.driver_signed_at IS NULL
              AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}
              AND COALESCE(a.driver_id,dr.driver_id)=?
              AND NOT EXISTS(SELECT 1 FROM driver_history_archives h WHERE h.daily_route_id=dr.id AND h.driver_id=COALESCE(a.driver_id,dr.driver_id) AND h.active=1)
              AND NOT EXISTS(SELECT 1 FROM route_segment_signatures ss
                     WHERE ss.daily_route_id=dr.id AND ss.driver_id=?)
            GROUP BY dr.id,dr.service_date,r.code,dr.secretary_signed_at,dr.secretary_signature
            ORDER BY dr.service_date DESC,r.code""",
            (branch_history_earliest(),today(),session['driver_id'],session['driver_id'])).fetchall()]
        for row in rows:
            row['historical']=True
            row['blocked_reason']=('路線已簽核或日報已鎖定' if row['locked'] else
                '您負責的站點尚未全部完成運送' if row['completed']!=row['total'] else '')
        return JSONResponse({'routes':rows},headers=DRIVER_PAGE_HEADERS)
    finally:
        c.close()


@app.get('/api/driver/routes/{rid}/summary')
def driver_route_summary(rid:int,req:Request):
    s=driver_auth(req);c=db()
    dr=c.execute("""SELECT dr.*,r.code,r.name,d.name driver_name FROM daily_routes dr JOIN routes r ON r.id=dr.route_id JOIN drivers d ON d.id=dr.driver_id WHERE dr.id=?""",(rid,)).fetchone()
    if not dr:c.close();raise HTTPException(404)
    rows=[dict(x) for x in c.execute(f"""SELECT x.id,b.code branch_code,b.name branch_name,x.document_final,x.document_return_final,x.outbound_final,x.inbound_final,x.note_final,x.signer_name,x.correction_signer_name,x.branch_signed_at,x.corrected_at,x.status FROM deliveries x JOIN branches b ON b.id=x.branch_id LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id WHERE x.daily_route_id=? AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL} AND COALESCE(a.driver_id,?)=? ORDER BY b.stop_order""",(rid,dr['driver_id'],s['driver_id'])).fetchall()]
    if not rows:c.close();raise HTTPException(403)
    totals={'document':sum((x['document_final'] or 0) for x in rows),'document_return':sum((x['document_return_final'] or 0) for x in rows),'outbound':sum((x['outbound_final'] or 0) for x in rows),'inbound':sum((x['inbound_final'] or 0) for x in rows)}
    signatures=route_driver_signatures(c,rid)
    c.close();return {'route':dict(dr),'stops':rows,'totals':totals,'driver_signatures':signatures}

@app.post('/api/driver/routes/{rid}/sign')
async def sign_route(rid:int,req:Request):
    return await segment_sign(rid,req)


@app.get('/api/pending-summary')
def pending_summary(req:Request, service_date:str|None=None, month:str|None=None):
    require_user(req,['ADMIN','SECRETARY'])
    c=db()
    where=[
        "x.status IN ('WAITING_BRANCH','LATE_BRANCH_PENDING')",
        "x.branch_signed_at IS NULL",
        "x.branch_signature IS NULL", OPERATING_DELIVERY_SQL
    ]
    params=[]
    if service_date:
        where.append("x.service_date=?")
        params.append(service_date)
    if month:
        where.append("x.service_date LIKE ?")
        params.append(month+'%')
    rows=[dict(r) for r in c.execute(
        f"""SELECT x.service_date,r.code route_code,COUNT(*) pending_count,
                   STRING_AGG(b.name, '、' ORDER BY b.stop_order) branch_names
            FROM deliveries x
            JOIN branches b ON b.id=x.branch_id
            JOIN daily_routes dr ON dr.id=x.daily_route_id
            JOIN routes r ON r.id=dr.route_id
            WHERE {' AND '.join(where)}
            GROUP BY x.service_date,r.code
            ORDER BY x.service_date,{route_code_order()}""",
        tuple(params)
    ).fetchall()]
    c.close()
    return rows

@app.get('/api/pending-branches')
def pending_branches(req:Request, service_date:str|None=None, route:str|None=None, month:str|None=None):
    require_user(req,['ADMIN','SECRETARY'])
    c=db()
    where=["x.status IN ('WAITING_BRANCH','LATE_BRANCH_PENDING')","x.branch_signed_at IS NULL","x.branch_signature IS NULL",OPERATING_DELIVERY_SQL]
    params=[]
    if service_date:
        where.append("x.service_date=?"); params.append(service_date)
    if month:
        where.append("x.service_date LIKE ?"); params.append(month+'%')
    if route:
        where.append("r.code=?"); params.append(route)
    sql=f"""
        SELECT x.id,x.service_date,x.status,x.document_final,x.document_return_final,
               x.outbound_final,x.inbound_final,x.note_final,x.receipt_at,x.row_version,
               b.code branch_code,b.name branch_name,r.code route_code,d.name driver_name
        FROM deliveries x
        JOIN branches b ON b.id=x.branch_id
        JOIN daily_routes dr ON dr.id=x.daily_route_id
        JOIN routes r ON r.id=dr.route_id
        LEFT JOIN drivers d ON d.id=dr.driver_id
        WHERE {' AND '.join(where)}
        ORDER BY x.service_date ASC, {route_code_order()}, b.stop_order, x.id
    """
    rows=[dict(r) for r in c.execute(sql,tuple(params)).fetchall()]
    c.close()
    return rows

@app.patch('/api/deliveries/{did}/assist-correct')
async def assist_correct_delivery(did:int, req:Request):
    u=require_user(req,['ADMIN','SECRETARY'])
    p=await req.json()
    c=db()
    lock_schedule_writes(c)
    x=c.execute(f'SELECT * FROM deliveries x WHERE id=? AND {OPERATING_DELIVERY_SQL}',(did,)).fetchone()
    if not x:
        c.close(); raise HTTPException(404,'找不到配送資料')
    if x['status'] not in ('WAITING_BRANCH','LATE_BRANCH_PENDING') or x['branch_signed_at'] or x['branch_signature']:
        c.close(); raise HTTPException(409,'僅能協助修正尚未由分館簽名的資料')
    before=dict(x)
    if p.get('row_version')!=x['row_version']:
        c.close(); raise HTTPException(409,'配送資料已更新，請重新整理後再存檔')
    try:
        vals={key+'_final':branch_document_quantity(p[key]) if p.get(key) is not None
              else x[key+'_final'] for key in DELIVERY_QUANTITY_FIELDS}
    except HTTPException:
        c.close()
        raise
    note=(p.get('note') if 'note' in p else x['note_final']) or ''
    receipt_at=(p.get('receipt_at') if 'receipt_at' in p else x['receipt_at'])
    if receipt_at:
        try: datetime.fromisoformat(str(receipt_at).replace('Z','+00:00'))
        except Exception:
            c.close(); raise HTTPException(400,'實際簽收時間格式錯誤')
    c.execute("""UPDATE deliveries SET
                 document_final=?,document_return_final=?,outbound_final=?,inbound_final=?,
                 note_final=?,receipt_at=?,row_version=row_version+1
                 WHERE id=?""",
              (vals['document_final'],vals['document_return_final'],vals['outbound_final'],vals['inbound_final'],
               note,receipt_at,did))
    audit(c,'USER',u['id'],u['role'],'ASSIST_CORRECT_PENDING','DELIVERY',did,before=before,
          after={**vals,'note_final':note,'receipt_at':receipt_at})
    c.commit(); c.close()
    await publish({'type':'delivery.updated','id':did})
    return {'ok':True}

@app.post('/api/deliveries/{did}/admin-close')
async def admin_close_delivery(did:int, req:Request):
    u=require_user(req,['ADMIN'])
    p=await req.json()
    reason=(p.get('reason') or '').strip()
    if not reason:
        raise HTTPException(400,'行政結案原因必填')
    c=db(); lock_schedule_writes(c)
    x=c.execute('SELECT * FROM deliveries WHERE id=?',(did,)).fetchone()
    if not x:
        c.close(); raise HTTPException(404,'找不到配送資料')
    if x['status'] not in ('WAITING_BRANCH','LATE_BRANCH_PENDING') or x['branch_signed_at'] or x['branch_signature']:
        c.close(); raise HTTPException(409,'僅能對尚未取得分館簽名的資料行政結案')
    before=dict(x)
    closed_at=now()
    c.execute("""UPDATE deliveries SET status='ADMIN_CLOSED',
                 admin_closed_at=?,admin_closed_by=?,admin_close_reason=?,
                 row_version=row_version+1 WHERE id=?""",
              (closed_at,u['id'],reason,did))
    audit(c,'USER',u['id'],u['role'],'ADMIN_CLOSE_DELIVERY','DELIVERY',did,
          before=before,after={'status':'ADMIN_CLOSED','reason':reason,'admin_closed_at':closed_at})
    c.commit(); c.close()
    await publish({'type':'delivery.updated','id':did})
    return {'ok':True,'status':'ADMIN_CLOSED','reason':reason}

@app.post('/api/deliveries/{did}/void')
async def void_delivery(did:int,req:Request):
    u=require_user(req,['ADMIN']); p=await req.json(); reason=(p.get('reason') or '').strip()
    if not reason: raise HTTPException(400,'作廢原因必填')
    c=db(); lock_schedule_writes(c); x=c.execute('SELECT * FROM deliveries WHERE id=?',(did,)).fetchone()
    if not x: c.close(); raise HTTPException(404,'找不到配送資料')
    if x['status']=='VOID': c.close(); return {'ok':True,'already_void':True}
    dr=c.execute('SELECT driver_signature FROM daily_routes WHERE id=?',(x['daily_route_id'],)).fetchone()
    if x['branch_signed_at'] or x['branch_signature']:
        c.close(); raise HTTPException(409,'分館已簽名的配送不可作廢')
    if dr and dr['driver_signature']:
        c.close(); raise HTTPException(409,'司機已完成路線簽名，該配送不可再作廢')
    before=dict(x)
    c.execute("UPDATE deliveries SET status='VOID',voided_at=?,voided_by=?,void_reason=?,row_version=row_version+1 WHERE id=?",(now(),u['id'],reason,did))
    audit(c,'USER',u['id'],u['role'],'VOID_DELIVERY','DELIVERY',did,before=before,after={'status':'VOID','reason':reason})
    c.commit(); c.close(); await publish({'type':'delivery.updated','id':did}); return {'ok':True}

@app.get('/api/secretary/documents/prefill-items')
def prefill_items(req:Request,service_date:str,branch_id:int):
    require_user(req,['ADMIN','SECRETARY','SECRETARIAT'])
    try: date.fromisoformat(service_date)
    except: raise HTTPException(400,'日期格式錯誤')
    c=db()
    x=c.execute('SELECT id FROM deliveries WHERE service_date=? AND branch_id=? AND status<>?',(service_date,branch_id,'VOID')).fetchone()
    rows=[dict(r) for r in c.execute('SELECT item_type,item_name,quantity,unit FROM delivery_items WHERE delivery_id=? ORDER BY id',(x['id'],)).fetchall()] if x else []
    c.close()
    return rows

@app.put('/api/secretary/documents/prefill-items')
async def save_prefill_items(req:Request):
    u=require_user(req,['ADMIN','SECRETARY','SECRETARIAT'])
    p=await req.json()
    try:
        d=str(p['service_date']); date.fromisoformat(d); bid=int(p['branch_id'])
    except: raise HTTPException(400,'配送日期或分館格式錯誤')
    if d<today(): raise HTTPException(400,'不可預填過去日期')
    items=p.get('items')
    if not isinstance(items,list): raise HTTPException(400,'隨車物品格式錯誤')
    allowed={'DOCUMENT_BAG','ATTACHMENT_BAG','PRIZE','CONSUMABLE','POSTER','NEWBORN_GIFT','BOOKCLUB_RESOURCE','PROMOTION','STATIONERY','OTHER'}
    clean=[]
    for item in items:
        if not isinstance(item,dict): raise HTTPException(400,'隨車物品格式錯誤')
        typ=str(item.get('item_type') or '').upper(); name=str(item.get('item_name') or '').strip()
        try: qty=int(item.get('quantity') or 0)
        except: raise HTTPException(400,'數量必須是整數')
        if typ not in allowed or qty<0 or (typ=='OTHER' and not name):
            raise HTTPException(400,'隨車物品類型、名稱或數量錯誤')
        if qty: clean.append((typ,name,qty,str(item.get('unit') or '件').strip()[:20] or '件'))
    c=db()
    try:
        lock_schedule_writes(c)
        x=ensure_prefill_delivery(c,d,bid)
        dr=c.execute('SELECT secretary_signature FROM daily_routes WHERE id=?',(x['daily_route_id'],)).fetchone()
        if (dr and dr['secretary_signature']) or is_report_locked(c,d):
            raise HTTPException(409,'路線已簽核或日報已鎖定，不能修改隨車物品')
        c.execute('DELETE FROM delivery_items WHERE delivery_id=?',(x['id'],))
        for typ,name,qty,unit in clean:
            c.execute('INSERT INTO delivery_items(delivery_id,item_type,item_name,quantity,unit,created_by,updated_at) VALUES(?,?,?,?,?,?,?)',(x['id'],typ,name,qty,unit,u['id'],now()))
        audit(c,'USER',u['id'],u['role'],'PREFILL_DELIVERY_ITEMS','DELIVERY',x['id'],after={'service_date':d,'items':[{'item_type':t,'item_name':n,'quantity':q,'unit':unit} for t,n,q,unit in clean]})
        c.commit(); _prefill_cache_clear(d)
        return {'ok':True,'count':len(clean)}
    except:
        c.rollback(); raise
    finally: c.close()

@app.get('/api/secretary/deliveries/{did}/items')
def get_delivery_items(did:int,req:Request):
    require_user(req,['ADMIN','SECRETARY','SECRETARIAT']); c=db()
    rows=[dict(x) for x in c.execute("SELECT id,item_type,item_name,quantity,unit,updated_at FROM delivery_items WHERE delivery_id=? ORDER BY id",(did,)).fetchall()]
    c.close(); return rows

@app.put('/api/secretary/deliveries/{did}/items')
async def put_delivery_items(did:int,req:Request):
    u=require_user(req,['SECRETARY','SECRETARIAT']); p=await req.json(); items=p.get('items') or []
    if not isinstance(items,list): raise HTTPException(400,'隨車物品格式錯誤')
    c=db(); lock_schedule_writes(c); x=c.execute('SELECT * FROM deliveries WHERE id=?',(did,)).fetchone()
    if not x: c.close(); raise HTTPException(404,'找不到配送資料')
    if x['status']=='VOID': c.close(); raise HTTPException(409,'已取消的配送不可修改品項')
    dr=c.execute('SELECT secretary_signature FROM daily_routes WHERE id=?',(x['daily_route_id'],)).fetchone()
    if dr and dr['secretary_signature']: c.close(); raise HTTPException(409,'本路線總館已完成簽核，隨車物品已鎖定')
    allowed={'DOCUMENT_BAG','ATTACHMENT_BAG','PRIZE','CONSUMABLE','POSTER','NEWBORN_GIFT','BOOKCLUB_RESOURCE','PROMOTION','STATIONERY','OTHER'}; clean=[]
    for item in items:
        typ=str(item.get('item_type') or '').upper(); name=(item.get('item_name') or '').strip()
        try: qty=int(item.get('quantity') or 0)
        except: c.close(); raise HTTPException(400,'隨車物品數量必須是整數')
        if typ not in allowed: c.close(); raise HTTPException(400,'隨車物品類型錯誤')
        if qty<0: c.close(); raise HTTPException(400,'隨車物品數量不可小於 0')
        if typ=='OTHER' and not name: c.close(); raise HTTPException(400,'其他項目請填名稱')
        if qty==0: continue
        clean.append((typ,name,qty,str(item.get('unit') or '件').strip()[:20] or '件'))
    c.execute('DELETE FROM delivery_items WHERE delivery_id=?',(did,))
    for typ,name,qty,unit in clean:
        c.execute('INSERT INTO delivery_items(delivery_id,item_type,item_name,quantity,unit,created_by,updated_at) VALUES(?,?,?,?,?,?,?)',(did,typ,name,qty,unit,u['id'],now()))
    audit(c,'USER',u['id'],u['role'],'SET_DELIVERY_ITEMS','DELIVERY',did,after={'items':[{'item_type':a,'item_name':b,'quantity':q,'unit':unit} for a,b,q,unit in clean]})
    c.commit(); c.close(); return {'ok':True,'items':[{'item_type':a,'item_name':b,'quantity':q,'unit':unit} for a,b,q,unit in clean]}


@app.post('/api/branch-session/desktop-login')
async def branch_desktop_login(req:Request):
    raise HTTPException(410,'請使用所屬分館專屬網址或固定 QR Code')

BRANCH_UNSIGNED_STATUSES = ('WAITING_SECRETARY','WAITING_DRIVER','WAITING_BRANCH','LATE_BRANCH_PENDING')
BRANCH_UNSIGNED_SQL = """status IN ('WAITING_SECRETARY','WAITING_DRIVER','WAITING_BRANCH','LATE_BRANCH_PENDING')
    AND branch_signed_at IS NULL AND branch_signature IS NULL"""


def branch_history_earliest():
    current=date.fromisoformat(today())
    serial=current.year*12+current.month-1-11
    return date(serial//12,serial%12+1,1).isoformat()


def branch_ensure_today(c, branch_id):
    # Generate only the current scheduled day, using the existing calendar and
    # transaction-safe builder. Never create retrospective or tomorrow tasks.
    day=today()
    branch=c.execute('SELECT * FROM branches WHERE id=? AND active=1',(branch_id,)).fetchone()
    if not branch:
        return None
    def lookup():
        return c.execute('SELECT * FROM deliveries WHERE branch_id=? AND service_date=?',
                         (branch_id,day)).fetchone()
    activate_today_prefills(c)
    row=lookup()
    if row is None and branch_expected_on(c,branch,day):
        rebuild_service_date(c,day)
        row=lookup()
    return row if row and row['status']!='VOID' else None


def branch_can_sign(c, x):
    if (x['status'] not in BRANCH_UNSIGNED_STATUSES or x['branch_signed_at']
            or x['branch_signature'] or not current_branch_history_date(x['service_date'])):
        return False
    if x['status']=='LATE_BRANCH_PENDING':
        # Preserve the established exception for actual driver-deferred receipts.
        return not office_driver_info_submitted(c,x['id']) or not is_report_locked(c,x['service_date'])
    if is_report_locked(c,x['service_date']):
        return False
    route=c.execute('SELECT * FROM daily_routes WHERE id=?',(x['daily_route_id'],)).fetchone()
    if not route or route['status']!='ACTIVE' or any(route[k] for k in
            ('driver_signature','driver_signed_at','secretary_signature','secretary_signed_at')):
        return False
    if c.execute('SELECT 1 FROM global_closures WHERE service_date=?',(x['service_date'],)).fetchone():
        return False
    exception=c.execute('SELECT exception_type FROM delivery_exceptions WHERE service_date=? AND branch_id=?',
                        (x['service_date'],x['branch_id'])).fetchone()
    return not exception or exception['exception_type']=='ADD'


def branch_historical_unsigned(c, branch_id):
    rows=c.execute(f"""SELECT * FROM deliveries WHERE branch_id=? AND service_date>=?
        AND service_date<? AND {BRANCH_UNSIGNED_SQL} ORDER BY service_date DESC,id DESC""",
        (branch_id,branch_history_earliest(),today())).fetchall()
    return [x for x in rows if branch_can_sign(c,x)]


def branch_requires_actual_receipt(x):
    return x['status']!='LATE_BRANCH_PENDING' and (
        x['status'] in ('WAITING_SECRETARY','WAITING_DRIVER') or x['service_date']<today()
        or x['outbound_final'] is None)


def branch_signed_quantities(c,x):
    # For pending corrections show the exact quantity snapshot the branch signed;
    # the final/report values remain unchanged until the driver confirms.
    quantities=delivery_quantities(x)
    proposal=pending_document_correction(c,x)
    if proposal:
        quantities.update({key:proposal[key] for key in DELIVERY_QUANTITY_FIELDS if key in proposal})
    return quantities


def branch_initial_receipt_quantities(c,x):
    event=c.execute("""SELECT after_json FROM audit_logs WHERE entity_type='DELIVERY'
        AND entity_id=? AND action IN ('BRANCH_SIGN','BRANCH_LATE_SIGN') ORDER BY id LIMIT 1""",
        (str(x['id']),)).fetchone()
    if event:
        saved=json.loads(event['after_json'])
        return {key:saved.get(key) for key in DELIVERY_QUANTITY_FIELDS}
    return delivery_quantities(x)


@app.post('/api/branch-session/verify')
async def branch_verify(req:Request):
    p=await req.json(); c=db(); b=c.execute('SELECT * FROM branches WHERE access_token_hash=? AND active=1',(thash(p.get('token','')),)).fetchone()
    if not b or not verify_secret(p.get('pin',''),b['pin_hash']):c.close();raise HTTPException(401,'QR或驗證碼錯誤')
    x=branch_ensure_today(c,b['id'])
    if not x:
        pending=branch_historical_unsigned(c,b['id'])
        x=pending[0] if pending else None
    raw=secrets.token_urlsafe(32);c.execute('INSERT INTO branch_sessions(token_hash,branch_id,delivery_id,expires_at) VALUES(?,?,?,?)',(thash(raw),b['id'],x['id'] if x else None,future_iso(minutes=30)));c.commit()
    is_historical_late=bool(x and x['service_date']<today() and branch_can_sign(c,x))
    result={'session':raw,'branch':b['name'],'service_date':x['service_date'] if x else None,
            'late_pending':bool(x and x['status']=='LATE_BRANCH_PENDING'),
            'historical_late_pending':is_historical_late}
    c.close()
    return result
def branch_auth(req):
    auth=req.headers.get('Authorization',''); raw=auth[7:] if auth.startswith('Bearer ') else ''
    c=db();r=c.execute('SELECT * FROM branch_sessions WHERE token_hash=? AND expires_at>?',(thash(raw),now())).fetchone();c.close();
    if not r:raise HTTPException(401,'BRANCH_SESSION_EXPIRED')
    return dict(r)

def _signer_name(value):
    if not isinstance(value,str):
        raise HTTPException(400,'簽收人姓名必須是文字')
    name=' '.join(value.split())
    if not name or len(name)>80 or any(ord(ch)<32 for ch in name):
        raise HTTPException(400,'請輸入 1～80 字的簽收人姓名')
    return name


def _signer_branch(c,session):
    if not c.execute('SELECT id FROM branches WHERE id=? AND active=1',(session['branch_id'],)).fetchone():
        raise HTTPException(403,'分館已停用')


def _selected_signing_identity(c,session,payload):
    """Snapshot an active, branch-scoped name and require meaningful signature ink."""
    _signer_branch(c,session)
    ident=payload.get('signer_id')
    if isinstance(ident,bool) or not isinstance(ident,int) or ident<=0:
        raise HTTPException(400,'請從本站名單選擇簽收人員')
    person=c.execute('SELECT id,name FROM branch_signers WHERE id=? AND branch_id=? AND active=1',
                     (ident,session['branch_id'])).fetchone()
    if not person: raise HTTPException(409,'所選人員已停用或不屬於本站，請重新選擇')
    if 'signer' in payload and payload['signer']!=person['name']:
        raise HTTPException(409,'所選人員姓名已變更，請重新載入並選擇')
    signature=payload.get('signature')
    validate_branch_signature(signature, require_handwriting=True)
    return person['name'],signature


def validate_branch_signature(signature, *, require_handwriting=False):
    if not isinstance(signature,str) or len(signature)>4000000 or not re.fullmatch(r'data:image/(?:png|jpeg);base64,[A-Za-z0-9+/=]+',signature):
        raise HTTPException(400,'請完成手寫簽名')
    try:
        from PIL import Image, ImageChops
        raw=base64.b64decode(signature.split(',',1)[1],validate=True)
        with Image.open(io.BytesIO(raw)) as image:
            if image.format not in ('PNG','JPEG') or image.width*image.height>2000000:
                raise ValueError('Invalid image')
            rgba=image.convert('RGBA')
            white=Image.new('RGBA',rgba.size,'white')
            rendered=Image.alpha_composite(white,rgba).convert('RGB')
            if ImageChops.difference(rendered,white.convert('RGB')).getbbox() is None:
                raise ValueError('Blank signature')
            if require_handwriting:
                # Match the branch canvas check: ignore transparent/faint marks;
                # require a modest ink footprint, not a particular name or shape.
                red,green,blue=rendered.split()
                darkest=ImageChops.darker(ImageChops.darker(red,green),blue)
                mask=darkest.point(lambda value:255 if value<=223 else 0)
                bounds=mask.getbbox()
                if not bounds or max(bounds[2]-bounds[0],bounds[3]-bounds[1])<24 or mask.histogram()[255]<32:
                    raise HTTPException(400,'簽名筆跡過少，請清除後重新完成手寫簽名')
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400,'請完成有效的手寫簽名')


@app.get('/api/branch-session/signers')
def branch_signers(req:Request, include_inactive:bool=False):
    session=branch_auth(req); c=db()
    try:
        _signer_branch(c,session)
        sql='SELECT id,name,active,created_at,updated_at FROM branch_signers WHERE branch_id=?'
        if not include_inactive: sql+=' AND active=1'
        return [dict(row) for row in c.execute(sql+' ORDER BY active DESC,name,id',(session['branch_id'],)).fetchall()]
    finally: c.close()


@app.post('/api/branch-session/signers')
async def add_branch_signer(req:Request):
    session=branch_auth(req); payload=await req.json()
    if not isinstance(payload,dict) or set(payload)!={'name'}:
        raise HTTPException(400,'僅可提供簽收人姓名')
    name=_signer_name(payload['name']); c=db()
    try:
        lock_schedule_writes(c)
        _signer_branch(c,session)
        timestamp=now()
        cur=c.execute('INSERT INTO branch_signers(branch_id,name,active,created_at,updated_at) VALUES(?,?,1,?,?) ON CONFLICT(branch_id,name) DO NOTHING',(session['branch_id'],name,timestamp,timestamp))
        if cur.rowcount==0: raise HTTPException(409,'此分館已有同名簽收人，請查看有效或已停用名單')
        signer_id=cur.lastrowid
        audit(c,'BRANCH',session['branch_id'],'BRANCH','ADD_BRANCH_SIGNER','BRANCH_SIGNER',signer_id,after={'name':name,'active':1})
        c.commit()
        return {'id':signer_id,'name':name,'active':1}
    except Exception:
        c.rollback(); raise
    finally: c.close()


@app.patch('/api/branch-session/signers/{signer_id}')
async def update_branch_signer(req:Request,signer_id:int):
    session=branch_auth(req); payload=await req.json()
    if not isinstance(payload,dict) or not payload or set(payload)-{'name','active'}:
        raise HTTPException(400,'僅可修改姓名及啟用狀態')
    name=_signer_name(payload['name']) if 'name' in payload else None
    if 'active' in payload and not isinstance(payload['active'],bool):
        raise HTTPException(400,'啟用狀態必須是布林值')
    c=db()
    try:
        lock_schedule_writes(c)
        _signer_branch(c,session)
        row=c.execute('SELECT * FROM branch_signers WHERE id=? AND branch_id=?',(signer_id,session['branch_id'])).fetchone()
        if not row: raise HTTPException(404,'找不到本站簽收人')
        # Update only requested columns; concurrent renames cannot undo a deactivation.
        columns=[]; values=[]
        if name is not None: columns.append('name=?'); values.append(name)
        if 'active' in payload: columns.append('active=?'); values.append(int(payload['active']))
        columns.append('updated_at=?'); values.append(now())
        values.extend([signer_id,session['branch_id']])
        try:
            c.execute('UPDATE branch_signers SET '+','.join(columns)+' WHERE id=? AND branch_id=?',values)
        except Exception as error:
            if isinstance(error,sqlite3.IntegrityError) or (psycopg and isinstance(error,psycopg.errors.UniqueViolation)):
                raise HTTPException(409,'此分館已有同名簽收人') from error
            raise
        after=c.execute('SELECT id,name,active,created_at,updated_at FROM branch_signers WHERE id=? AND branch_id=?',(signer_id,session['branch_id'])).fetchone()
        audit(c,'BRANCH',session['branch_id'],'BRANCH','UPDATE_BRANCH_SIGNER','BRANCH_SIGNER',signer_id,before={'name':row['name'],'active':row['active']},after={'name':after['name'],'active':after['active']})
        c.commit(); return dict(after)
    except Exception:
        c.rollback(); raise
    finally: c.close()

@app.get('/api/branch-session/today')
def branch_today(req:Request):
    s=branch_auth(req); c=db()
    try:
        _signer_branch(c,s)
        activate_today_prefills(c)
        if s['delivery_id'] is None:
            current=branch_ensure_today(c,s['branch_id'])
            if current:
                c.execute('UPDATE branch_sessions SET delivery_id=? WHERE token_hash=? AND delivery_id IS NULL',
                          (current['id'],s['token_hash']))
                c.commit()
                s=branch_auth(req)
        x=c.execute('SELECT x.*,b.name branch_name,r.code route_code FROM deliveries x JOIN branches b ON b.id=x.branch_id LEFT JOIN daily_routes dr ON dr.id=x.daily_route_id LEFT JOIN routes r ON r.id=dr.route_id WHERE x.id=? AND x.branch_id=?',(s['delivery_id'],s['branch_id'])).fetchone()
        if not x or x['status']=='VOID':
            branch=c.execute('SELECT name FROM branches WHERE id=? AND active=1',(s['branch_id'],)).fetchone()
            if not branch: raise HTTPException(403,'分館已停用')
            return {'id':None,'branch_name':branch['name'],'status':'NO_DELIVERY','service_date':None}
        corr=c.execute("SELECT * FROM corrections WHERE delivery_id=? ORDER BY CASE WHEN status='PENDING' THEN 0 ELSE 1 END,id DESC LIMIT 1",(x['id'],)).fetchone()
        items=[dict(r) for r in c.execute('SELECT item_type,item_name,quantity FROM delivery_items WHERE delivery_id=? ORDER BY id',(x['id'],)).fetchall()]
        out=dict(x); out['correction']=dict(corr) if corr else None; out['items']=items
        out['can_correct_document']=can_correct_branch_document(c,x)
        out['office_quantity_draft']=office_quantity_draft(c,x) if out['can_correct_document'] else None
        out['today']=today()
        out['can_sign']=branch_can_sign(c,x)
        out['requires_actual_receipt']=out['can_sign'] and branch_requires_actual_receipt(x)
        if x['branch_signed_at'] or x['branch_signature']:
            out['signed_quantities']=branch_signed_quantities(c,x)
            out['initial_receipt_quantities']=branch_initial_receipt_quantities(c,x)
        if out['can_sign'] or out['can_correct_document']:
            out['quantity_sources']=delivery_quantity_sources(c,x)
            out['quantity_history']=branch_quantity_history(c,x)
        proposal=pending_document_correction(c,x)
        out['pending_document']=proposal.get('document') if proposal else None
        out['document_corrections_pending']=bool(proposal)
        return out
    finally: c.close()
@app.get('/api/branch-session/tasks')
def branch_session_tasks(req:Request):
    sess=branch_auth(req)
    c=db()
    try:
        _signer_branch(c,sess)
        current=branch_ensure_today(c,sess['branch_id'])
        historical=branch_historical_unsigned(c,sess['branch_id'])
        drafts=office_pending_quantity_drafts(c,branch_id=sess['branch_id'])
        selected=c.execute("SELECT id,service_date FROM deliveries WHERE id=? AND branch_id=?",(sess['delivery_id'],sess['branch_id'])).fetchone()
        summary=lambda x: {key:x[key] for key in ('id','service_date','status')}
        return {'today':summary(current) if current else None,'historical':[summary(x) for x in historical],
                'selected':dict(selected) if selected else None,'office_corrections':[summary(x) for x in drafts]}
    finally:
        c.close()

@app.get('/api/branch-session/history')
def branch_session_history(req:Request, month:str|None=None, pending_only:bool=False):
    """V19.3: authenticated branch's own current/previous month delivery history."""
    sess=branch_auth(req)
    current=today()[:7]
    year,mon=map(int,current.split('-'))
    previous=f'{year-1 if mon==1 else year:04d}-{12 if mon==1 else mon-1:02d}'
    selected=(month or current).strip()
    allowed_months={(date((year*12+mon-1-i)//12, (year*12+mon-1-i)%12+1, 1)).strftime('%Y-%m') for i in range(12)}
    if selected not in allowed_months:
        raise HTTPException(400,'僅支援最近 12 個月')
    # Compare YYYY-MM lexical ranges; keep all rows for the branch, excluding void records.
    end=f'{int(selected[:4])+1:04d}-01' if selected.endswith('-12') else f'{selected[:4]}-{int(selected[5:])+1:02d}'
    c=db()
    try:
        _signer_branch(c,sess)
        rows=c.execute("""SELECT x.id,x.service_date,x.status,x.branch_id,x.daily_route_id,x.row_version,
            x.document_final,x.document_return_final,x.outbound_final,x.inbound_final,
            x.signer_name,x.correction_signer_name,x.branch_signed_at,x.receipt_at,x.corrected_at,
            x.driver_confirmed_at,x.note_final,CASE WHEN x.branch_signature IS NULL THEN 0 ELSE 1 END branch_signature,r.code route_code,
            CASE WHEN x.branch_signature IS NOT NULL OR x.correction_signature IS NOT NULL THEN 1 ELSE 0 END has_signatures,
            COALESCE(owner.name,driver.name) driver_name
            FROM deliveries x
            JOIN daily_routes dr ON dr.id=x.daily_route_id
            JOIN routes r ON r.id=dr.route_id
            LEFT JOIN drivers driver ON driver.id=dr.driver_id
            LEFT JOIN delivery_driver_assignments da ON da.delivery_id=x.id
            LEFT JOIN drivers owner ON owner.id=da.driver_id
            WHERE x.branch_id=? AND x.service_date>=? AND x.service_date<? AND x.service_date<=? AND x.status<>'VOID'
            ORDER BY x.service_date DESC,x.id DESC""",
            (sess['branch_id'],selected+'-01',end,today())).fetchall()
        data=[]
        for row in rows:
            item=dict(row)
            item['can_correct_document']=can_correct_branch_document(c,row)
            item['office_quantity_draft']=bool(item['can_correct_document'] and office_quantity_draft(c,row))
            if pending_document_correction(c,row):
                item['document_corrections_pending']=True
                item['signed_quantities']=branch_signed_quantities(c,row)
            item.pop('branch_signature')
            item['late_pending']=branch_can_sign(c,row) and (
                item['service_date']<today() or item['status']=='LATE_BRANCH_PENDING')
            if not pending_only or item['late_pending']:
                data.append(item)
        return {'month':selected,'current_month':current,'previous_month':previous,
                'pending_only':pending_only,'total':len(data),'records':data}
    finally:
        c.close()

@app.get('/api/branch-session/history/{delivery_id}/signatures')
def branch_history_signatures(delivery_id:int,req:Request):
    sess=branch_auth(req)
    c=db()
    try:
        _signer_branch(c,sess)
        current=date.fromisoformat(today())
        serial=current.year*12+current.month-1-11
        earliest=date(serial//12,serial%12+1,1).isoformat()
        next_month=(current.replace(day=28)+timedelta(days=4)).replace(day=1).isoformat()
        row=c.execute("""SELECT id,service_date,signer_name,branch_signed_at,branch_signature,
            correction_signer_name,corrected_at,correction_signature
            FROM deliveries WHERE id=? AND branch_id=? AND status<>'VOID'
            AND service_date>=? AND service_date<?""",
            (delivery_id,sess['branch_id'],earliest,next_month)).fetchone()
        if not row: raise HTTPException(404,'找不到本站最近 12 個月的配送紀錄')
        return dict(row)
    finally: c.close()

def current_branch_history_date(service_date):
    return branch_history_earliest() <= service_date <= today()


@app.post('/api/branch-session/select-task')
async def branch_session_select_task(req:Request):
    sess=branch_auth(req)
    p=await req.json()
    try: did=int(p.get('delivery_id'))
    except (ValueError,TypeError): raise HTTPException(400,'配送紀錄編號錯誤')
    c=db()
    _signer_branch(c,sess)
    x=c.execute("SELECT * FROM deliveries WHERE id=? AND branch_id=?",(did,sess['branch_id'])).fetchone()
    if not x or not (x['service_date']==today() and x['status']!='VOID'
        or branch_can_sign(c,x) or can_correct_branch_document(c,x)):
        c.close()
        raise HTTPException(403,'此分館無法選擇該配送紀錄')
    c.execute("UPDATE branch_sessions SET delivery_id=? WHERE token_hash=? AND branch_id=?",(did,sess['token_hash'],sess['branch_id']))
    c.commit();c.close()
    return {'ok':True,'delivery_id':did,'service_date':x['service_date']}

@app.post('/api/branch-session/sign')
async def branch_sign(req:Request):
    sess=branch_auth(req)
    p=await req.json()
    if not isinstance(p,dict):
        raise HTTPException(400,'簽收資料格式錯誤')
    if p.get('delivery_id',sess['delivery_id'])!=sess['delivery_id']:
        raise HTTPException(409,'配送選擇已變更，請重新整理')
    c=db()

    try:
        lock_schedule_writes(c)
        _signer_branch(c,sess)
        receipt_at=(p.get('receipt_at') or now()).strip()
        try:
            datetime.fromisoformat(receipt_at.replace('Z','+00:00'))
        except Exception:
            raise HTTPException(400,'實際簽收時間格式錯誤')

        x=c.execute('SELECT * FROM deliveries WHERE id=? AND branch_id=?',(sess['delivery_id'],sess['branch_id'])).fetchone()
        if not x:
            raise HTTPException(404,'找不到配送資料')

        late=(x['status']=='LATE_BRANCH_PENDING' and not x['branch_signed_at'] and not x['branch_signature'])
        office_submission=office_driver_info_submitted(c,x['id'])
        # Network replay: do not overwrite an existing signature; report whether
        # the saved receipt is the same request (legacy clients still get already_signed).
        if x['branch_signed_at'] or x['branch_signature']:
            return {'ok':True,'already_signed':True,'signed_at':x['branch_signed_at'],'status':x['status'],
                    'submission_match':p.get('signature')==x['branch_signature']
                     and p.get('quantity_review')==branch_initial_receipt_quantities(c,x)
                     and p.get('receipt_at')==x['receipt_at']}
        if (not late or office_submission) and is_report_locked(c,x['service_date']):
            raise HTTPException(409,'該日日報已鎖定')
        if not branch_can_sign(c,x):
            raise HTTPException(409,'此筆目前不是可簽收狀態')
        independent=branch_requires_actual_receipt(x)
        if independent:
            if p.get('actual_received') is not True:
                raise HTTPException(400,'請確認已實際完成本站交接，才能簽收')
            if not p.get('receipt_at') or not x['service_date']<=receipt_at[:10]<=today():
                raise HTTPException(400,'請依實際交接日期填寫簽收時間')

        if 'row_version' in p and p['row_version']!=x['row_version']:
            raise HTTPException(409,'配送資料已更新，請重新整理後再簽收')

        before=delivery_quantities(x)
        quantities=before.copy()
        for key in DELIVERY_QUANTITY_FIELDS:
            if key in p and p[key] is not None:
                quantities[key]=branch_document_quantity(p[key])
        verify_branch_quantity_review(p, quantities)
        require_complete_branch_quantities(quantities)
        if independent and 'quantity_review' not in p:
            raise HTTPException(400,'請先核對四項數量')
        note=p.get('note',x['note_final'])
        signer,signature=_selected_signing_identity(c,sess,p)
        # Initial receipt fields may be filled in at first signing. Changes to
        # quantities already recorded before deferred signing require review.
        proposed={
            key:value for key,value in quantities.items() if value!=before[key]
            and (independent or key=='document' or (late and before[key] is not None))
        }
        effective=quantities | {key:before[key] for key in proposed}
        if proposed:
            # Initial independent counts are not corrections of prefilled data.
            # Only changed existing values require a human explanation.
            reason=(branch_document_reason(p) if not independent or any(before[key] is not None for key in proposed)
                    else '分館實際交接後補填，待司機複核')
            audit(c,'BRANCH',sess['branch_id'],'BRANCH','BRANCH_DOCUMENT_PROPOSED','DELIVERY',x['id'],
                  before=before | {'document_original':x['document_original']},
                  after=proposed | {'signer':signer,'signer_id':p['signer_id'],
                                   'signature':signature,'first_signature':True},reason=reason)
            reopen_document_office_review(c,sess,x)
        signed_at=now()
        needs_driver=not late or bool(proposed) or office_submission
        next_status='WAITING_DRIVER_CONFIRM' if needs_driver else 'STOP_COMPLETED'
        action='BRANCH_LATE_SIGN' if late else 'BRANCH_SIGN'
        if needs_driver:
            audit(c,'BRANCH',sess['branch_id'],'BRANCH','BRANCH_RECEIPT_PENDING','DAILY_ROUTE',
                  x['daily_route_id'],after={'delivery_id':x['id'],'service_date':x['service_date']})

        if late:
            c.execute(
                """UPDATE deliveries
                   SET document_final=?,document_return_final=?,outbound_final=?,inbound_final=?,
                       note_final=?,signer_name=?,branch_signature=?,branch_signed_at=?,receipt_at=?,
                       status=?,driver_confirmed_at=CASE WHEN ? THEN NULL ELSE COALESCE(driver_confirmed_at,?) END,row_version=row_version+1
                   WHERE id=?""",
                (*effective.values(),note,signer,signature,signed_at,receipt_at,
                 next_status,needs_driver,signed_at,x['id'])
            )
        else:
            c.execute(
                """UPDATE deliveries
                   SET document_final=?,document_return_final=?,outbound_final=?,inbound_final=?,
                       note_final=?,signer_name=?,branch_signature=?,branch_signed_at=?,receipt_at=?,
                       status=?,row_version=row_version+1
                   WHERE id=?""",
                (*effective.values(),note,signer,signature,signed_at,receipt_at,
                 next_status,x['id'])
            )

        audit(
            c,'BRANCH',sess['branch_id'],'BRANCH',action,'DELIVERY',x['id'],
            before=before,
            after=quantities | {
                'service_date':x['service_date'],
                'note':note,
                'signer':signer,
                'signer_id':p['signer_id'],
                'late':late,
                'independent':independent,
                'receipt_at':receipt_at
            }
        )
        c.commit()
        await publish({'type':'delivery.updated','id':x['id']})
        return {'ok':True,'late':late,'driver_reconfirm_required':needs_driver,'delivery_id':x['id'],'signed_at':signed_at,'receipt_at':receipt_at}
    except Exception:
        c.rollback()
        raise
    finally: c.close()

@app.post('/api/branch-session/correct')
@app.post('/api/branch-session/correct-document')
async def branch_correct_document(req:Request):
    sess=branch_auth(req)
    p=await req.json()
    if not isinstance(p,dict):
        raise HTTPException(400,'更正資料格式錯誤')
    if not sess['delivery_id'] or p.get('delivery_id')!=sess['delivery_id']:
        raise HTTPException(409,'配送選擇已變更，請重新整理')
    quantities={key:branch_document_quantity(p[key]) for key in DELIVERY_QUANTITY_FIELDS
                if key in p and p[key] is not None}
    reason=branch_document_reason(p)
    c=db()
    try:
        lock_schedule_writes(c)
        _signer_branch(c,sess)
        x=c.execute('SELECT * FROM deliveries WHERE id=? AND branch_id=?',
                    (sess['delivery_id'],sess['branch_id'])).fetchone()
        if p.get('retry_submission') is True and x and x['status']=='WAITING_DRIVER_RECONFIRM':
            previous=pending_document_correction(c,x)
            if previous and p.get('signature')==previous.get('signature') and p.get('signer')==previous.get('signer') and p.get('signer_id')==previous.get('signer_id') and reason==previous.get('reason') and p.get('quantity_review')=={**delivery_quantities(x),**{k:previous[k] for k in DELIVERY_QUANTITY_FIELDS if k in previous}}:
                return {'ok':True,'status':'WAITING_DRIVER_RECONFIRM','already_submitted':True}
        if not x or not can_correct_branch_document(c,x):
            raise HTTPException(409,'此配送目前無法申請數量更正')
        if p.get('row_version')!=x['row_version']:
            raise HTTPException(409,'配送資料已更新，請重新整理後再更正')
        before=delivery_quantities(x)
        reviewed=before | quantities
        verify_branch_quantity_review(p, reviewed)
        require_complete_branch_quantities(reviewed)
        # Re-signing with the original quantities is valid, even when all
        # correction inputs are blank. Keep an explicit, complete snapshot in
        # the unchanged proposal so the driver can review all four counts.
        if reviewed==before:
            quantities=reviewed
        signer,signature=_selected_signing_identity(c,sess,p)
        previous=c.execute("""SELECT after_json FROM audit_logs WHERE entity_type='DELIVERY'
            AND entity_id=? AND action='BRANCH_DOCUMENT_PROPOSED'""",(str(x['id']),)).fetchall()
        if (signature in (x['branch_signature'],x['correction_signature'])
                or any(json.loads(r['after_json'])['signature']==signature for r in previous)):
            raise HTTPException(400,'請為這次更正重新手寫簽名')
        request=c.execute("SELECT id FROM corrections WHERE delivery_id=? AND status='PENDING' ORDER BY id DESC LIMIT 1",
                          (x['id'],)).fetchone()
        if x['status']=='WAITING_BRANCH_CORRECTION' and not request:
            raise HTTPException(409,'找不到待處理的更正申請')
        audit(c,'BRANCH',sess['branch_id'],'BRANCH','BRANCH_DOCUMENT_PROPOSED','DELIVERY',x['id'],
              before=before | {'document_original':x['document_original'],
                               'outbound_original':x['outbound_original'],
                               'driver_confirmed_at':x['driver_confirmed_at'],
                               'correction_signature':x['correction_signature']},
              after=quantities | {'signature':signature,'signer':signer,'signer_id':p['signer_id'],
                                  'request_id':request['id'] if request else None,
                                  'office_quantity_draft':office_quantity_draft(c,x)},
              reason=reason)
        reopen_document_office_review(c,sess,x)
        c.execute("""UPDATE deliveries SET status='WAITING_DRIVER_RECONFIRM',driver_confirmed_at=NULL,
                     row_version=row_version+1 WHERE id=?""",(x['id'],))
        c.commit()
    finally:
        c.close()
    await publish({'type':'delivery.updated','id':x['id']})
    return {'ok':True,'status':'WAITING_DRIVER_RECONFIRM'}


def ensure_prefill_delivery(c, service_date, branch_id):
    lock_schedule_writes(c)
    b=c.execute('SELECT * FROM branches WHERE id=?',(branch_id,)).fetchone()
    if not b or not branch_expected_on(c,b,service_date):
        raise HTTPException(409,'此分館不是所選日期的配送站點')
    dr=c.execute('SELECT * FROM daily_routes WHERE service_date=? AND route_id=?',(service_date,b['route_id'])).fetchone()
    if not dr:
        driver=default_driver_id(c,b['route_id'])
        c.execute('INSERT INTO daily_routes(service_date,route_id,driver_id) VALUES(?,?,?) ON CONFLICT(service_date,route_id) DO NOTHING',(service_date,b['route_id'],driver))
        dr=c.execute('SELECT * FROM daily_routes WHERE service_date=? AND route_id=?',(service_date,b['route_id'])).fetchone()
    x=c.execute('SELECT * FROM deliveries WHERE service_date=? AND branch_id=?',(service_date,branch_id)).fetchone()
    if not x:
        c.execute("INSERT INTO deliveries(service_date,daily_route_id,branch_id,status) VALUES(?,?,?,'WAITING_SECRETARY') ON CONFLICT(service_date,branch_id) DO NOTHING",(service_date,dr['id'],branch_id))
        x=c.execute('SELECT * FROM deliveries WHERE service_date=? AND branch_id=?',(service_date,branch_id)).fetchone()
    if x['status']=='VOID': raise HTTPException(409,'已取消的配送不可預填，請重新整理排程')
    return x

@app.get('/api/secretary/documents/prefill-v4')
def document_prefill_v4(req:Request, service_date:str|None=None):
    require_user(req,['ADMIN','SECRETARY','SECRETARIAT'])
    d=service_date or next_service_date()
    try:
        selected=date.fromisoformat(d)
    except:
        raise HTTPException(400,'日期格式錯誤')
    if selected < date.fromisoformat(today()):
        raise HTTPException(400,'公文預填只能選擇今天或未來日期')

    cache_key=('prefill',d)
    cached=_prefill_cache_get(cache_key)
    if cached is not None:
        return cached

    c=db()
    try:
        closure=c.execute('SELECT reason FROM global_closures WHERE service_date=?',(d,)).fetchone()
        if closure:
            result={'app_version':APP_VERSION,'service_date':d,'is_global_closure':True,'closure_reason':closure['reason'],'count':0,'rows':[]}
            c.close(); _prefill_cache_set(cache_key,result); return result

        branches=c.execute(f"SELECT b.id,b.code,b.name,b.route_id,b.stop_order,b.delivery_weekdays,b.delivery_frequency,r.code route_code,r.name route_name FROM branches b JOIN routes r ON r.id=b.route_id WHERE b.active=1 AND r.active=1 ORDER BY {route_code_order()},b.stop_order").fetchall()
        exceptions=c.execute("SELECT branch_id,exception_type,service_date FROM delivery_exceptions WHERE service_date=?",(d,)).fetchall()
        stop_ids={x['branch_id'] for x in exceptions if x['exception_type']=='STOP'}
        add_ids={x['branch_id'] for x in exceptions if x['exception_type']=='ADD'}

        existing_rows=c.execute("SELECT x.id,x.branch_id,x.status,x.document_final,x.outbound_original,dr.route_id,dr.driver_id,dv.name driver_name FROM deliveries x JOIN daily_routes dr ON dr.id=x.daily_route_id LEFT JOIN drivers dv ON dv.id=dr.driver_id WHERE x.service_date=?",(d,)).fetchall()
        existing_by_branch={x['branch_id']:x for x in existing_rows}

        drivers=c.execute('SELECT id,name FROM drivers WHERE active=1').fetchall()
        driver_name_by_id={x['id']:x['name'] for x in drivers}
        settings=c.execute("SELECT key,value FROM app_settings WHERE key LIKE ?",('DEFAULT_ROUTE_DRIVER_%',)).fetchall()
        default_driver_by_route={}
        for x in settings:
            try:
                default_driver_by_route[int(str(x['key']).split('_')[-1])]=int(x['value'])
            except:
                pass

        selected_weekday=selected.isoweekday()
        rows=[]
        for b in branches:
            bid=b['id']
            fixed=False
            raw=(b['delivery_weekdays'] or '').strip()
            if raw:
                try:
                    fixed=selected_weekday in {int(v.strip()) for v in raw.split(',') if v.strip()}
                except:
                    fixed=False
            expected=(fixed and bid not in stop_ids) or (bid in add_ids)
            if not expected:
                continue

            ex=existing_by_branch.get(bid)
            if ex:
                did,status,doc,outbound=ex['id'],ex['status'],ex['document_final'],ex['outbound_original']
                driver_id,driver_name=ex['driver_id'],ex['driver_name']
            else:
                did,status,doc,outbound=None,'WAITING_SECRETARY',None,None
                driver_id=default_driver_by_route.get(b['route_id'])
                if not driver_id:
                    default_name=DEFAULT_ROUTE_DRIVER_NAMES.get(int(b['route_id']))
                    driver_id=next((x['id'] for x in drivers if x['name']==default_name),None)
                driver_name=driver_name_by_id.get(driver_id) if driver_id else None

            rows.append({'id':did,'branch_id':bid,'service_date':d,'status':status,'document_final':doc,'outbound_original':outbound,'branch_code':b['code'],'branch_name':b['name'],'stop_order':b['stop_order'],'route_code':b['route_code'],'route_name':b['route_name'],'driver_id':driver_id,'driver_name':driver_name})

        result={'app_version':APP_VERSION,'service_date':d,'is_global_closure':False,'closure_reason':None,'count':len(rows),'rows':rows}
        c.close(); _prefill_cache_set(cache_key,result); return result
    except Exception as e:
        try: c.rollback()
        except: pass
        c.close(); print('PREFILL_ERROR',d,type(e).__name__,str(e),flush=True)
        raise HTTPException(500,f'公文預填讀取失敗：{type(e).__name__}: {e}')

def _prefill_save_db(user_id,user_role,d,bid,qty):
    c=db()
    try:
        x=ensure_prefill_delivery(c,d,bid)
        if not x:
            raise HTTPException(500,'無法建立所選日期配送資料')
        dr=c.execute('SELECT secretary_signature FROM daily_routes WHERE id=?',(x['daily_route_id'],)).fetchone()
        if dr and dr['secretary_signature']:
            raise HTTPException(409,'本路線總館已完成簽核，公文－總館送出數量已鎖定')
        if is_report_locked(c,d):
            raise HTTPException(409,f'{d} 日報已鎖定')
        if has_branch_document_signature(c,x['id']):
            raise HTTPException(409,'此站已有分館簽收，請至歷史紀錄查看')
        c.execute(
            '''UPDATE deliveries
               SET document_original=COALESCE(document_original,?),
                   document_final=?,
                   status=CASE WHEN status='WAITING_SECRETARY' THEN 'WAITING_DRIVER' ELSE status END,
                   row_version=row_version+1
               WHERE id=?''',
            (qty,qty,x['id'])
        )
        audit(c,'USER',user_id,user_role,'PREFILL_DOCUMENT','DELIVERY',x['id'],
              after={'service_date':d,'qty':qty})
        c.commit()
        _prefill_cache_clear(d)
        return {'ok':True,'id':x['id'],'qty':qty,'service_date':d}
    except HTTPException:
        try: c.rollback()
        except: pass
        raise
    except Exception as e:
        try: c.rollback()
        except: pass
        print('PREFILL_SAVE_ERROR',d,bid,type(e).__name__,str(e),flush=True)
        raise HTTPException(500,f'公文預填存檔失敗：{type(e).__name__}: {e}')
    finally:
        c.close()

@app.post('/api/secretary/documents/prefill-save')
async def document_prefill_save(req:Request):
    u=require_user(req,['ADMIN','SECRETARY','SECRETARIAT']); p=await req.json(); d=str(p.get('service_date') or '')
    try: date.fromisoformat(d); bid=int(p.get('branch_id')); qty=int(p.get('qty'))
    except: raise HTTPException(400,'日期、分館或公文數量格式錯誤')
    if qty<0: raise HTTPException(400,'公文數量不可小於 0')
    return await asyncio.to_thread(_prefill_save_db,u['id'],u['role'],d,bid,qty)

def _prefill_batch_db(user_id,user_role,d,items):
    c=db(); changed=0; total=0
    try:
        for it in items:
            bid=int(it.get('branch_id')); qty=int(it.get('qty'))
            if qty<0: raise HTTPException(400,'公文數量不可小於 0')
            x=ensure_prefill_delivery(c,d,bid)
            dr=c.execute('SELECT secretary_signature FROM daily_routes WHERE id=?',(x['daily_route_id'],)).fetchone()
            if dr and dr['secretary_signature']: continue
            if is_report_locked(c,d) or has_branch_document_signature(c,x['id']): continue
            c.execute("UPDATE deliveries SET document_original=COALESCE(document_original,?),document_final=?,status=CASE WHEN status='WAITING_SECRETARY' THEN 'WAITING_DRIVER' ELSE status END,row_version=row_version+1 WHERE id=?",(qty,qty,x['id']))
            changed+=1; total+=qty
        audit(c,'USER',user_id,user_role,'PREFILL_DOCUMENT_BATCH','DELIVERY',d,after={'service_date':d,'changed':changed,'total':total})
        c.commit()
        _prefill_cache_clear(d)
        return {'ok':True,'changed':changed,'total':total}
    except HTTPException:
        c.rollback(); raise
    except Exception as e:
        c.rollback()
        print('PREFILL_BATCH_ERROR',d,type(e).__name__,str(e),flush=True)
        raise HTTPException(500,f'公文批次預填失敗：{type(e).__name__}: {e}')
    finally:
        c.close()

@app.post('/api/secretary/documents/prefill-batch')
async def document_prefill_batch(req:Request):
    u=require_user(req,['ADMIN','SECRETARY','SECRETARIAT']); p=await req.json(); d=str(p.get('service_date') or ''); items=p.get('items') or []
    try: date.fromisoformat(d)
    except: raise HTTPException(400,'日期格式錯誤')
    return await asyncio.to_thread(_prefill_batch_db,u['id'],u['role'],d,items)

@app.patch('/api/secretary/deliveries/{did}/document')
async def set_doc(did:int,req:Request):
    u=require_user(req,['ADMIN','SECRETARY','SECRETARIAT']); p=await req.json()
    try: qty=int(p.get('qty'))
    except: raise HTTPException(400,'公文數量必須是整數')
    if qty < 0: raise HTTPException(400,'公文數量不可小於 0')
    c=db(); lock_schedule_writes(c); x=c.execute(f'SELECT * FROM deliveries x WHERE id=? AND {OPERATING_DELIVERY_SQL}',(did,)).fetchone()
    if not x: c.close(); raise HTTPException(404,'找不到配送資料')
    if x['status']=='VOID': c.close(); raise HTTPException(409,'已取消的配送不可修改')
    if is_report_locked(c,x['service_date']):
        c.close(); raise HTTPException(409,f"{x['service_date']} 日報已鎖定")
    dr=c.execute('SELECT secretary_signature FROM daily_routes WHERE id=?',(x['daily_route_id'],)).fetchone()
    if dr and dr['secretary_signature']:
        c.close(); raise HTTPException(409,'本路線總館已完成簽核，公文－總館送出數量已鎖定')
    if has_branch_document_signature(c,did):
        c.close(); raise HTTPException(409,'此站已有分館簽收，請至歷史紀錄查看')
    before={'qty':x['document_final']}
    c.execute("UPDATE deliveries SET document_original=COALESCE(document_original,?),document_final=?,status=CASE WHEN status='WAITING_SECRETARY' THEN 'WAITING_DRIVER' ELSE status END,row_version=row_version+1 WHERE id=?",(qty,qty,did))
    audit(c,'USER',u['id'],u['role'],'SET_DOCUMENT','DELIVERY',did,before=before,after={'qty':qty})
    c.commit(); c.close(); await publish({'type':'delivery.updated','id':did}); return {'ok':True,'qty':qty,'locked':False}

@app.post('/api/secretary/documents/zero-all')
async def zero_all(req:Request, service_date:str|None=None):
    u=require_user(req,['ADMIN','SECRETARY','SECRETARIAT'])
    d=service_date or today()
    try: date.fromisoformat(d)
    except: raise HTTPException(400,'日期格式錯誤')
    c=db(); lock_schedule_writes(c)
    if d>today():
        rebuild_service_date(c,d,commit=False)
    if is_report_locked(c,d): c.close(); raise HTTPException(409,f'{d} 日報已鎖定')
    cur=c.execute(f"""UPDATE deliveries AS x SET document_original=COALESCE(document_original,0),document_final=0,
                    status=CASE WHEN status='WAITING_SECRETARY' THEN 'WAITING_DRIVER' ELSE status END,row_version=row_version+1
                    WHERE service_date=? AND status<>'VOID' AND {OPERATING_DELIVERY_SQL} AND branch_signed_at IS NULL AND branch_signature IS NULL
                    AND daily_route_id IN (SELECT id FROM daily_routes WHERE service_date=? AND secretary_signature IS NULL)""",(d,d))
    changed=cur.rowcount
    audit(c,'USER',u['id'],u['role'],'ZERO_ALL_DOCUMENTS','DAY',d,after={'changed':changed,'service_date':d})
    c.commit(); c.close()
    if d==today(): await publish({'type':'dashboard.refresh'})
    return {'ok':True,'changed':changed,'service_date':d}

@app.post('/api/secretary/documents/batch')
async def batch_documents(req:Request):
    u=require_user(req,['ADMIN','SECRETARY','SECRETARIAT']); p=await req.json(); items=p.get('items') or []
    if not isinstance(items,list) or not items: raise HTTPException(400,'沒有可存檔的公文數量')
    d=p.get('service_date') or today()
    try: date.fromisoformat(d)
    except: raise HTTPException(400,'日期格式錯誤')
    c=db(); lock_schedule_writes(c)
    if d>today():
        rebuild_service_date(c,d,commit=False)
    if is_report_locked(c,d): c.close(); raise HTTPException(409,f'{d} 日報已鎖定')
    prepared=[]
    for item in items:
        try: did=int(item.get('id')); qty=int(item.get('qty'))
        except: c.close(); raise HTTPException(400,'公文數量格式錯誤')
        if qty<0: c.close(); raise HTTPException(400,'公文數量需為0以上整數')
        x=c.execute(f'SELECT * FROM deliveries x WHERE id=? AND service_date=? AND {OPERATING_DELIVERY_SQL}',(did,d)).fetchone()
        if not x: c.close(); raise HTTPException(404,f'找不到 {d} 配送資料')
        if x['status']=='VOID': c.close(); raise HTTPException(409,'已取消的配送不可修改')
        dr=c.execute('SELECT secretary_signature FROM daily_routes WHERE id=?',(x['daily_route_id'],)).fetchone()
        if dr and dr['secretary_signature']: c.close(); raise HTTPException(409,f"配送 #{did} 所屬路線已完成總館簽核，公文－總館送出數量已鎖定")
        if has_branch_document_signature(c,did):
            c.close(); raise HTTPException(409,f'配送 #{did} 已有分館簽收，請至歷史紀錄查看')
        prepared.append((x,qty))
    for x,qty in prepared:
        before={'qty':x['document_final']}
        c.execute("UPDATE deliveries SET document_original=COALESCE(document_original,?),document_final=?,status=CASE WHEN status='WAITING_SECRETARY' THEN 'WAITING_DRIVER' ELSE status END,row_version=row_version+1 WHERE id=?",(qty,qty,x['id']))
        audit(c,'USER',u['id'],u['role'],'BATCH_SET_DOCUMENT','DELIVERY',x['id'],before=before,after={'qty':qty})
    c.commit(); c.close()
    if d==today(): await publish({'type':'delivery.updated','batch':True})
    return {'ok':True,'changed':len(prepared),'total':sum(q for _,q in prepared),'service_date':d}

@app.get('/api/schedule-exceptions')
def schedule_exceptions(req:Request, month:str=''):
    require_user(req,['ADMIN','SECRETARY','SECRETARIAT']); month=month or today()[:7]; c=db()
    rows=[dict(x) for x in c.execute("""SELECT e.id,e.service_date,e.branch_id,e.exception_type,e.reason,e.created_at,b.code branch_code,b.name branch_name,r.code route_code FROM delivery_exceptions e JOIN branches b ON b.id=e.branch_id LEFT JOIN routes r ON r.id=b.route_id WHERE e.service_date LIKE ? ORDER BY e.service_date,r.code,b.stop_order""",(month+'%',)).fetchall()]
    for g in c.execute("SELECT id,service_date,reason,created_at FROM global_closures WHERE service_date LIKE ? ORDER BY service_date",(month+'%',)).fetchall():
        rows.append({'id':'G'+str(g['id']),'service_date':g['service_date'],'branch_id':None,'exception_type':'CLOSED_ALL','reason':g['reason'],'created_at':g['created_at'],'branch_code':'ALL','branch_name':'全部分館','route_code':'全部'})
    c.close(); rows.sort(key=lambda x:(x['service_date'],str(x.get('route_code') or ''))); return rows

def date_span(start_date,end_date,max_days=63):
    try: a=date.fromisoformat(start_date); b=date.fromisoformat(end_date or start_date)
    except: raise HTTPException(400,'日期格式錯誤')
    if b<a: a,b=b,a
    if (b-a).days>=max_days: raise HTTPException(400,f'單次日期範圍最多{max_days}天')
    return [(a+timedelta(days=i)).isoformat() for i in range((b-a).days+1)]

@app.post('/api/schedule-exceptions/range')
async def save_schedule_range(req:Request):
    from app.services.schedule_postponement import save_range
    u=require_user(req,['ADMIN','SECRETARY','SECRETARIAT'])
    result=save_range(sys.modules[__name__],u,await req.json())
    if not result.get('preview'):
        _prefill_cache_clear()
        await publish({'type':'schedule.updated','dates':result['dates']})
    return result

@app.delete('/api/schedule-exceptions/{eid}')
async def delete_schedule_exception(eid:str,req:Request):
    from app.services.schedule_postponement import cancel_exception
    u=require_user(req,['ADMIN','SECRETARY','SECRETARIAT'])
    result=cancel_exception(sys.modules[__name__],u,eid)
    _prefill_cache_clear()
    await publish({'type':'schedule.updated'})
    return result

@app.get('/api/secretary/sign-status')
def secretary_sign_status(req:Request, service_date:str|None=None, route:str|None=None):
    require_user(req,['ADMIN','SECRETARY'])
    dte=(service_date or today()).strip()
    try: date.fromisoformat(dte)
    except Exception: raise HTTPException(400,'日期格式錯誤')
    c=db()
    rows=[dict(x) for x in c.execute(f"""SELECT dr.id,CASE WHEN {OFFICE_DRIVER_ROUTE_SQL} THEN 1 ELSE 0 END office_backfill,r.code,r.name,d.name driver_name,dr.status,dr.driver_signed_at,dr.driver_signature,dr.secretary_signature,dr.secretary_signed_at,
        (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND {PENDING_DOCUMENT_SQL}) document_corrections_pending,
        (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL} AND x.document_final IS NULL) missing_documents,
        (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}) total,
        (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND {DRIVER_DONE_SQL}) completed,
        (SELECT COALESCE(SUM({REPORT_DOCUMENT_SQL}),0) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}) document_total,
        (SELECT COALESCE(SUM(x.document_return_final),0) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}) document_return_total,
        (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL} AND x.branch_signed_at IS NOT NULL) branch_signed,
        (SELECT COALESCE(SUM(x.outbound_final),0) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}) outbound_total,
        (SELECT COALESCE(SUM(x.inbound_final),0) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}) inbound_total,
        (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status='LATE_BRANCH_PENDING') late_pending,
        (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status='ADMIN_CLOSED') admin_closed
        FROM daily_routes dr JOIN routes r ON r.id=dr.route_id LEFT JOIN drivers d ON d.id=dr.driver_id
        WHERE dr.service_date=? ORDER BY {route_code_order()}""",(dte,)).fetchall()]
    report=c.execute('SELECT * FROM daily_reports WHERE service_date=?',(dte,)).fetchone()
    current_day=today()
    locked=bool(report and report['status']=='LOCKED')
    amending=bool(report and report['status']=='AMENDING')
    draft_routes={}
    for draft in office_pending_quantity_drafts(c,service_date=dte):
        rid=draft['daily_route_id']; draft_routes[rid]=draft_routes.get(rid,0)+1
    for route_row in rows:
        route_row['office_quantity_drafts_pending']=draft_routes.get(route_row['id'],0)
        revisions=office_document_revisions(c,'DAILY_ROUTE',route_row['id'])
        route_row['review_revision']=revisions[0]['id'] if revisions else None
        reason=None
        if dte>current_day: reason='未來配送日尚不可簽核'
        elif locked: reason='該日日報已鎖定'
        elif route_row['secretary_signature'] is not None or route_row['secretary_signed_at'] is not None: reason='已有總館簽核紀錄'
        elif not route_row['total']: reason='本路線沒有配送資料'
        elif amending and not revisions: reason='此路線無待複核的公文更正'
        elif route_row['office_quantity_drafts_pending']: reason='尚有總館代提更正待分館重新簽名'
        elif route_row['document_corrections_pending']: reason='尚有分館數量更正待司機確認'
        elif route_row['status']!='DRIVER_SIGNED': reason='尚待司機完成路線簽名'
        elif route_row['missing_documents']: reason='尚有公文－總館送出數量未填'
        route_row['office_sign_block_reason']=reason
        route_row['can_office_sign']=reason is None
    revisions=office_document_revisions(c,'DAY',dte)
    day_pending=bool(c.execute(f"SELECT 1 FROM deliveries x WHERE x.service_date=? AND {PENDING_DOCUMENT_SQL}",(dte,)).fetchone())
    school_rows=school_confirmed_rows(c,dte,dte)
    school_pending=c.execute("SELECT COUNT(*) n FROM school_delivery_tasks WHERE service_date=? AND status='PENDING'",(dte,)).fetchone()['n']
    school_outbound=sum(t['quantity'] for t in school_rows if t['direction']=='SEND')
    school_inbound=sum(t['quantity'] for t in school_rows if t['direction']=='RECEIVE')
    c.close()
    # Route filtering is display-only: final approval always covers the entire day.
    active=[r for r in rows if r['total']>0]
    driver_signed=bool(active or school_rows) and all(r['status']=='DRIVER_SIGNED' and not r['document_corrections_pending'] for r in active)
    office_signed=driver_signed and all(r['secretary_signature'] for r in active)
    can_final_sign=bool(dte<=current_day and office_signed and not school_pending and not day_pending and not draft_routes and not locked and
                        not (report and any(report[k] is not None for k in ('secretary_signature','secretary_signed_at','locked_at'))))
    return {'service_date':dte,'today':current_day,'routes':[r for r in rows if not route or str(r['code'])==str(route)],
            'all_required_routes_signed':driver_signed,'all_required_routes_office_signed':bool(office_signed),
            'can_final_sign':can_final_sign,'school_pending':school_pending,'school_outbound':school_outbound,'school_inbound':school_inbound,'report':dict(report) if report else None,'review_revision':revisions[0]['id'] if revisions else None}

@app.get('/api/routes/{rid}/signed-summary')
def route_signed_summary(rid:int,req:Request):
    require_user(req,['ADMIN','SECRETARY']); c=db()
    dr=c.execute("""SELECT dr.id,dr.service_date,dr.status,dr.driver_signed_at,dr.driver_signature,dr.secretary_signature,dr.secretary_signed_at,dr.secretary_signature,dr.secretary_signed_at,r.code,r.name,d.name driver_name FROM daily_routes dr JOIN routes r ON r.id=dr.route_id LEFT JOIN drivers d ON d.id=dr.driver_id WHERE dr.id=?""",(rid,)).fetchone()
    if not dr: c.close(); raise HTTPException(404)
    rows=[dict(x) for x in c.execute(f"""SELECT x.id,x.branch_id,x.service_date,x.row_version,b.code branch_code,b.name branch_name,{REPORT_DOCUMENT_SQL} document_final,CASE WHEN {PENDING_DOCUMENT_SQL} THEN 1 ELSE 0 END document_corrections_pending,x.document_return_final,x.outbound_final,x.inbound_final,x.note_final,x.signer_name,x.correction_signer_name,x.branch_signed_at,x.receipt_at,x.corrected_at,x.branch_signature,x.correction_signature,x.status,x.admin_closed_at,x.admin_close_reason,CASE WHEN x.branch_signed_at IS NOT NULL AND EXISTS(SELECT 1 FROM audit_logs al WHERE al.entity_type='DELIVERY' AND al.entity_id=CAST(x.id AS TEXT) AND al.action='BRANCH_LATE_SIGN') THEN 1 ELSE 0 END late_signed FROM deliveries x JOIN branches b ON b.id=x.branch_id WHERE x.daily_route_id=? AND x.status<>'VOID' AND (x.service_date<'{today()}' OR {OPERATING_DELIVERY_SQL}) ORDER BY b.stop_order""",(rid,)).fetchall()]
    for row in rows:
        row['can_propose_office_quantity_draft']=can_propose_office_quantity_draft(c,row)
        row['office_quantity_draft']=bool(row['can_propose_office_quantity_draft'] and office_quantity_draft(c,row))
    totals={'document':sum((x['document_final'] or 0) for x in rows),'document_return':sum((x['document_return_final'] or 0) for x in rows),'outbound':sum((x['outbound_final'] or 0) for x in rows),'inbound':sum((x['inbound_final'] or 0) for x in rows)}
    signatures=route_driver_signatures(c,rid)
    c.close(); return {'route':dict(dr),'stops':rows,'totals':totals,'driver_signatures':signatures}


@app.post('/api/routes/{rid}/secretary-sign')
async def secretary_route_sign(rid:int,req:Request):
    u=require_user(req,['SECRETARY']); p=await req.json(); sig=p.get('signature','')
    if not isinstance(sig,str) or not sig.strip(): raise HTTPException(400,'總館簽名必填')
    c=db()
    try:
        lock_schedule_writes(c)
        dr=c.execute("SELECT * FROM daily_routes WHERE id=?",(rid,)).fetchone()
        if not dr: raise HTTPException(404)
        if dr['service_date']>today(): raise HTTPException(409,'未來配送日尚不可簽核')
        rep=c.execute('SELECT status FROM daily_reports WHERE service_date=?',(dr['service_date'],)).fetchone()
        if rep and rep['status']=='LOCKED':
            raise HTTPException(409,'該日日報已鎖定')
        if rep and rep['status']=='AMENDING' and not office_document_revisions(c,'DAILY_ROUTE',rid):
            raise HTTPException(409,'此路線無待複核的公文更正')
        if dr['secretary_signature'] is not None or dr['secretary_signed_at'] is not None:
            if dr['secretary_signature']==sig and dr['secretary_signed_at']:
                c.rollback()
                return {'ok':True,'already_signed':True,'signed_at':dr['secretary_signed_at']}
            raise HTTPException(409,'路線已有簽核紀錄，不可覆寫；更正須另行授權')
        if office_pending_quantity_drafts(c,route_id=rid):
            raise HTTPException(409,'尚有總館代提更正待分館重新簽名')
        if c.execute(f"SELECT 1 FROM deliveries x WHERE x.daily_route_id=? AND {PENDING_DOCUMENT_SQL}",(rid,)).fetchone():
            raise HTTPException(409,'尚有分館公文更正待司機確認')
        if dr['status']!='DRIVER_SIGNED': raise HTTPException(409,'需先完成司機路線簽名')
        validate_office_document_review(c,'DAILY_ROUTE',rid,p)
        missing=c.execute(f"SELECT COUNT(*) n FROM deliveries x WHERE daily_route_id=? AND status<>'VOID' AND {OPERATING_DELIVERY_SQL} AND document_final IS NULL",(rid,)).fetchone()['n']
        if missing: raise HTTPException(409,f'尚有 {missing} 站公文－總館送出數量未填，請由總館完成後再簽核')
        stamp=now()
        changed=c.execute("""UPDATE daily_routes SET secretary_signature=?,secretary_signed_at=?
            WHERE id=? AND status='DRIVER_SIGNED'
              AND secretary_signature IS NULL AND secretary_signed_at IS NULL
              AND NOT EXISTS(SELECT 1 FROM daily_reports WHERE service_date=? AND status='LOCKED')""",
            (sig,stamp,rid,dr['service_date']))
        if changed.rowcount!=1: raise HTTPException(409,'路線或日報狀態已變更，請重新整理')
        audit(c,'USER',u['id'],u['role'],'SECRETARY_ROUTE_SIGN','DAILY_ROUTE',rid,after={'signed_at':stamp,'review_revision':p.get('review_revision')})
        c.commit()
    except Exception:
        c.rollback(); raise
    finally: c.close()
    await publish({'type':'route.secretary_signed','id':rid})
    return {'ok':True,'signed_at':stamp}


@app.post('/api/secretary/final-sign')
async def final_sign(req:Request):
    u=require_user(req,['SECRETARY']);p=await req.json(); sig=p.get('signature','')
    if not isinstance(sig,str) or not sig.strip(): raise HTTPException(400,'總館簽名必填')
    c=db()
    try:
        lock_schedule_writes(c)
        day=p.get('service_date') or today()
        try: day=date.fromisoformat(day).isoformat()
        except (TypeError, ValueError): raise HTTPException(400,'日期格式錯誤')
        if day>today(): raise HTTPException(409,'未來配送日尚不可簽核')
        report=c.execute('SELECT * FROM daily_reports WHERE service_date=?',(day,)).fetchone()
        if report and (report['status']=='LOCKED' or any(report[k] is not None for k in ('secretary_signature','secretary_signed_at','locked_at'))):
            raise HTTPException(409,'日報已有簽核或鎖定紀錄，不可覆寫')
        active=c.execute(f"""SELECT dr.id,dr.status FROM daily_routes dr WHERE dr.service_date=? AND EXISTS(SELECT 1 FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL})""",(day,)).fetchall()
        if c.execute("SELECT 1 FROM school_delivery_tasks WHERE service_date=? AND status='PENDING'",(day,)).fetchone():
            raise HTTPException(409,'尚有獨立校園任務待司機確認或後台取消，一般路線簽名不受影響')
        if not active and not school_confirmed_rows(c,day,day): raise HTTPException(409,'所選日期沒有配送路線')
        if office_pending_quantity_drafts(c,service_date=day):
            raise HTTPException(409,'尚有總館代提更正待分館重新簽名')
        if c.execute(f"SELECT 1 FROM deliveries x WHERE x.service_date=? AND {PENDING_DOCUMENT_SQL}",(day,)).fetchone():
            raise HTTPException(409,'尚有分館公文更正待司機確認')
        if any(x['status']!='DRIVER_SIGNED' for x in active): raise HTTPException(409,'尚有配送路線未完成司機簽名')
        unsigned=c.execute(f"SELECT COUNT(*) n FROM daily_routes dr WHERE dr.service_date=? AND EXISTS(SELECT 1 FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}) AND dr.secretary_signature IS NULL",(day,)).fetchone()['n']
        if unsigned: raise HTTPException(409,f'尚有 {unsigned} 條路線未完成總館簽核')
        validate_office_document_review(c,'DAY',day,p)
        stamp=now()
        changed=c.execute("""INSERT INTO daily_reports(service_date,secretary_signature,secretary_signed_at,status,locked_at)
            VALUES(?,?,?,'LOCKED',?) ON CONFLICT(service_date) DO UPDATE SET
            secretary_signature=excluded.secretary_signature,secretary_signed_at=excluded.secretary_signed_at,
            status='LOCKED',locked_at=excluded.locked_at
            WHERE daily_reports.status<>'LOCKED' AND daily_reports.secretary_signature IS NULL
              AND daily_reports.secretary_signed_at IS NULL AND daily_reports.locked_at IS NULL""",(day,sig,stamp,stamp))
        if changed.rowcount!=1: raise HTTPException(409,'日報狀態已變更，不可覆寫')
        audit(c,'USER',u['id'],u['role'],'SECRETARY_FINAL_SIGN','DAY',day,after={'locked_at':stamp,'review_revision':p.get('review_revision')})
        c.commit()
    except Exception:
        c.rollback(); raise
    finally: c.close()
    await publish({'type':'report.locked'})
    return {'ok':True}

@app.get('/api/reports/monthly-route-summary')
def monthly_route_summary(req:Request, month:str|None=None):
    require_user(req,['ADMIN','SECRETARY'])
    m=(month or today()[:7]).strip()
    if not re.fullmatch(r'\d{4}-\d{2}',m): raise HTTPException(400,'月份格式錯誤')
    try:
        first=date.fromisoformat(m+'-01')
        nxt=(first.replace(day=28)+timedelta(days=4)).replace(day=1)
    except Exception:
        raise HTTPException(400,'月份格式錯誤')
    start=first.isoformat(); end=nxt.isoformat()
    c=db()
    rows=[dict(x) for x in c.execute(f'''SELECT x.service_date,r.code route_code,
        COALESCE(SUM({REPORT_DOCUMENT_SQL}),0) document_total,
        COALESCE(SUM(x.document_return_final),0) document_return_total,
        COALESCE(SUM(x.outbound_final),0) outbound_total,
        COALESCE(SUM(x.inbound_final),0) inbound_total,
        SUM(CASE WHEN x.status='LATE_BRANCH_PENDING' THEN 1 ELSE 0 END) late_pending,
        SUM(CASE WHEN {PENDING_DOCUMENT_SQL} THEN 1 ELSE 0 END) document_corrections_pending
        FROM deliveries x
        JOIN daily_routes dr ON dr.id=x.daily_route_id
        JOIN routes r ON r.id=dr.route_id
        WHERE x.service_date>=? AND x.service_date<? AND x.status<>'VOID' AND (x.service_date<'{today()}' OR {OPERATING_DELIVERY_SQL})
        GROUP BY x.service_date,r.code
        ORDER BY x.service_date,{route_code_order()}''',(start,end)).fetchall()]
    routes=[str(x['code']) for x in c.execute(f"SELECT code FROM routes WHERE active=1 ORDER BY {route_code_order('code')}").fetchall()]
    school_rows=school_confirmed_rows(c,start,(nxt-timedelta(days=1)).isoformat())
    c.close()
    by_date={}
    totals={r:{'document':0,'document_return':0,'outbound':0,'inbound':0} for r in routes}
    pending=0
    for x in rows:
        d=x['service_date']; r=str(x['route_code'])
        by_date.setdefault(d,{})[r]={'document_corrections_pending':int(x['document_corrections_pending']),'document':int(x['document_total'] or 0),'document_return':int(x['document_return_total'] or 0),'outbound':int(x['outbound_total'] or 0),'inbound':int(x['inbound_total'] or 0),'late_pending':int(x['late_pending'] or 0)}
        totals.setdefault(r,{'document':0,'document_return':0,'outbound':0,'inbound':0})
        totals[r]['document']+=int(x['document_total'] or 0); totals[r]['document_return']+=int(x['document_return_total'] or 0); totals[r]['outbound']+=int(x['outbound_total'] or 0); totals[r]['inbound']+=int(x['inbound_total'] or 0)
        pending+=int(x['late_pending'] or 0)
    for task in school_rows:
        d=task['service_date']; r=str(task['route_code'])
        if r not in routes: routes.append(r)
        field='outbound' if task['direction']=='SEND' else 'inbound'
        entry=by_date.setdefault(d,{}).setdefault(r,{'document':0,'document_return':0,'outbound':0,'inbound':0,'late_pending':0,'document_corrections_pending':0})
        entry[field]+=task['quantity']
        totals.setdefault(r,{'document':0,'document_return':0,'outbound':0,'inbound':0})[field]+=task['quantity']
    grand={'document':sum(v['document'] for v in totals.values()),'document_return':sum(v['document_return'] for v in totals.values()),'outbound':sum(v['outbound'] for v in totals.values()),'inbound':sum(v['inbound'] for v in totals.values())}
    return {'month':m,'routes':routes,'days':[{'date':d,'routes':by_date[d]} for d in sorted(by_date)],'totals':totals,'grand_total':grand,'late_pending':pending,
            'document_corrections_pending':sum(r['document_corrections_pending'] for r in rows)}

@app.get('/api/reports/monthly-boxes.xlsx')
def monthly_boxes_xlsx(req:Request, month:str|None=None):
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    report=monthly_route_summary(req,month)
    m=report['month']
    wb=Workbook()
    ws=wb.active
    ws.title='圖書箱數核銷'
    ws.merge_cells('A1:C1')
    ws['A1']=f'{m} 圖書巡迴運送箱數核銷報表'
    ws['A1'].font=Font(size=16,bold=True)
    ws['A1'].alignment=Alignment(horizontal='center')
    ws.append(['日期','圖書－倉庫送出（箱）','圖書－分館送出（箱）'])
    for day in report['days']:
        values=[day['routes'].get(r,{}) for r in report['routes']]
        ws.append([date.fromisoformat(day['date']),sum(v.get('outbound',0) for v in values),sum(v.get('inbound',0) for v in values)])
        ws.cell(ws.max_row,1).number_format='mm/dd'
    ws.append(['本月累積',sum(ws.cell(i,2).value for i in range(3,ws.max_row+1)),sum(ws.cell(i,3).value for i in range(3,ws.max_row+1))])
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment=Alignment(horizontal='center',vertical='center')
            cell.border=Border(bottom=Side(style='thin',color='DCE3EB'))
            if cell.row in (2,ws.max_row):
                cell.font=Font(bold=True,color='FFFFFF')
                cell.fill=PatternFill('solid',fgColor='29465B')
    ws.column_dimensions['A'].width=18
    ws.column_dimensions['B'].width=30
    ws.column_dimensions['C'].width=30
    ws.freeze_panes='B3'
    ws.print_title_rows='1:2'
    ws.print_options.horizontalCentered=True
    ws.sheet_properties.pageSetUpPr.fitToPage=True
    ws.page_setup.fitToWidth=1
    ws.page_setup.fitToHeight=1
    bio=io.BytesIO()
    wb.save(bio)
    return Response(bio.getvalue(),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':f'attachment; filename="{m}_book_boxes.xlsx"'})

@app.get('/api/reports/today.csv')
def report_csv(req:Request):
    require_user(req,['ADMIN','SECRETARY']);c=db();rows=c.execute(f'''SELECT r.code 路線,d.name 司機,b.name 分館,{REPORT_DOCUMENT_SQL} 公文送出,x.document_return_final 公文收回,x.outbound_final 圖書送出,x.inbound_final 圖書收回,x.note_final 備註,x.signer_name 簽收人,x.branch_signed_at 簽收時間,x.status 狀態 FROM deliveries x JOIN branches b ON b.id=x.branch_id JOIN daily_routes dr ON dr.id=x.daily_route_id JOIN routes r ON r.id=dr.route_id JOIN drivers d ON d.id=dr.driver_id WHERE x.service_date=? AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL} ORDER BY {route_code_order()},b.stop_order''',(today(),)).fetchall()
    rows=[dict(r) for r in rows]
    for t in school_confirmed_rows(c,today(),today()):
        rows.append({'路線':t['route_code'],'司機':t['driver_name'],'分館':t['branch_name'],'公文送出':0,'公文收回':0,'圖書送出':t['quantity'] if t['direction']=='SEND' else 0,'圖書收回':t['quantity'] if t['direction']=='RECEIVE' else 0,'備註':'校園：'+t['school_name'],'簽收人':None,'簽收時間':t['confirmed_at'],'狀態':'校園任務已確認'})
    c.close();bio=io.StringIO();w=csv.writer(bio);headers=list(rows[0]) if rows else [];w.writerow([QUANTITY_LABELS.get(h,h) for h in headers]);[w.writerow([r[h] for h in headers]) for r in rows];data='\ufeff'+bio.getvalue();return Response(data,media_type='text/csv',headers={'Content-Disposition':f'attachment; filename="{today()}_library_logistics.csv"'})
@app.get('/api/audit')
def audits(req:Request,limit:int=100):
    require_user(req,['ADMIN','SECRETARY']);c=db();rows=[dict(x) for x in c.execute('SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?',(min(limit,500),)).fetchall()];c.close();return rows


# ===== Expanded Admin / Secretary management =====
@app.post('/api/branches')
async def create_branch(req:Request):
    u=require_user(req,['ADMIN','SECRETARY']); p=await req.json(); c=db(); code=(p.get('code') or '').strip(); name=(p.get('name') or '').strip()
    if not code or not name: c.close(); raise HTTPException(400,'分館代碼與名稱必填')
    if c.execute('SELECT 1 FROM branches WHERE code=?',(code,)).fetchone(): c.close(); raise HTTPException(409,'分館代碼已存在')
    route_id=int(p.get('route_id') or 1); stop_order=int(p.get('stop_order') or 1); raw=secrets.token_urlsafe(24)
    c.execute('''INSERT INTO branches(code,name,route_id,stop_order,active,pin_hash,access_token_hash,qr_created_at,address,phone,contact_name,contact_info,delivery_weekdays,delivery_frequency) VALUES(?,?,?,?,1,?,?,?,?,?,?,?,?,?)''',(code,name,route_id,stop_order,hash_secret(p.get('pin') or '1234'),thash(raw),now(),p.get('address',''),p.get('phone',''),p.get('contact_name',''),p.get('contact_info',''),p.get('delivery_weekdays','1,2,3,4,5'),p.get('delivery_frequency','每週固定')))
    bid=c.execute('SELECT last_insert_rowid()').fetchone()[0]; audit(c,'USER',u['id'],u['role'],'CREATE_BRANCH','BRANCH',bid,after={'token':raw,'code':code,'name':name}); c.commit(); c.close(); return {'ok':True,'id':bid}

@app.get('/api/branches/{bid}/detail')
def branch_detail(req:Request,bid:int):
    require_user(req,['ADMIN','SECRETARY']); c=db(); b=c.execute('SELECT b.*,r.code route_code FROM branches b LEFT JOIN routes r ON r.id=b.route_id WHERE b.id=?',(bid,)).fetchone(); c.close()
    if not b: raise HTTPException(404)
    out=dict(b); out['pin_status']='已設定' if out.get('pin_hash') else '未設定'; out.pop('pin_hash',None); out.pop('access_token_hash',None); return out

@app.patch('/api/branches/{bid}')
async def update_branch(req:Request,bid:int):
    u=require_user(req,['ADMIN','SECRETARY']); p=await req.json(); c=db(); old=c.execute('SELECT * FROM branches WHERE id=?',(bid,)).fetchone()
    if not old: c.close(); raise HTTPException(404)
    fields=['code','name','route_id','stop_order','address','phone','contact_name','contact_info','delivery_weekdays','delivery_frequency']; vals={k:p[k] for k in fields if k in p}
    if vals: c.execute('UPDATE branches SET '+','.join(k+'=?' for k in vals)+' WHERE id=?',(*vals.values(),bid))
    audit(c,'USER',u['id'],u['role'],'UPDATE_BRANCH','BRANCH',bid,after=vals); c.commit(); c.close(); return {'ok':True}

@app.post('/api/branches/{bid}/deactivate')
async def deactivate_branch(req:Request,bid:int):
    u=require_user(req,['ADMIN','SECRETARY']); c=db(); c.execute('UPDATE branches SET active=0 WHERE id=?',(bid,)); audit(c,'USER',u['id'],u['role'],'DEACTIVATE_BRANCH','BRANCH',bid); c.commit(); c.close(); return {'ok':True}
@app.post('/api/branches/{bid}/activate')
async def activate_branch(req:Request,bid:int):
    u=require_user(req,['ADMIN','SECRETARY']); c=db(); c.execute('UPDATE branches SET active=1 WHERE id=?',(bid,)); audit(c,'USER',u['id'],u['role'],'ACTIVATE_BRANCH','BRANCH',bid); c.commit(); c.close(); return {'ok':True}

@app.delete('/api/branches/{bid}')
async def delete_branch(req:Request,bid:int):
    u=require_user(req,['ADMIN']); c=db(); b=c.execute('SELECT * FROM branches WHERE id=?',(bid,)).fetchone()
    if not b: c.close(); raise HTTPException(404,'找不到分館')
    used=c.execute('SELECT 1 FROM deliveries WHERE branch_id=? LIMIT 1',(bid,)).fetchone()
    if used or c.execute('SELECT 1 FROM school_delivery_tasks WHERE branch_id=? LIMIT 1',(bid,)).fetchone(): c.close(); raise HTTPException(409,'此分館已有配送歷史，為保留簽收紀錄不可永久刪除；請改用「停用」')
    c.execute('DELETE FROM branches WHERE id=?',(bid,)); audit(c,'USER',u['id'],u['role'],'DELETE_BRANCH','BRANCH',bid,after={'code':b['code'],'name':b['name']}); c.commit(); c.close(); return {'ok':True}

@app.get('/api/routes')
def list_routes(req:Request):
    require_user(req,['ADMIN','SECRETARY']); c=db(); rows=[dict(x) for x in c.execute('SELECT * FROM routes ORDER BY code').fetchall()]; c.close(); return rows
@app.post('/api/routes')
async def create_route(req:Request):
    u=require_user(req,['ADMIN']); p=await req.json(); c=db(); cur=c.execute('INSERT INTO routes(code,name,active) VALUES(?,?,1)',((p.get('code') or '').strip(),(p.get('name') or '').strip())); rid=cur.lastrowid; audit(c,'USER',u['id'],u['role'],'CREATE_ROUTE','ROUTE',rid); c.commit(); c.close(); return {'ok':True}
@app.patch('/api/routes/{rid}')
async def update_route(req:Request,rid:int):
    u=require_user(req,['ADMIN']); p=await req.json(); c=db(); vals={k:p[k] for k in ['code','name','active'] if k in p}
    if vals:c.execute('UPDATE routes SET '+','.join(k+'=?' for k in vals)+' WHERE id=?',(*vals.values(),rid))
    audit(c,'USER',u['id'],u['role'],'UPDATE_ROUTE','ROUTE',rid,after=vals); c.commit(); c.close(); return {'ok':True}

@app.post('/api/drivers')
async def create_driver(req:Request):
    u=require_user(req,['ADMIN']); p=await req.json(); name=(p.get('name') or '').strip()
    if not name: raise HTTPException(400,'司機姓名必填')
    c=db(); cur=c.execute('INSERT INTO drivers(name,active) VALUES(?,1)',(name,)); did=cur.lastrowid; audit(c,'USER',u['id'],u['role'],'CREATE_DRIVER','DRIVER',did); c.commit(); c.close(); return {'ok':True,'id':did}
@app.patch('/api/drivers/{did}')
async def update_driver(req:Request,did:int):
    u=require_user(req,['ADMIN'])
    p=await req.json()
    vals={k:p[k] for k in ['name','active'] if k in p}
    if 'active' in vals:
        active=vals['active']
        if type(active) not in (int,bool) or active not in (0,1):
            raise HTTPException(400,'司機啟用狀態錯誤')
        vals['active']=int(active)
    c=db()
    try:
        lock_driver_login(c,'driver:'+str(did))
        if vals:
            c.execute('UPDATE drivers SET '+','.join(k+'=?' for k in vals)+' WHERE id=?',(*vals.values(),did))
        if 'active' in vals and not vals['active']:
            c.execute('DELETE FROM driver_sessions WHERE driver_id=?',(did,))
        audit(c,'USER',u['id'],u['role'],'UPDATE_DRIVER','DRIVER',did,after=vals)
        c.commit()
    finally:
        c.close()
    return {'ok':True}

@app.delete('/api/drivers/{did}')
async def delete_driver(req:Request,did:int):
    u=require_user(req,['ADMIN']); c=db(); d=c.execute('SELECT * FROM drivers WHERE id=?',(did,)).fetchone()
    if not d: c.close(); raise HTTPException(404,'找不到司機')
    used=c.execute('''SELECT 1 FROM daily_routes WHERE driver_id=?
        UNION ALL SELECT 1 FROM route_handoffs WHERE from_driver_id=? OR to_driver_id=?
        UNION ALL SELECT 1 FROM delivery_driver_assignments WHERE driver_id=?
        UNION ALL SELECT 1 FROM route_segment_signatures WHERE driver_id=? LIMIT 1''',
        (did,did,did,did,did)).fetchone()
    login_history=c.execute('''SELECT 1 FROM driver_devices WHERE driver_id=?
        UNION ALL SELECT 1 FROM driver_activation_tokens WHERE driver_id=?
        UNION ALL SELECT 1 FROM driver_login_links WHERE driver_id=?
        UNION ALL SELECT 1 FROM driver_sessions WHERE driver_id=? LIMIT 1''',(did,did,did,did)).fetchone()
    if used or login_history or c.execute('SELECT 1 FROM school_delivery_tasks WHERE confirmed_driver_id=? LIMIT 1',(did,)).fetchone(): c.close(); raise HTTPException(409,'此司機已有配送或登入紀錄，請改用「停用」')
    c.execute('DELETE FROM drivers WHERE id=?',(did,)); audit(c,'USER',u['id'],u['role'],'DELETE_DRIVER','DRIVER',did,after={'name':d['name']}); c.commit(); c.close(); return {'ok':True}
@app.post('/api/drivers/{did}/pin')
async def reset_driver_pin(req:Request,did:int):
    u=require_user(req,['ADMIN'])
    p=await req.json()
    pin=p.get('pin','')
    if not isinstance(pin,str) or not re.fullmatch(r'[0-9]{4,12}',pin):
        raise HTTPException(400,'新 PIN 需為 4 至 12 位數字')
    encoded=await run_in_threadpool(hash_driver_pin,pin)
    c=db()
    try:
        lock_driver_login(c,'driver:'+str(did))
        if not c.execute('UPDATE drivers SET pin_hash=? WHERE id=?',(encoded,did)).rowcount:
            raise HTTPException(404,'找不到司機')
        c.execute('DELETE FROM driver_sessions WHERE driver_id=?',(did,))
        c.execute('DELETE FROM driver_login_limits WHERE scope_key=?',('driver:'+str(did),))
        audit(c,'USER',u['id'],u['role'],'RESET_DRIVER_PIN','DRIVER',did)
        c.commit()
    finally:
        c.close()
    weak=len(set(pin))==1 or pin in COMMON_DRIVER_PINS
    return {'ok':True,'weak_pin':weak}


@app.post('/api/drivers/{did}/login/unlock')
def unlock_driver_account(req:Request,did:int):
    user=require_user(req,['ADMIN'])
    c=db()
    try:
        key='driver:'+str(did)
        lock_driver_login(c,key)
        if not c.execute('SELECT 1 FROM drivers WHERE id=?',(did,)).fetchone():
            raise HTTPException(404,'找不到司機')
        cleared=c.execute('DELETE FROM driver_login_limits WHERE scope_key=?',(key,)).rowcount
        audit(c,'USER',user['id'],user['role'],'CLEAR_DRIVER_LOGIN_COOLDOWN','DRIVER',did,
              after={'cleared':bool(cleared)})
        c.commit()
    finally:
        c.close()
    return {'ok':True,'cleared':bool(cleared)}


@app.post('/api/drivers/{did}/sessions/revoke')
def revoke_driver_sessions(req:Request,did:int):
    u=require_user(req,['ADMIN'])
    c=db()
    try:
        lock_driver_login(c,'driver:'+str(did))
        if not c.execute('SELECT 1 FROM drivers WHERE id=?',(did,)).fetchone():
            raise HTTPException(404,'找不到司機')
        count=c.execute('DELETE FROM driver_sessions WHERE driver_id=?',(did,)).rowcount
        audit(c,'USER',u['id'],u['role'],'REVOKE_DRIVER_SESSIONS','DRIVER',did,after={'count':count})
        c.commit()
    finally:
        c.close()
    return {'ok':True,'revoked':count}


@app.get('/api/drivers/{did}/devices')
def driver_devices(req:Request,did:int):
    require_user(req,['ADMIN']); c=db(); rows=[dict(x) for x in c.execute('SELECT id,driver_id,activated_at,revoked_at,last_seen_at FROM driver_devices WHERE driver_id=? ORDER BY id DESC',(did,)).fetchall()]; c.close(); return rows
@app.post('/api/driver-devices/{device_id}/revoke')
async def revoke_device(req:Request,device_id:int):
    u=require_user(req,['ADMIN']); c=db(); c.execute('UPDATE driver_devices SET revoked_at=? WHERE id=?',(now(),device_id)); audit(c,'USER',u['id'],u['role'],'REVOKE_DRIVER_DEVICE','DRIVER_DEVICE',device_id); c.commit(); c.close(); return {'ok':True}

@app.get('/api/daily-routes')
def daily_route_list(req:Request, service_date:str|None=None):
    require_user(req,['ADMIN','SECRETARY']); d=service_date or today(); c=db()
    rows=[dict(x) for x in c.execute(f'''SELECT dr.id,dr.service_date,dr.status,
        r.id route_id,r.code,r.name,dv.id driver_id,dv.name driver_name,
        (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}) total,
        (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status='STOP_COMPLETED') completed
        FROM daily_routes dr
        JOIN routes r ON r.id=dr.route_id
        LEFT JOIN drivers dv ON dv.id=dr.driver_id
        WHERE dr.service_date=?
        ORDER BY {route_code_order()}''',(d,)).fetchall()]
    c.close(); return rows
@app.patch('/api/daily-routes/{drid}/driver')
async def assign_driver(req:Request,drid:int):
    u=require_user(req,['ADMIN'])
    p=await req.json()
    did=p.get('driver_id')
    if type(did) is not int:
        raise HTTPException(400,'請選擇司機')
    c=db()
    try:
        lock_schedule_writes(c)
        route=c.execute('SELECT * FROM daily_routes WHERE id=?',(drid,)).fetchone()
        if not route:
            raise HTTPException(404,'找不到路線')
        if not c.execute('SELECT 1 FROM drivers WHERE id=? AND active=1',(did,)).fetchone():
            raise HTTPException(400,'司機不存在或已停用')
        if route['driver_id']==did:
            return {'ok':True}
        if (route['secretary_signed_at'] or route['driver_signed_at']
            or is_report_locked(c,route['service_date'])
            or c.execute('SELECT 1 FROM route_handoffs WHERE daily_route_id=?',(drid,)).fetchone()
            or any(not dispatch_eligible(row) or row['status']=='WAITING_BRANCH'
                   or row['outbound_original'] is not None for row in dispatch_stops(c,drid))):
            raise HTTPException(409,'任務已有交接或已開始，請使用緊急調度')
        c.execute('UPDATE daily_routes SET driver_id=? WHERE id=?',(did,drid))
        c.execute('UPDATE deliveries SET row_version=row_version+1 WHERE daily_route_id=?',(drid,))
        audit(c,'USER',u['id'],u['role'],'ASSIGN_DAILY_DRIVER','DAILY_ROUTE',drid,
              before={'driver_id':route['driver_id']},after={'driver_id':did})
        c.commit()
    finally:
        c.close()
    await publish({'type':'route.updated','id':drid})
    return {'ok':True}


@app.get('/api/history/receipts')
def history_receipts(req:Request, service_date:str|None=None, route:str|None=None,
                     branch:str|None=None, status:str|None=None, start_date:str|None=None,
                     end_date:str|None=None, limit:int=300):
    require_user(req,['ADMIN','SECRETARY'])
    c=db()
    where=["x.status<>'VOID'"]
    params=[]
    if service_date:
        where.append("x.service_date=?"); params.append(service_date)
    else:
        if start_date:
            where.append("x.service_date>=?"); params.append(start_date)
        if end_date:
            where.append("x.service_date<=?"); params.append(end_date)
    if route:
        where.append("r.code=?"); params.append(str(route))
    if branch:
        where.append("(UPPER(b.code)=UPPER(?) OR b.name LIKE ?)")
        params.extend([branch,'%'+branch+'%'])
    if status:
        where.append("x.status=?"); params.append(status)
    limit=max(1,min(int(limit or 300),1000))
    rows=[dict(r) for r in c.execute(
        f"""SELECT x.id,x.service_date,r.code route_code,b.code branch_code,b.name branch_name,
                   COALESCE(ad.name,dv.name,'') driver_name,x.status,
                   x.document_final,x.document_return_final,x.outbound_final,x.inbound_final,
                   x.note_final,x.receipt_at,x.branch_signed_at,x.signer_name,
                   x.corrected_at,x.correction_signer_name,x.admin_closed_at,x.admin_close_reason,
                   dr.id daily_route_id,dr.driver_signed_at,dr.secretary_signed_at
            FROM deliveries x
            JOIN branches b ON b.id=x.branch_id
            JOIN daily_routes dr ON dr.id=x.daily_route_id
            JOIN routes r ON r.id=dr.route_id
            LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id
            LEFT JOIN drivers ad ON ad.id=dda.driver_id
            LEFT JOIN drivers dv ON dv.id=dr.driver_id
            WHERE {' AND '.join(where)}
            ORDER BY x.service_date DESC,{route_code_order()},b.stop_order
            LIMIT {limit}""",tuple(params)).fetchall()]
    c.close()
    return rows

@app.get('/api/history/receipts/{did}')
def history_receipt_detail(did:int, req:Request):
    require_user(req,['ADMIN','SECRETARY'])
    c=db()
    x=c.execute(
        """SELECT x.*,b.code branch_code,b.name branch_name,r.code route_code,r.name route_name,
                  COALESCE(ad.name,dv.name,'') driver_name,
                  dr.driver_signature,dr.driver_signed_at,dr.secretary_signature,dr.secretary_signed_at,
                  rep.secretary_signature final_secretary_signature,rep.secretary_signed_at final_secretary_signed_at,
                  rep.status report_status,rep.locked_at report_locked_at
           FROM deliveries x
           JOIN branches b ON b.id=x.branch_id
           JOIN daily_routes dr ON dr.id=x.daily_route_id
           JOIN routes r ON r.id=dr.route_id
           LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id
           LEFT JOIN drivers ad ON ad.id=dda.driver_id
           LEFT JOIN drivers dv ON dv.id=dr.driver_id
           LEFT JOIN daily_reports rep ON rep.service_date=x.service_date
           WHERE x.id=?""",(did,)).fetchone()
    if not x:
        c.close(); raise HTTPException(404,'找不到歷史配送資料')
    items=[dict(r) for r in c.execute(
        "SELECT item_type,item_name,quantity,updated_at FROM delivery_items WHERE delivery_id=? ORDER BY id",(did,)
    ).fetchall()]
    audits=[dict(r) for r in c.execute(
        """SELECT actor_type,actor_id,role,action,before_json,after_json,reason,created_at
           FROM audit_logs WHERE entity_type='DELIVERY' AND entity_id=? ORDER BY id ASC""",(str(did),)
    ).fetchall()]
    office=[dict(row) for row in c.execute('''SELECT action,actor_id,role,entity_type,entity_id,
        before_json,after_json,created_at FROM audit_logs WHERE
        ((entity_type='DAILY_ROUTE' AND entity_id=?) OR (entity_type='DAY' AND entity_id=?))
        AND action IN ('OFFICE_DOCUMENT_REVIEW_INVALIDATED','SECRETARY_ROUTE_SIGN','SECRETARY_FINAL_SIGN')
        ORDER BY id''',(str(x['daily_route_id']),x['service_date'])).fetchall()]
    delivery=dict(x)
    delivery['can_propose_office_quantity_draft']=can_propose_office_quantity_draft(c,x)
    delivery['office_quantity_draft']=office_quantity_draft(c,x) if delivery['can_propose_office_quantity_draft'] else None
    proposal=pending_document_correction(c,x)
    if proposal:
        delivery['document_corrections_pending']=True
    c.close()
    return {'delivery':delivery,'items':items,'audit':audits,'office_audit':office}

@app.get('/api/history/routes')
def history_routes(req:Request, service_date:str, route:str|None=None):
    require_user(req,['ADMIN','SECRETARY'])
    try: date.fromisoformat(service_date)
    except Exception: raise HTTPException(400,'日期格式錯誤')
    c=db()
    params=[service_date]
    rsql=''
    if route:
        rsql=' AND r.code=?'; params.append(str(route))
    rows=[dict(r) for r in c.execute(
        f"""SELECT dr.id,dr.service_date,r.code,r.name,d.name driver_name,dr.status,
                   dr.driver_signed_at,dr.secretary_signed_at,
                   (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID') total,
                   (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status IN ('STOP_COMPLETED','LATE_BRANCH_PENDING','ADMIN_CLOSED')) completed,
                   (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.branch_signed_at IS NOT NULL AND x.status<>'VOID') branch_signed,
                   (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status='LATE_BRANCH_PENDING') late_pending,
                   (SELECT COUNT(*) FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status='ADMIN_CLOSED') admin_closed
            FROM daily_routes dr
            JOIN routes r ON r.id=dr.route_id
            LEFT JOIN drivers d ON d.id=dr.driver_id
            WHERE dr.service_date=? {rsql}
            ORDER BY {route_code_order()}""",tuple(params)).fetchall()]
    c.close()
    return rows

@app.get('/api/deliveries/all')
def all_deliveries(req:Request, service_date:str|None=None):
    require_user(req,['ADMIN','SECRETARY']); d=service_date or today(); c=db();
    if d==today(): activate_today_prefills(c)
    rows=[dict(x) for x in c.execute(f'''SELECT x.*,CASE WHEN {PENDING_DOCUMENT_SQL} THEN 1 ELSE 0 END document_corrections_pending,b.code branch_code,b.name branch_name,r.code route_code,d.name driver_name,CASE WHEN co.id IS NULL THEN 0 ELSE 1 END has_correction,co.driver_note correction_driver_note,co.status correction_status FROM deliveries x JOIN branches b ON b.id=x.branch_id JOIN daily_routes dr ON dr.id=x.daily_route_id JOIN routes r ON r.id=dr.route_id JOIN drivers d ON d.id=dr.driver_id LEFT JOIN corrections co ON co.delivery_id=x.id WHERE x.service_date=? AND (x.service_date<'{today()}' OR {OPERATING_DELIVERY_SQL}) ORDER BY r.code,b.stop_order''',(d,)).fetchall()]; c.close(); return rows
@app.get('/api/corrections')
def correction_list(req:Request):
    require_user(req,['ADMIN','SECRETARY']); c=db(); rows=[dict(x) for x in c.execute('''SELECT co.*,b.name branch_name,r.code route_code,d.name driver_name,x.document_final,x.document_return_final,x.outbound_final,x.inbound_final,x.note_final,x.correction_reason,x.correction_signer_name,x.corrected_at FROM corrections co JOIN deliveries x ON x.id=co.delivery_id JOIN branches b ON b.id=x.branch_id JOIN daily_routes dr ON dr.id=x.daily_route_id JOIN routes r ON r.id=dr.route_id JOIN drivers d ON d.id=co.requested_by_driver_id ORDER BY co.id DESC''').fetchall()]; c.close(); return rows

def report_rows(c,start_date,end_date):
    rows=[dict(x) for x in c.execute(f"""SELECT x.service_date 日期,r.code 路線,COALESCE(ad.name,dv.name,'') 實際配送司機,b.code 分館代碼,b.name 分館,{REPORT_DOCUMENT_SQL} 公文送出,x.document_return_final 公文收回,x.outbound_final 圖書送出,x.inbound_final 圖書收回,COALESCE(x.note_final,'') 備註,COALESCE(x.correction_signer_name,x.signer_name,'') 簽收人,COALESCE(x.corrected_at,x.branch_signed_at,'') 簽收時間,CASE WHEN EXISTS(SELECT 1 FROM corrections co2 WHERE co2.delivery_id=x.id) OR EXISTS({BRANCH_DOCUMENT_EVENTS}) THEN '是' ELSE '否' END 是否更正,COALESCE((SELECT al.reason FROM audit_logs al WHERE al.entity_type='DELIVERY'
        AND al.entity_id=CAST(x.id AS TEXT) AND al.action='BRANCH_DOCUMENT_PROPOSED'
        ORDER BY al.id DESC LIMIT 1),x.correction_reason,'') 更正原因,CASE WHEN {PENDING_DOCUMENT_SQL} THEN '數量更正待確認' WHEN x.branch_signed_at IS NOT NULL AND EXISTS(SELECT 1 FROM audit_logs al WHERE al.entity_type='DELIVERY' AND al.entity_id=CAST(x.id AS TEXT) AND al.action='BRANCH_LATE_SIGN') THEN '補簽完成' WHEN x.status='LATE_BRANCH_PENDING' THEN '待補簽' WHEN x.branch_signed_at IS NOT NULL THEN '已簽收' ELSE '未簽收' END 分館簽收狀態 FROM deliveries x JOIN branches b ON b.id=x.branch_id JOIN daily_routes dr ON dr.id=x.daily_route_id JOIN routes r ON r.id=dr.route_id LEFT JOIN delivery_driver_assignments dda ON dda.delivery_id=x.id LEFT JOIN drivers ad ON ad.id=dda.driver_id LEFT JOIN drivers dv ON dv.id=dr.driver_id WHERE x.service_date BETWEEN ? AND ? AND x.status<>'VOID' AND (x.service_date<'{today()}' OR {OPERATING_DELIVERY_SQL}) ORDER BY x.service_date,{route_code_order()},b.stop_order""",(start_date,end_date)).fetchall()]
    for t in school_confirmed_rows(c,start_date,end_date):
        rows.append({'日期':t['service_date'],'路線':t['route_code'],'實際配送司機':t['driver_name'] or '',
            '分館代碼':t['branch_code'],'分館':t['branch_name']+'（校園）','公文送出':0,'公文收回':0,
            '圖書送出':t['quantity'] if t['direction']=='SEND' else 0,'圖書收回':t['quantity'] if t['direction']=='RECEIVE' else 0,
            '備註':('校園送書：' if t['direction']=='SEND' else '校園收書：')+t['school_name'],'簽收人':t['driver_name'] or '',
            '簽收時間':t['confirmed_at'],'是否更正':'否','更正原因':'','分館簽收狀態':'校園司機已確認'})
    for r in rows: r['簽收時間']=report_time(r.get('簽收時間'))
    return rows

def decode_data_url(v):
    if not v or ',' not in v: return None
    try: return base64.b64decode(v.split(',',1)[1])
    except: return None

def official_daily_payload(c,d):
    rep=c.execute('SELECT * FROM daily_reports WHERE service_date=?',(d,)).fetchone()
    routes=[dict(x) for x in c.execute(f"""SELECT dr.id,r.code,dv.name driver_name,dr.driver_signature,dr.driver_signed_at FROM daily_routes dr JOIN routes r ON r.id=dr.route_id LEFT JOIN drivers dv ON dv.id=dr.driver_id WHERE dr.service_date=? AND EXISTS(SELECT 1 FROM deliveries x WHERE x.daily_route_id=dr.id AND x.status<>'VOID' AND (x.service_date<'{today()}' OR {OPERATING_DELIVERY_SQL})) ORDER BY {route_code_order()}""",(d,)).fetchall()]
    for r in routes:
        r['stops']=[dict(x) for x in c.execute(f"""SELECT b.code branch_code,b.name branch_name,{REPORT_DOCUMENT_SQL} document_final,CASE WHEN {PENDING_DOCUMENT_SQL} THEN 1 ELSE 0 END document_corrections_pending,x.document_return_final,x.outbound_final,x.inbound_final,x.note_final,x.signer_name,x.correction_signer_name,x.branch_signed_at,x.receipt_at,x.corrected_at,x.branch_signature,x.correction_signature,x.status,x.admin_closed_at,x.admin_close_reason,CASE WHEN x.branch_signed_at IS NOT NULL AND EXISTS(SELECT 1 FROM audit_logs al WHERE al.entity_type='DELIVERY' AND al.entity_id=CAST(x.id AS TEXT) AND al.action='BRANCH_LATE_SIGN') THEN 1 ELSE 0 END late_signed FROM deliveries x JOIN branches b ON b.id=x.branch_id WHERE x.daily_route_id=? AND x.status<>'VOID' AND (x.service_date<'{today()}' OR {OPERATING_DELIVERY_SQL}) ORDER BY b.stop_order""",(r['id'],)).fetchall()]
        r['totals']={'document':sum((x['document_final'] or 0) for x in r['stops']),'document_return':sum((x['document_return_final'] or 0) for x in r['stops']),'outbound':sum((x['outbound_final'] or 0) for x in r['stops']),'inbound':sum((x['inbound_final'] or 0) for x in r['stops'])}
    for t in school_confirmed_rows(c,d,d):
        r=next((r for r in routes if r['code']==t['route_code']),None)
        if r is None:
            r={'id':None,'code':t['route_code'],'driver_name':t['driver_name'],'driver_signature':None,'driver_signed_at':None,'stops':[],
               'totals':{'document':0,'document_return':0,'outbound':0,'inbound':0}}
            routes.append(r)
        field='outbound' if t['direction']=='SEND' else 'inbound'
        r['totals'][field]+=t['quantity']
        r['stops'].append({'branch_code':t['branch_code'],'branch_name':t['branch_name']+'（校園：'+t['school_name']+'）',
            'document_final':0,'document_return_final':0,'outbound_final':t['quantity'] if field=='outbound' else 0,
            'inbound_final':t['quantity'] if field=='inbound' else 0,'signer_name':t['driver_name'],'correction_signer_name':None,
            'branch_signed_at':t['confirmed_at'],'corrected_at':None,'note_final':'校園任務・司機確認','status':'SCHOOL_CONFIRMED',
            'branch_signature':None,'correction_signature':None})
    grand={'document':sum(r['totals']['document'] for r in routes),'document_return':sum(r['totals']['document_return'] for r in routes),'outbound':sum(r['totals']['outbound'] for r in routes),'inbound':sum(r['totals']['inbound'] for r in routes)}
    return {'report':dict(rep) if rep else None,'routes':routes,'grand':grand}

def assert_official_locked(c,d):
    r=c.execute("SELECT status FROM daily_reports WHERE service_date=?",(d,)).fetchone()
    if not r or r['status']!='LOCKED': raise HTTPException(409,'正式日報需完成總館最終簽名並鎖定後才能下載')

def xlsx_bytes(rows,title):
    wb=Workbook(); ws=wb.active; ws.title='配送報表'; ws.append([title])
    if rows:
        headers=list(rows[0].keys()); ws.append([QUANTITY_LABELS.get(h,h) for h in headers])
        for r in rows: ws.append([r[h] for h in headers])
        ws.freeze_panes='A3'
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width=min(max(12,max(len(str(c.value or '')) for c in col)+2),30)
    bio=io.BytesIO(); wb.save(bio); return bio.getvalue()

def official_xlsx(payload,d):
    wb=Workbook(); ws=wb.active; ws.title='今日路線總表'
    ws.append([f'{d} 圖書物流配送暨電子簽收日報'+('（尚未完成總館簽核）' if (payload['report'] or {}).get('status')!='LOCKED' else '')]); ws.append(['路線','司機','分館','公文－總館送出','公文－分館送出','圖書－倉庫送出','圖書－分館送出','簽收人','簽收時間','備註'])
    row=3
    for r in payload['routes']:
        for x in r['stops']:
            ws.append([r['code'],r['driver_name'],x['branch_name'],x['document_final'] or 0,x['document_return_final'] or 0,x['outbound_final'] or 0,x['inbound_final'] or 0,x['correction_signer_name'] or x['signer_name'] or '',x['corrected_at'] or x['branch_signed_at'] or '',x['note_final'] or '']); row+=1
        ws.append([f"{r['code']}線合計",r['driver_name'],'',r['totals']['document'],r['totals']['document_return'],r['totals']['outbound'],r['totals']['inbound'],'','','']); row+=1
    ws.append(['全部總計','','',payload['grand']['document'],payload['grand']['document_return'],payload['grand']['outbound'],payload['grand']['inbound'],'','','']); row+=2
    ws.append(['司機簽名']); row+=1
    for r in payload['routes']:
        ws.append([f"{r['code']}線 {r['driver_name'] or ''}",r['driver_signed_at'] or ''])
        data=decode_data_url(r.get('driver_signature'))
        if data:
            try:
                img=XLImage(io.BytesIO(data)); img.width=180; img.height=55; ws.add_image(img,f'C{row}')
            except: pass
        row+=4
    rep=payload['report'] or {}; ws.append(['總館最終簽名',rep.get('secretary_signed_at') or ''])
    data=decode_data_url(rep.get('secretary_signature'))
    if data:
        try:
            img=XLImage(io.BytesIO(data)); img.width=200; img.height=65; ws.add_image(img,f'C{row}')
        except: pass
    for col,w in {'A':16,'B':16,'C':22,'D':22,'E':22,'F':22,'G':22,'H':16,'I':22,'J':24}.items(): ws.column_dimensions[col].width=w
    bio=io.BytesIO(); wb.save(bio); return bio.getvalue()


def register_pdf_zh_font():
    # Prefer an embedded Traditional-Chinese TrueType font so downloaded PDFs render
    # correctly in Safari/Preview/Chrome instead of relying on viewer CID substitution.
    candidates=[
        '/usr/share/fonts/truetype/arphic/uming.ttc',
        '/usr/share/fonts/truetype/arphic-bkai00mp/bkai00mp.ttf',
    ]
    for fp in candidates:
        if os.path.exists(fp):
            try:
                pdfmetrics.registerFont(TTFont('ReportZH',fp,subfontIndex=0))
                return 'ReportZH'
            except Exception:
                pass
    pdfmetrics.registerFont(UnicodeCIDFont('MSung-Light'))
    return 'MSung-Light'

def pdf_bytes(rows,title):
    bio=io.BytesIO(); zh=register_pdf_zh_font(); cv=canvas.Canvas(bio,pagesize=(842,595)); cv.setFont(zh,16); cv.drawString(30,565,title); y=540; cv.setFont(zh,7.3)
    for r in rows:
        line=f"{r['日期']}  {r['路線']}線  {r['分館代碼']} {r['分館']}  公文－總館送出:{r['公文送出'] if r['公文送出'] is not None else ('待確認' if r['分館簽收狀態']=='數量更正待確認' else 0)}  公文－分館送出:{r['公文收回'] or 0}  圖書－倉庫送出:{r['圖書送出'] or 0}  圖書－分館送出:{r['圖書收回'] or 0}  簽收:{r['簽收人'] or '—'}  更正:{r['是否更正']}"; cv.drawString(25,y,line[:150]); y-=12
        extra=f"備註:{r['備註'] or '—'}  簽收時間:{r['簽收時間'] or '—'}  更正原因:{r['更正原因'] or '—'}"; cv.drawString(40,y,extra[:160]); y-=14
        if y<30: cv.showPage(); cv.setFont(zh,7.3); y=565
    cv.save(); return bio.getvalue()

def official_pdf(payload,d):
    bio=io.BytesIO(); zh=register_pdf_zh_font(); cv=canvas.Canvas(bio,pagesize=(842,595))
    cv.setFont(zh,16); cv.drawString(30,565,f'{d} 圖書物流配送暨電子簽收日報'+('（尚未完成總館簽核）' if (payload['report'] or {}).get('status')!='LOCKED' else '')); y=538
    for r in payload['routes']:
        if y<110: cv.showPage(); y=565
        cv.setFont(zh,12); cv.drawString(30,y,f"{r['code']}線｜司機 {r['driver_name'] or '—'}"); y-=18; cv.setFont(zh,8)
        for x in r['stops']:
            cv.drawString(42,y,f"{x['branch_name']}  公文－總館送出 {x['document_final'] or 0}｜公文－分館送出 {x['document_return_final'] or 0}｜圖書－倉庫送出 {x['outbound_final'] or 0}｜圖書－分館送出 {x['inbound_final'] or 0}｜簽收 {x['correction_signer_name'] or x['signer_name'] or '—'}"); y-=13
            if y<90: cv.showPage(); cv.setFont(zh,8); y=565
        cv.setFont(zh,9); cv.drawString(42,y,f"路線合計：公文－總館送出 {r['totals']['document']}｜公文－分館送出 {r['totals']['document_return']}｜圖書－倉庫送出 {r['totals']['outbound']}｜圖書－分館送出 {r['totals']['inbound']}"); y-=16
        data=decode_data_url(r.get('driver_signature'))
        if data:
            try:
                cv.drawImage(ImageReader(io.BytesIO(data)),42,y-45,width=150,height=42,mask='auto'); cv.drawString(200,y-22,f"司機簽名 {r['driver_signed_at'] or ''}"); y-=55
            except: pass
    if y<110: cv.showPage(); y=565
    cv.setFont(zh,11); cv.drawString(30,y,f"全部總計：公文－總館送出 {payload['grand']['document']}｜公文－分館送出 {payload['grand']['document_return']}｜圖書－倉庫送出 {payload['grand']['outbound']}｜圖書－分館送出 {payload['grand']['inbound']}"); y-=22
    rep=payload['report'] or {}; data=decode_data_url(rep.get('secretary_signature'))
    if data:
        try: cv.drawImage(ImageReader(io.BytesIO(data)),30,y-55,width=180,height=50,mask='auto')
        except: pass
    cv.setFont(zh,9); cv.drawString(225,y-28,f"總館最終簽名 {rep.get('secretary_signed_at') or ''}")
    cv.save(); return bio.getvalue()

def download_daily_report(req, service_date, official, file_format):
    require_user(req,['ADMIN','SECRETARY'])
    day=service_date or today()
    try:
        day=date.fromisoformat(day).isoformat()
    except ValueError:
        raise HTTPException(400,'日期格式錯誤')
    c=db()
    try:
        if official:
            # Capture the lock status and quantities together with respect to amendments.
            lock_schedule_writes(c)
            payload=official_daily_payload(c,day)
        else:
            rows=report_rows(c,day,day)
    finally:
        c.close()
    title=f'{day} 圖書物流配送日報'
    if file_format=='xlsx':
        content=official_xlsx(payload,day) if official else xlsx_bytes(rows,title)
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    else:
        content=official_pdf(payload,day) if official else pdf_bytes(rows,title)
        media_type='application/pdf'
    suffix='official_daily' if official else 'daily'
    return Response(content,media_type=media_type,headers={
        'Content-Disposition':f'attachment; filename="{day}_{suffix}.{file_format}"'})


@app.get('/api/reports/daily.xlsx')
def daily_xlsx(req:Request,service_date:str|None=None,official:bool=False):
    return download_daily_report(req,service_date,official,'xlsx')


@app.get('/api/reports/daily.pdf')
def daily_pdf(req:Request,service_date:str|None=None,official:bool=False):
    return download_daily_report(req,service_date,official,'pdf')


def month_range(m):
    start=m+'-01'; y=int(m[:4]); mo=int(m[5:7]); nxt=f'{y+1}-01-01' if mo==12 else f'{y}-{mo+1:02d}-01'; end=(datetime.fromisoformat(nxt)-timedelta(days=1)).date().isoformat(); return start,end
@app.get('/api/reports/monthly.xlsx')
def monthly_xlsx(req:Request,month:str|None=None):
    require_user(req,['ADMIN','SECRETARY']); m=month or today()[:7]; a,b=month_range(m); c=db(); rows=report_rows(c,a,b); c.close(); return Response(xlsx_bytes(rows,f'{m} 圖書物流配送月報'),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':f'attachment; filename="{m}_monthly.xlsx"'})
@app.get('/api/reports/monthly.pdf')
def monthly_pdf(req:Request,month:str|None=None):
    require_user(req,['ADMIN','SECRETARY']); m=month or today()[:7]; a,b=month_range(m); c=db(); rows=report_rows(c,a,b); c.close(); return Response(pdf_bytes(rows,f'{m} 圖書物流配送月報'),media_type='application/pdf',headers={'Content-Disposition':f'attachment; filename="{m}_monthly.pdf"'})

@app.get('/api/email/settings')
def email_settings(req:Request):
    require_user(req,['ADMIN'])
    return email_provider_config()

@app.get('/api/email/health')
def email_health(req:Request):
    require_user(req,['ADMIN','SECRETARY'])
    cfg=email_provider_config()
    return {'provider':'gmail_api','configured':cfg['configured'],'oauth_configured':cfg['oauth_configured'],'sender':cfg['from'],'gmail_user':cfg['user']}

@app.post('/api/email/test')
async def email_test(req:Request):
    u=require_user(req,['ADMIN']); p=await req.json(); to=(p.get('email') or '').strip()
    if '@' not in to: raise HTTPException(400,'請輸入測試收件信箱')
    cfg=gmail_config(); subject='圖書物流系統 Gmail API 測試'; body='Google Workspace Gmail API 已成功寄送測試郵件。\\n\\n寄件者：'+cfg['from_address']
    c=db(); lid=email_log_create(c,'test',subject,[to],[],[],cfg['from_address'],f"{u['role']}:{u['id']}",period=today()); c.commit(); c.close()
    result=await asyncio.to_thread(gmail_send_email,[to],subject,body,None,[],[],None,'test:'+str(lid))
    c=db(); email_log_finish(c,lid,result); audit(c,'USER',u['id'],u['role'],'SEND_TEST_EMAIL','EMAIL_LOG',lid,after={'provider':'gmail_api','success':result['success']}); c.commit(); c.close()
    if result['success']:
        return {'ok':True,'success':True,'provider':'gmail_api','message_id':result['message_id'],'message':'測試郵件已成功寄送。'}
    return {'ok':False,'success':False,'provider':'gmail_api','message_id':None,'error':result['error'],'message':'測試郵件寄送失敗：'+result['error']}

@app.get('/api/email/recipients')
def recipients(req:Request):
    require_user(req,['ADMIN','SECRETARY']); c=db(); rows=[dict(x) for x in c.execute('SELECT * FROM email_recipients ORDER BY id').fetchall()]; c.close(); return rows
@app.post('/api/email/recipients')
async def add_recipient(req:Request):
    u=require_user(req,['ADMIN']); p=await req.json(); email=(p.get('email') or '').strip(); typ=(p.get('recipient_type') or 'TO').upper()
    if '@' not in email: raise HTTPException(400,'Email格式錯誤')
    if typ not in ('TO','CC','BCC'): raise HTTPException(400,'收件類型錯誤')
    c=db(); cur=c.execute('INSERT INTO email_recipients(email,recipient_type,active,created_at) VALUES(?,?,1,?)',(email,typ,now())); rid=cur.lastrowid; audit(c,'USER',u['id'],u['role'],'ADD_EMAIL_RECIPIENT','EMAIL_RECIPIENT',rid,after={'recipient_type':typ,'email':email}); c.commit(); c.close(); return {'ok':True}
@app.post('/api/email/recipients/{rid}/toggle')
async def toggle_recipient(req:Request,rid:int):
    u=require_user(req,['ADMIN']); c=db(); c.execute('UPDATE email_recipients SET active=CASE active WHEN 1 THEN 0 ELSE 1 END WHERE id=?',(rid,)); audit(c,'USER',u['id'],u['role'],'TOGGLE_EMAIL_RECIPIENT','EMAIL_RECIPIENT',rid); c.commit(); c.close(); return {'ok':True}
@app.delete('/api/email/recipients/{rid}')
def delete_recipient(req:Request,rid:int):
    u=require_user(req,['ADMIN']); c=db(); c.execute('DELETE FROM email_recipients WHERE id=?',(rid,)); audit(c,'USER',u['id'],u['role'],'DELETE_EMAIL_RECIPIENT','EMAIL_RECIPIENT',rid); c.commit(); c.close(); return {'ok':True}
@app.get('/api/email/logs')
def email_logs(req:Request):
    require_user(req,['ADMIN','SECRETARY']); c=db(); rows=[dict(x) for x in c.execute('SELECT * FROM email_logs ORDER BY id DESC LIMIT 100').fetchall()]; c.close()
    for r in rows:
        r['to']=r.get('to_addresses') or ''
        r['cc']=r.get('cc_addresses') or ''
        r['bcc']=r.get('bcc_addresses') or ''
    return rows

def build_report_email(report_type,period):
    c=db()
    if report_type=='MONTHLY':
        a,b=month_range(period[:7]); rows=report_rows(c,a,b); c.close(); title=f'{period[:7]} 圖書物流配送月報'; x=xlsx_bytes(rows,title); p=pdf_bytes(rows,title); base=period[:7]+'_monthly'
    else:
        d=period[:10]; rows=report_rows(c,d,d); c.close(); title=f'{d} 圖書物流配送日報'; x=xlsx_bytes(rows,title); p=pdf_bytes(rows,title); base=d+'_daily'
    return title,[(base+'.xlsx',x,'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),(base+'.pdf',p,'application/pdf')]

def _email_recipient_groups(rec):
    to=[x['email'] for x in rec if x['recipient_type']=='TO']
    cc=[x['email'] for x in rec if x['recipient_type']=='CC']
    bcc=[x['email'] for x in rec if x['recipient_type']=='BCC']
    if not to:
        if cc: to=[cc.pop(0)]
        elif bcc: to=[bcc.pop(0)]
    return to,cc,bcc

@app.post('/api/email/send-report')
async def send_report(req:Request):
    u=require_user(req,['ADMIN','SECRETARY']); p=await req.json(); period=p.get('period') or today(); typ=(p.get('report_type') or 'DAILY').upper()
    c=db(); rec=[dict(x) for x in c.execute('SELECT email,recipient_type FROM email_recipients WHERE active=1 ORDER BY id').fetchall()]
    if not rec: c.close(); raise HTTPException(409,'尚未設定Email收件人')
    to,cc,bcc=_email_recipient_groups(rec); cfg=gmail_config(); email_type='monthly_report' if typ=='MONTHLY' else 'daily_report'
    identifier=email_delivery_identifier(email_type,period,to,cc,bcc)
    old=c.execute("SELECT id,message_id FROM email_logs WHERE delivery_identifier=? AND lower(status)='sent' ORDER BY id DESC LIMIT 1",(identifier,)).fetchone()
    if old:
        c.close(); return {'ok':True,'status':'SENT','provider':'gmail_api','message_id':old['message_id'],'recipients':[x['email'] for x in rec],'duplicate_skipped':True}
    title,atts=build_report_email(typ,period); body=f'附件為 {period} 圖書物流報表。\\n\\n寄件者：{cfg["from_address"]}'
    lid=email_log_create(c,email_type,title,to,cc,bcc,cfg['from_address'],f"{u['role']}:{u['id']}",period,identifier); c.commit(); c.close()
    result=await asyncio.to_thread(gmail_send_email,to,title,body,None,cc,bcc,atts,identifier)
    c=db(); email_log_finish(c,lid,result); audit(c,'USER',u['id'],u['role'],'SEND_REPORT_EMAIL','EMAIL_LOG',lid,after={'provider':'gmail_api','success':result['success'],'recipients':[x['email'] for x in rec]}); c.commit(); c.close()
    if result['success']:
        return {'ok':True,'status':'SENT','provider':'gmail_api','message_id':result['message_id'],'recipients':[x['email'] for x in rec]}
    return {'ok':False,'status':'FAILED','provider':'gmail_api','message_id':None,'error':result['error'],'recipients':[x['email'] for x in rec]}

@app.post('/api/email/logs/{lid}/resend')
async def resend_email(req:Request,lid:int):
    u=require_user(req,['ADMIN','SECRETARY']); c=db(); old=c.execute('SELECT * FROM email_logs WHERE id=?',(lid,)).fetchone(); c.close()
    if not old: raise HTTPException(404)
    old=dict(old)
    to=[x.strip() for x in (old['to_addresses'] or '').split(',') if x.strip()] if old.get('to_addresses') else []
    cc=[x.strip() for x in (old['cc_addresses'] or '').split(',') if x.strip()] if old.get('cc_addresses') else []
    bcc=[x.strip() for x in (old['bcc_addresses'] or '').split(',') if x.strip()] if old.get('bcc_addresses') else []
    if not (to or cc or bcc):
        legacy=[x.strip() for x in (old['recipients'] or '').split(',') if x.strip()]
        if legacy: to=[legacy[0]]; cc=legacy[1:]
    if not (to or cc or bcc): raise HTTPException(409,'原寄送紀錄沒有收件人')
    title,atts=build_report_email(old['report_type'],old['period']); cfg=gmail_config(); body=f'重新寄送：附件為 {old["period"]} 圖書物流報表。'
    identifier=(old['delivery_identifier'] or email_delivery_identifier('resend',old['period'],to,cc,bcc))+':resend:'+str(lid)+':'+now()
    c=db(); new_lid=email_log_create(c,'resend_'+str(old.get('email_type') or old['report_type']).lower(),title,to,cc,bcc,cfg['from_address'],f"{u['role']}:{u['id']}",old['period'],identifier); c.commit(); c.close()
    result=await asyncio.to_thread(gmail_send_email,to,title,body,None,cc,bcc,atts,identifier)
    c=db(); email_log_finish(c,new_lid,result); audit(c,'USER',u['id'],u['role'],'RESEND_REPORT_EMAIL','EMAIL_LOG',new_lid,after={'provider':'gmail_api','success':result['success'],'source_log_id':lid}); c.commit(); c.close()
    return {'ok':result['success'],'status':'SENT' if result['success'] else 'FAILED','provider':'gmail_api','message_id':result.get('message_id'),'error':result.get('error'),'log_id':new_lid}

@app.get('/api/events')
async def events(req:Request):
    require_user(req,['ADMIN','SECRETARY']);q=asyncio.Queue();subscribers.add(q)
    async def gen():
        try:
            while True:
                try:e=await asyncio.wait_for(q.get(),20);yield 'event: update\ndata: '+json.dumps(e,ensure_ascii=False)+'\n\n'
                except asyncio.TimeoutError:yield 'event: ping\ndata: {}\n\n'
        finally:subscribers.discard(q)
    return StreamingResponse(gen(),media_type='text/event-stream')


# V17 臨時交接 / 分段簽名
@app.get('/api/route-handoffs')
def route_handoffs(req:Request, service_date:str|None=None):
    require_user(req,['ADMIN','SECRETARY']); d=service_date or today(); c=db(); rows=[dict(x) for x in c.execute("SELECT h.*,r.code route_code,fd.name from_driver,td.name to_driver,b.name start_branch FROM route_handoffs h JOIN daily_routes dr ON dr.id=h.daily_route_id JOIN routes r ON r.id=dr.route_id JOIN drivers fd ON fd.id=h.from_driver_id JOIN drivers td ON td.id=h.to_driver_id JOIN deliveries x ON x.id=h.start_delivery_id JOIN branches b ON b.id=x.branch_id WHERE h.service_date=? ORDER BY h.id DESC",(d,)).fetchall()];c.close();return rows

@app.post('/api/daily-routes/{rid}/handoff')
async def route_handoff(rid:int,req:Request):
    u=require_user(req,['ADMIN','SECRETARY']); p=await req.json(); to_driver=int(p.get('to_driver_id')); start_id=int(p.get('start_delivery_id')); reason=(p.get('reason') or '').strip(); note=(p.get('note') or '').strip()
    if not reason: raise HTTPException(400,'交接原因必填')
    c=db(); lock_schedule_writes(c); dr=c.execute('SELECT * FROM daily_routes WHERE id=?',(rid,)).fetchone(); start=c.execute('SELECT x.*,b.stop_order FROM deliveries x JOIN branches b ON b.id=x.branch_id WHERE x.id=? AND x.daily_route_id=?',(start_id,rid)).fetchone()
    if not dr or not start: c.close(); raise HTTPException(404,'找不到路線或起始分館')
    if dr['service_date']!=today() or dr['secretary_signed_at']: c.close(); raise HTTPException(409,'只能調整今日未簽核路線')
    if start['status'] not in ('WAITING_SECRETARY','WAITING_DRIVER'): c.close(); raise HTTPException(409,'只能從尚未開始的分館交接')
    target_driver=c.execute('SELECT id FROM drivers WHERE id=? AND active=1',(to_driver,)).fetchone()
    if not target_driver: c.close(); raise HTTPException(400,'接手司機不存在或已停用')
    if is_report_locked(c,dr['service_date']) or c.execute(
        'SELECT 1 FROM route_segment_signatures WHERE daily_route_id=? AND driver_id=?',(rid,to_driver)).fetchone():
        c.close(); raise HTTPException(409,'路線已簽署或日報已鎖定')
    htime=now(); cur=c.execute('INSERT INTO route_handoffs(service_date,daily_route_id,from_driver_id,to_driver_id,start_delivery_id,reason,note,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)',(dr['service_date'],rid,dr['driver_id'],to_driver,start_id,reason,note,u['id'],htime)); hid=cur.lastrowid
    targets=c.execute(f"SELECT x.id FROM deliveries x JOIN branches b ON b.id=x.branch_id WHERE x.daily_route_id=? AND {OPERATING_DELIVERY_SQL} AND b.stop_order>=? AND x.status!='STOP_COMPLETED' ORDER BY b.stop_order",(rid,start['stop_order'])).fetchall()
    reassigned=0
    for x in targets:
        existing=c.execute('SELECT * FROM deliveries WHERE id=?',(x['id'],)).fetchone()
        if existing['status'] not in ('WAITING_SECRETARY','WAITING_DRIVER') or existing['outbound_original'] is not None or existing['branch_signed_at'] or existing['driver_confirmed_at']: continue
        if c.execute('SELECT 1 FROM delivery_driver_assignments WHERE delivery_id=?',(x['id'],)).fetchone(): continue
        c.execute('INSERT INTO delivery_driver_assignments(delivery_id,driver_id,assigned_at,handoff_id) VALUES(?,?,?,?)',(x['id'],to_driver,htime,hid))
        c.execute('UPDATE deliveries SET row_version=row_version+1 WHERE id=?',(x['id'],))
        reassigned+=1
    if not reassigned:
        c.close();raise HTTPException(409,'沒有可交接站點')
    audit(c,'USER',u['id'],u['role'],'DRIVER_HANDOFF','DAILY_ROUTE',rid,after={'from_driver_id':dr['driver_id'],'to_driver_id':to_driver,'start_delivery_id':start_id,'count':reassigned,'reason':reason,'note':note});c.commit();c.close();await publish({'type':'route.handoff','id':rid});return {'ok':True,'reassigned':reassigned}

DISPATCH_ROLES = ['ADMIN','SECRETARY','SECRETARIAT']
DISPATCH_REASONS = ('事故','故障','請假','量大','其他')
DISPATCH_STATES = ('WAITING_SECRETARY','WAITING_DRIVER','WAITING_BRANCH')


def dispatch_stops(c, rid):
    return c.execute(f"""SELECT x.id,x.row_version,x.status,x.outbound_original,x.branch_signed_at,
        x.branch_signature,x.driver_confirmed_at,b.name branch_name,
        dr.driver_id original_driver_id,COALESCE(a.driver_id,dr.driver_id) owner_id,
        a.driver_id support_driver_id,d.name owner_name
        FROM deliveries x JOIN daily_routes dr ON dr.id=x.daily_route_id
        JOIN branches b ON b.id=x.branch_id
        LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id
        LEFT JOIN drivers d ON d.id=COALESCE(a.driver_id,dr.driver_id)
        WHERE x.daily_route_id=? AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL} ORDER BY b.stop_order,x.id""",(rid,)).fetchall()


def dispatch_eligible(stop):
    return (stop['status'] in DISPATCH_STATES and not stop['branch_signed_at']
            and not stop['branch_signature'] and not stop['driver_confirmed_at'])


@app.get('/api/emergency-dispatch')
def emergency_dispatch_options(req:Request, service_date:str|None=None):
    require_user(req,DISPATCH_ROLES)
    day=service_date or today()
    try:
        date.fromisoformat(day)
    except ValueError:
        raise HTTPException(400,'配送日期格式錯誤')
    c=db()
    try:
        routes=[dict(row) for row in c.execute(f"""SELECT dr.id,r.code,r.name,d.name original_driver,
            dr.status,dr.secretary_signed_at FROM daily_routes dr JOIN routes r ON r.id=dr.route_id
            LEFT JOIN drivers d ON d.id=dr.driver_id WHERE dr.service_date=?
            ORDER BY {route_code_order()}""",(day,)).fetchall()]
        locked=is_report_locked(c,day)
        for route in routes:
            route['stops']=[dict(row) | {'eligible':dispatch_eligible(row) and not locked
                and day>=today() and not route['secretary_signed_at'] and route['status']!='DRIVER_SIGNED'}
                for row in dispatch_stops(c,route['id'])]
            for stop in route['stops']:
                stop.pop('branch_signature')
            route['history']=[dict(row) for row in c.execute("""SELECT h.id,h.start_delivery_id,
                b.name branch_name,fd.name from_driver,td.name to_driver,h.reason,h.note,h.created_at,
                u.username operator FROM route_handoffs h
                JOIN deliveries x ON x.id=h.start_delivery_id JOIN branches b ON b.id=x.branch_id
                LEFT JOIN drivers fd ON fd.id=h.from_driver_id LEFT JOIN drivers td ON td.id=h.to_driver_id
                LEFT JOIN users u ON u.id=h.created_by WHERE h.daily_route_id=? ORDER BY h.id DESC""",
                (route['id'],)).fetchall()]
        drivers=[dict(row) for row in c.execute('SELECT id,name FROM drivers WHERE active=1 ORDER BY name').fetchall()]
        return {'service_date':day,'routes':routes,'drivers':drivers,'reasons':DISPATCH_REASONS}
    finally:
        c.close()


@app.post('/api/emergency-dispatch/{rid}')
async def emergency_dispatch(rid:int,req:Request):
    user=require_user(req,DISPATCH_ROLES)
    payload=await req.json()
    if not isinstance(payload,dict):
        raise HTTPException(400,'調度資料格式錯誤')
    reason=payload.get('reason')
    note=payload.get('note','')
    mode=payload.get('mode')
    target=payload.get('driver_id')
    versions=payload.get('versions')
    if (reason not in DISPATCH_REASONS or not isinstance(note,str) or len(note)>500
        or (reason=='其他' and not note.strip()) or mode not in ('selected','remaining','revoke')
        or (mode!='revoke' and type(target) is not int)
        or not isinstance(versions,dict) or not versions
        or any(not key.isascii() or not key.isdecimal() or type(value) is not int
               for key,value in versions.items())):
        raise HTTPException(400,'請選擇調度範圍、原因及接手司機')
    c=db()
    try:
        lock_schedule_writes(c)
        route=c.execute('SELECT * FROM daily_routes WHERE id=?',(rid,)).fetchone()
        if not route:
            raise HTTPException(404,'找不到來源路線')
        day=route['service_date']
        if day<today() or route['secretary_signed_at'] or route['status']=='DRIVER_SIGNED' or is_report_locked(c,day):
            raise HTTPException(409,'僅可調度今日或未來尚未簽核的配送')
        eligible={str(row['id']):row for row in dispatch_stops(c,rid) if dispatch_eligible(row)}
        if mode=='remaining' and set(eligible)!=set(versions):
            raise HTTPException(409,'未完成站點已變更，請更新清單')
        for key,version in versions.items():
            if key not in eligible or eligible[key]['row_version']!=version:
                raise HTTPException(409,'站點狀態或責任人已變更，請更新清單')
        targets=[eligible[key] for key in versions]
        if mode=='revoke' and any(row['support_driver_id'] is None for row in targets):
            raise HTTPException(409,'所選站點沒有支援司機')
        changes=[(row, row['original_driver_id'] if mode=='revoke' else target)
                 for row in targets if mode=='revoke' or row['owner_id']!=target]
        if not changes:
            raise HTTPException(409,'所選站點已由此司機負責')
        if any(row['status']=='WAITING_BRANCH' or row['outbound_original'] is not None for row,_ in changes):
            if payload.get('confirm_started') is not True:
                raise HTTPException(409,'請確認已與原責任人完成配送中站點的交接')
        for row,driver_id in changes:
            if not c.execute('SELECT id FROM drivers WHERE id=? AND active=1',(driver_id,)).fetchone():
                raise HTTPException(400,'接手司機不存在或已停用')
            if c.execute('SELECT 1 FROM route_segment_signatures WHERE daily_route_id=? AND driver_id=?',
                         (rid,driver_id)).fetchone():
                raise HTTPException(409,'接手司機已簽署此路線，無法追加站點')
            if row['owner_id'] is None:
                raise HTTPException(409,'請先為來源路線指定原司機')
        stamp=now()
        for row,driver_id in changes:
            did=row['id']
            handoff=c.execute("""INSERT INTO route_handoffs(service_date,daily_route_id,from_driver_id,
                to_driver_id,start_delivery_id,reason,note,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (day,rid,row['owner_id'],driver_id,did,reason,note.strip(),user['id'],stamp)).lastrowid
            if driver_id==row['original_driver_id']:
                c.execute('DELETE FROM delivery_driver_assignments WHERE delivery_id=?',(did,))
            else:
                c.execute("""INSERT INTO delivery_driver_assignments(delivery_id,driver_id,assigned_at,handoff_id)
                  VALUES(?,?,?,?) ON CONFLICT(delivery_id) DO UPDATE SET driver_id=excluded.driver_id,
                  assigned_at=excluded.assigned_at,handoff_id=excluded.handoff_id""",(did,driver_id,stamp,handoff))
            c.execute('UPDATE deliveries SET row_version=row_version+1 WHERE id=?',(did,))
            audit(c,'USER',user['id'],user['role'],'EMERGENCY_DISPATCH','DELIVERY',did,
                before={'driver_id':row['owner_id'],'status':row['status']},
                after={'driver_id':driver_id,'original_driver_id':row['original_driver_id'],
                       'route_id':rid,'handoff_id':handoff,'mode':mode},reason=reason)
        c.commit()
    finally:
        c.close()
    await publish({'type':'route.handoff','id':rid})
    return {'ok':True,'reassigned':len(changes)}


# Unified station ownership: driver self-claim and secretary reassignment share
# delivery_driver_assignments and route_handoffs, never rewrite signed stops.
DRIVER_RESERVATION_DAYS = 14
ADVANCE_CLAIM_REASON = 'DRIVER_ADVANCE_CLAIM'


def driver_claim_day(value=None):
    day=today() if value is None else value
    end=(date.fromisoformat(today())+timedelta(days=DRIVER_RESERVATION_DAYS)).isoformat()
    try:
        if not isinstance(day,str) or date.fromisoformat(day).isoformat()!=day or not today()<=day<=end:
            raise ValueError
    except ValueError:
        raise HTTPException(400,'僅可選擇今日至未來 14 天')
    return day


def claim_route_open(c,dr):
    return (dr['status']=='ACTIVE' and not dr['secretary_signed_at'] and not dr['secretary_signature']
            and not dr['driver_signed_at'] and not dr['driver_signature']
            and not is_report_locked(c,dr['service_date']))


def claim_stop_unstarted(row):
    return (row['status'] in ('WAITING_SECRETARY','WAITING_DRIVER')
            and row['outbound_original'] is None and row['outbound_final'] is None
            and not row['branch_signed_at'] and not row['branch_signature']
            and not row['driver_confirmed_at'] and not row['receipt_at'] and not row['correction_signature']
            and row['inbound_final'] is None)


@app.get('/api/driver/claim-options')
def driver_claim_options(req:Request,service_date:str|None=None):
    session=driver_auth(req);day=driver_claim_day(service_date);c=db()
    try:
        if is_report_locked(c,day):
            return JSONResponse([],headers=DRIVER_PAGE_HEADERS)
        rows=[dict(x) for x in c.execute(f"""SELECT x.id delivery_id,dr.id daily_route_id,r.code route_code,b.name branch_name,b.stop_order,
               x.service_date,x.status,x.row_version,COALESCE(a.driver_id,dr.driver_id) current_driver_id,d.name current_driver_name
               FROM deliveries x JOIN daily_routes dr ON dr.id=x.daily_route_id
               JOIN routes r ON r.id=dr.route_id JOIN branches b ON b.id=x.branch_id
               LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id
               LEFT JOIN drivers d ON d.id=COALESCE(a.driver_id,dr.driver_id)
               WHERE x.service_date=? AND {OPERATING_DELIVERY_SQL} AND r.active=1 AND dr.status='ACTIVE'
                 AND dr.secretary_signed_at IS NULL AND dr.secretary_signature IS NULL
                 AND dr.driver_signed_at IS NULL AND dr.driver_signature IS NULL
                 AND x.status IN ('WAITING_SECRETARY','WAITING_DRIVER')
                 AND x.outbound_original IS NULL AND x.outbound_final IS NULL
                 AND x.branch_signed_at IS NULL AND x.branch_signature IS NULL
                 AND x.driver_confirmed_at IS NULL AND x.receipt_at IS NULL AND x.correction_signature IS NULL
                 AND x.inbound_final IS NULL AND a.delivery_id IS NULL
                 AND dr.driver_id<>?
                 AND NOT EXISTS(SELECT 1 FROM route_segment_signatures ss
                     WHERE ss.daily_route_id=dr.id AND ss.driver_id=?)
               ORDER BY {route_code_order()},b.stop_order,x.id""",
               (day,session['driver_id'],session['driver_id'])).fetchall()]
        return JSONResponse(rows,headers=DRIVER_PAGE_HEADERS)
    finally:
        c.close()


@app.post('/api/driver/claim-stations')
async def driver_claim_stations(req:Request):
    session=driver_auth(req);p=await req.json()
    if not isinstance(p,dict):
        raise HTTPException(400,'請選擇路線與起始分館')
    day=driver_claim_day(p.get('service_date'))
    future=day>today()
    scope=p.get('scope','remaining')
    if scope not in ('all','remaining'):
        raise HTTPException(400,'請選擇接手範圍')
    rid=p.get('daily_route_id');start_id=p.get('start_delivery_id')
    if type(rid) is not int or (scope=='remaining' and type(start_id) is not int):
        raise HTTPException(400,'請選擇路線與起始分館')
    expected=p.get('expected_delivery_ids')
    if future and (not isinstance(expected,list) or not expected or any(type(x) is not int for x in expected)
                   or len(set(expected))!=len(expected)):
        raise HTTPException(400,'請先核對預約站點')
    c=db()
    try:
        lock_schedule_writes(c)
        dr=c.execute('SELECT dr.* FROM daily_routes dr JOIN routes r ON r.id=dr.route_id WHERE dr.id=? AND dr.service_date=? AND r.active=1',(rid,day)).fetchone()
        start=c.execute('SELECT x.id,b.stop_order FROM deliveries x JOIN branches b ON b.id=x.branch_id WHERE x.id=? AND x.daily_route_id=?',(start_id,rid)).fetchone() if scope=='remaining' else None
        if not dr or (scope=='remaining' and not start):
            raise HTTPException(404,'找不到所選日期的路線或分館')
        if not claim_route_open(c,dr):
            raise HTTPException(409,'路線已簽核或日報已鎖定')
        if c.execute('SELECT 1 FROM route_segment_signatures WHERE daily_route_id=? AND driver_id=?',(rid,session['driver_id'])).fetchone():
            raise HTTPException(409,'已簽署此路線，無法追加站點')
        targets=c.execute(f"""SELECT x.*,COALESCE(a.driver_id,dr.driver_id) owner_id,a.delivery_id assigned_delivery
          FROM deliveries x JOIN branches b ON b.id=x.branch_id
          JOIN daily_routes dr ON dr.id=x.daily_route_id
          LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id
          WHERE x.daily_route_id=? AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}
            {"AND b.stop_order>=?" if scope=='remaining' else ""}
          ORDER BY b.stop_order,x.id""",(rid,start['stop_order']) if scope=='remaining' else (rid,)).fetchall()
        changed=[];blocked=[]
        for row in targets:
            if row['owner_id']==session['driver_id']:
                continue
            if (row['owner_id'] is None or row['assigned_delivery'] is not None or not claim_stop_unstarted(row)):
                blocked.append(row['id']);continue
            changed.append(row)
        if not changed:
            raise HTTPException(409,'沒有可接手的未開始站點；已開始、完成或已指派站點不可搶接')
        # Future reservations are exact: a conflicting station must not silently
        # turn an entire route / suffix reservation into a partial assignment.
        if future and (blocked or set(expected)!={row['id'] for row in changed}
                       or (scope=='remaining' and start_id not in {row['id'] for row in changed})):
            raise HTTPException(409,'預約範圍已有其他司機或站點狀態已變更，請重新選擇可接手範圍')
        stamp=now()
        for row in changed:
            cur=c.execute('INSERT INTO route_handoffs(service_date,daily_route_id,from_driver_id,to_driver_id,start_delivery_id,reason,note,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
              (day,rid,row['owner_id'],session['driver_id'],row['id'],ADVANCE_CLAIM_REASON if future else 'DRIVER_SELF_CLAIM','司機提前預約' if future else '司機自主接手',None,stamp))
            c.execute('INSERT INTO delivery_driver_assignments(delivery_id,driver_id,assigned_at,handoff_id) VALUES(?,?,?,?)',(row['id'],session['driver_id'],stamp,cur.lastrowid))
            c.execute('UPDATE deliveries SET row_version=row_version+1 WHERE id=?',(row['id'],))
            audit(c,'DRIVER',session['driver_id'],'DRIVER','ADVANCE_CLAIM_STATION' if future else 'SELF_CLAIM_STATION','DELIVERY',row['id'],
              before={'driver_id':row['owner_id']},after={'driver_id':session['driver_id'],'route_id':rid,'service_date':day})
        c.commit()
    except Exception:
        c.rollback();raise
    finally:
        c.close()
    await publish({'type':'route.handoff','id':rid})
    return {'ok':True,'reassigned':len(changed),'service_date':day,'reserved':future}


def own_advance_claims(c,driver_id,rid=None):
    return c.execute(f"""SELECT x.*,b.name branch_name,b.stop_order,r.code route_code,
            dr.driver_id original_driver_id,h.id reservation_handoff_id
        FROM delivery_driver_assignments a JOIN route_handoffs h ON h.id=a.handoff_id
        JOIN deliveries x ON x.id=a.delivery_id JOIN daily_routes dr ON dr.id=x.daily_route_id
        JOIN routes r ON r.id=dr.route_id JOIN branches b ON b.id=x.branch_id
        WHERE a.driver_id=? AND h.to_driver_id=? AND h.reason=?
          AND x.service_date>=? AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL}
          {"AND dr.id=?" if rid is not None else ""}
        ORDER BY x.service_date,r.code,b.stop_order,x.id""",
        (driver_id,driver_id,ADVANCE_CLAIM_REASON,today(),rid) if rid is not None
        else (driver_id,driver_id,ADVANCE_CLAIM_REASON,today())).fetchall()


def advance_claim_cancelable(c,dr,rows):
    return bool(rows and claim_route_open(c,dr)
        and not c.execute('SELECT 1 FROM route_segment_signatures WHERE daily_route_id=?',(dr['id'],)).fetchone()
        and all(claim_stop_unstarted(row) and row['original_driver_id'] is not None for row in rows))


@app.get('/api/driver/claim-reservations')
def driver_claim_reservations(req:Request):
    session=driver_auth(req);c=db()
    try:
        groups={}
        for row in own_advance_claims(c,session['driver_id']):
            groups.setdefault(row['daily_route_id'],[]).append(row)
        reservations=[]
        for rid,rows in groups.items():
            dr=c.execute('SELECT * FROM daily_routes WHERE id=?',(rid,)).fetchone()
            reservations.append({'daily_route_id':rid,'service_date':dr['service_date'],'route_code':rows[0]['route_code'],
                'stops':[{'id':row['id'],'name':row['branch_name']} for row in rows],
                'can_cancel':advance_claim_cancelable(c,dr,rows)})
        return JSONResponse({'today':today(),'max_date':(date.fromisoformat(today())+timedelta(days=DRIVER_RESERVATION_DAYS)).isoformat(),
            'reservations':reservations},headers=DRIVER_PAGE_HEADERS)
    finally:
        c.close()


@app.post('/api/driver/claim-reservations/{rid}/cancel')
async def cancel_driver_claim_reservation(rid:int,req:Request):
    session=driver_auth(req);p=await req.json()
    expected=p.get('delivery_ids') if isinstance(p,dict) else None
    if not isinstance(expected,list) or not expected or any(type(x) is not int for x in expected) or len(set(expected))!=len(expected):
        raise HTTPException(400,'請先核對取消範圍')
    c=db()
    try:
        lock_schedule_writes(c)
        dr=c.execute('SELECT * FROM daily_routes WHERE id=?',(rid,)).fetchone()
        rows=own_advance_claims(c,session['driver_id'],rid)
        if not dr or not rows:
            raise HTTPException(404,'找不到本人有效預約')
        if set(expected)!={row['id'] for row in rows} or not advance_claim_cancelable(c,dr,rows):
            raise HTTPException(409,'預約站點已變更或作業已開始，請重新載入或請總館調度')
        stamp=now()
        for row in rows:
            c.execute('DELETE FROM delivery_driver_assignments WHERE delivery_id=? AND driver_id=? AND handoff_id=?',
                      (row['id'],session['driver_id'],row['reservation_handoff_id']))
            c.execute('INSERT INTO route_handoffs(service_date,daily_route_id,from_driver_id,to_driver_id,start_delivery_id,reason,note,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
                      (dr['service_date'],rid,session['driver_id'],row['original_driver_id'],row['id'],'DRIVER_ADVANCE_CANCEL','司機取消提前預約',None,stamp))
            c.execute('UPDATE deliveries SET row_version=row_version+1 WHERE id=?',(row['id'],))
            audit(c,'DRIVER',session['driver_id'],'DRIVER','ADVANCE_CANCEL_STATION','DELIVERY',row['id'],
                  before={'driver_id':session['driver_id']},after={'driver_id':row['original_driver_id'],'route_id':rid,'service_date':dr['service_date']})
        c.commit()
    except Exception:
        c.rollback();raise
    finally:
        c.close()
    await publish({'type':'route.handoff','id':rid})
    return {'ok':True,'cancelled':len(rows)}


@app.get('/api/driver/handoff-notices')
def driver_handoff_notices(req:Request):
    s=driver_auth(req);c=db();rows=[dict(x) for x in c.execute("SELECT h.*,r.code route_code,fd.name from_driver,b.name start_branch,(SELECT COUNT(*) FROM delivery_driver_assignments a JOIN deliveries x2 ON x2.id=a.delivery_id WHERE a.handoff_id=h.id AND x2.status!='STOP_COMPLETED') remaining FROM route_handoffs h JOIN daily_routes dr ON dr.id=h.daily_route_id JOIN routes r ON r.id=dr.route_id JOIN drivers fd ON fd.id=h.from_driver_id JOIN deliveries x ON x.id=h.start_delivery_id JOIN branches b ON b.id=x.branch_id WHERE h.service_date=? AND h.to_driver_id=? ORDER BY h.id DESC",(today(),s['driver_id'])).fetchall()];c.close();return rows

@app.get('/api/daily-routes/{rid}/handoff-options')
def handoff_options(rid:int,req:Request):
    require_user(req,['ADMIN','SECRETARY']);c=db();stops=[dict(x) for x in c.execute(f"SELECT x.id,b.code,b.name,b.stop_order,x.status FROM deliveries x JOIN branches b ON b.id=x.branch_id WHERE x.daily_route_id=? AND x.status IN ('WAITING_SECRETARY','WAITING_DRIVER') AND {OPERATING_DELIVERY_SQL} ORDER BY b.stop_order",(rid,)).fetchall()];drivers=[dict(x) for x in c.execute('SELECT id,name FROM drivers WHERE active=1 ORDER BY name').fetchall()];c.close();return {'stops':stops,'drivers':drivers}

@app.get('/api/routes/{rid}/driver-signatures')
def route_signatures_for_office(rid:int,req:Request):
    require_user(req,['ADMIN','SECRETARY']);c=db()
    if not c.execute('SELECT id FROM daily_routes WHERE id=?',(rid,)).fetchone():c.close();raise HTTPException(404)
    result=route_driver_signatures(c,rid);c.close();return result

@app.post('/api/driver/routes/{rid}/segment-sign')
async def segment_sign(rid:int,req:Request):
    s=driver_auth(req);p=await req.json();sig=p.get('signature') or ''
    if not isinstance(sig,str) or not sig.startswith('data:image/png;base64,'):raise HTTPException(400,'請先完成簽名')
    c=db()
    try:
        lock_schedule_writes(c)
        dr=c.execute('SELECT * FROM daily_routes WHERE id=?',(rid,)).fetchone()
        if not dr or (dr['service_date']!=today()
                and not branch_history_earliest()<=dr['service_date']<today()
                and not c.execute(f'''SELECT 1 FROM daily_routes dr
                    WHERE dr.id=? AND dr.service_date<? AND {HISTORICAL_DRIVER_ROUTE_SQL}''',(rid,today())).fetchone()):
            raise HTTPException(404,'找不到可簽名的配送路線')
        if c.execute('SELECT 1 FROM driver_history_archives WHERE daily_route_id=? AND driver_id=? AND active=1',(rid,s['driver_id'])).fetchone():
            raise HTTPException(409,'歷史路線已封存，請由管理者恢復後補簽')
        if dr['secretary_signed_at'] or dr['secretary_signature'] or is_report_locked(c,dr['service_date']):raise HTTPException(409,'路線已簽核或日報已鎖定')
        if dr['status']=='DRIVER_SIGNED' or dr['driver_signature'] or dr['driver_signed_at']:
            raise HTTPException(409,'已簽名，不可覆蓋')
        assigned=c.execute(f"""SELECT COUNT(*) n,SUM(CASE WHEN {DRIVER_DONE_SQL} THEN 1 ELSE 0 END) done FROM deliveries x LEFT JOIN delivery_driver_assignments a ON a.delivery_id=x.id WHERE x.daily_route_id=? AND x.status<>'VOID' AND {OPERATING_DELIVERY_SQL} AND COALESCE(a.driver_id,?)=?""",(rid,dr['driver_id'],s['driver_id'])).fetchone()
        if not assigned or not assigned['n'] or assigned['done']<assigned['n']:raise HTTPException(409,'您負責的站點尚未全部完成運送')
        if c.execute('SELECT 1 FROM route_segment_signatures WHERE service_date=? AND daily_route_id=? AND driver_id=?',(dr['service_date'],rid,s['driver_id'])).fetchone():raise HTTPException(409,'已簽名，不可覆蓋')
        stamp=now()
        c.execute('INSERT INTO route_segment_signatures(service_date,daily_route_id,driver_id,signature,signed_at) VALUES(?,?,?,?,?)',(dr['service_date'],rid,s['driver_id'],sig,stamp))
        audit(c,'DRIVER',s['driver_id'],'DRIVER','DRIVER_SEGMENT_SIGN','DAILY_ROUTE',rid,after={'assigned_stops':assigned['n']})
        agg=route_driver_signatures(c,rid)
        if agg['all_signed']:
            remaining=c.execute(f"SELECT COUNT(*) n FROM deliveries x WHERE daily_route_id=? AND {OPERATING_DELIVERY_SQL} AND x.status<>'VOID' AND NOT {DRIVER_DONE_SQL}",(rid,)).fetchone()['n']
            if remaining==0:
                c.execute("UPDATE daily_routes SET status='DRIVER_SIGNED',driver_signed_at=? WHERE id=?",(stamp,rid))
        c.commit()
    except Exception:
        c.rollback();c.close();raise
    c.close();await publish({'type':'route.updated','id':rid})
    return {'ok':True,'all_signed':agg['all_signed'],'signed_count':agg['signed_count'],'driver_count':agg['driver_count']}


# Registered after the auth, transaction and reporting helpers are defined.
register_school_routes(app,sys.modules[__name__])
