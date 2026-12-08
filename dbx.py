"""Database access for the portal: SQLite files (the original set-up) or MariaDB.

The rest of the code was written for Python's sqlite3 module. This module gives it the same interface
(connection.execute / executescript / commit / close, rows usable as row['col'] or row[0], cursor.lastrowid /
rowcount, sqlite3.IntegrityError / OperationalError) on top of MariaDB, and rewrites the few SQLite-only
bits of SQL as it goes. Which one is used is decided by the PORTAL_DB environment variable:

    PORTAL_DB unset or 'sqlite'            -> SQLite files, exactly as before
    PORTAL_DB=mysql://user:pass@host/prefix -> MariaDB; master.db becomes database <prefix>master,
                                              companies/<n>.db becomes <prefix>c<n> (prefix e.g. 'portal_')

Business data stays split per company (one database each), as it was with one file each.
"""
import os, re, sqlite3, threading
from decimal import Decimal
from urllib.parse import urlparse, unquote

URL = os.environ.get('PORTAL_DB', '').strip()
MYSQL = URL.startswith('mysql://')
_cfg = None
if MYSQL:
    import pymysql
    u = urlparse(URL)
    _cfg = dict(host=u.hostname or 'localhost', port=u.port or 3306, user=unquote(u.username or ''), password=unquote(u.password or ''),
                prefix=(u.path or '/portal_').lstrip('/') or 'portal_', socket=None)
    if _cfg['host'] in ('localhost', '') and os.path.exists('/run/mysqld/mysqld.sock'):
        _cfg['socket'] = '/run/mysqld/mysqld.sock'


def backend(): return 'mysql' if MYSQL else 'sqlite'


def dbname(path):
    """master.db -> portal_master ; companies/3.db -> portal_c3"""
    base = os.path.basename(str(path))
    m = re.match(r'^(\d+)\.db$', base)
    if m: return '%sc%s' % (_cfg['prefix'], m.group(1))
    if base == 'master.db': return _cfg['prefix'] + 'master'
    raise ValueError('no MariaDB database for %s' % path)


def exists(path):
    if not MYSQL: return os.path.exists(path)
    c = _server()
    try:
        with c.cursor() as k:
            k.execute('SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s', (dbname(path),))
            return k.fetchone() is not None
    finally: c.close()


def connect(path, timeout=None, **_kw):
    if not MYSQL: return sqlite3.connect(path, timeout=timeout or 5.0)
    return Conn(dbname(path))


def _server(db=None):
    kw = dict(user=_cfg['user'], password=_cfg['password'], charset='utf8mb4', autocommit=True, connect_timeout=10)
    if _cfg['socket']: kw['unix_socket'] = _cfg['socket']
    else: kw.update(host=_cfg['host'], port=_cfg['port'])
    if db: kw['database'] = db
    return pymysql.connect(**kw)


# ------------------------------------------------------------------ rows
class Row:
    """behaves like sqlite3.Row: r['col'], r[0], r.keys(), dict(r), iteration over the values"""
    __slots__ = ('_k', '_v', '_i')
    def __init__(self, keys, vals, idx):
        self._k, self._v, self._i = keys, vals, idx
    def keys(self): return list(self._k)
    def __getitem__(self, k):
        if isinstance(k, (int, slice)): return self._v[k]
        try: return self._v[self._i[k]]
        except KeyError: raise IndexError('No item with that key')
    def __iter__(self): return iter(self._v)
    def __len__(self): return len(self._v)
    def __eq__(self, o): return isinstance(o, Row) and self._k == o._k and self._v == o._v
    def __hash__(self): return hash((tuple(self._k), self._v))
    def __repr__(self): return '<Row %r>' % dict(zip(self._k, self._v))


def _val(v):
    if isinstance(v, Decimal): return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (bytes, bytearray)):
        try: return v.decode('utf-8')
        except UnicodeDecodeError: return bytes(v)
    return v


class Cursor:
    def __init__(self, rows=None, lastrowid=None, rowcount=-1, description=None):
        self._rows = rows or []; self._pos = 0
        self.lastrowid, self.rowcount, self.description = lastrowid, rowcount, description
    def fetchone(self):
        if self._pos >= len(self._rows): return None
        r = self._rows[self._pos]; self._pos += 1; return r
    def fetchall(self):
        r = self._rows[self._pos:]; self._pos = len(self._rows); return r
    def fetchmany(self, n=1):
        r = self._rows[self._pos:self._pos + n]; self._pos += len(r); return r
    def __iter__(self):
        while True:
            r = self.fetchone()
            if r is None: return
            yield r
    def close(self): pass


# ------------------------------------------------------------------ SQL rewriting
_STR = re.compile(r"('(?:[^']|'')*')")

def _outside_strings(sql, fn):
    parts = _STR.split(sql)
    return ''.join(p if i % 2 else fn(p) for i, p in enumerate(parts))


# column names in the portal that are reserved words in MariaDB; written in lower case in the code, so quoted here
QUOTE = {'key'}

def _dml(sql):
    def fix(s):
        s = s.replace('?', '%s')
        for w in QUOTE: s = re.sub(r'(?<![`\w])%s(?![`\w])' % w, '`%s`' % w, s)
        s = re.sub(r'\bINSERT\s+OR\s+IGNORE\b', 'INSERT IGNORE', s, flags=re.I)
        s = re.sub(r'\bINSERT\s+OR\s+REPLACE\b', 'REPLACE', s, flags=re.I)
        s = re.sub(r'\s+COLLATE\s+NOCASE\b', '', s, flags=re.I)
        m = re.search(r'\bON\s+CONFLICT\s*\([^)]*\)\s*DO\s+UPDATE\s+SET\b', s, flags=re.I)
        if m:
            tail = re.sub(r'\bexcluded\.(\w+)', r'VALUES(\1)', s[m.end():], flags=re.I)
            s = s[:m.start()] + 'ON DUPLICATE KEY UPDATE' + tail
        s = re.sub(r'\bON\s+CONFLICT\s*\([^)]*\)\s*DO\s+NOTHING\b', '', s, flags=re.I)
        return s
    return _outside_strings(sql.replace('%', '%%'), fix)        # '%' is doubled everywhere (also inside 'LIKE x%' literals)


_TYPE = [(r'\bINTEGER\b', 'BIGINT'), (r'\bREAL\b', 'DOUBLE'), (r'\bTEXT\b', 'MEDIUMTEXT'), (r'\bBLOB\b', 'LONGBLOB'), (r'\bNUMERIC\b', 'DOUBLE')]

def _coltype(t):
    for a, b in _TYPE: t = re.sub(a, b, t, flags=re.I)
    return t


def _split_top(s):
    out, depth, cur, q = [], 0, '', False
    for ch in s:
        if ch == "'" : q = not q
        if not q:
            if ch == '(': depth += 1
            elif ch == ')': depth -= 1
            elif ch == ',' and depth == 0:
                out.append(cur); cur = ''; continue
        cur += ch
    if cur.strip(): out.append(cur)
    return out


def _create_table(sql):
    m = re.match(r'\s*CREATE\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?["`]?(\w+)["`]?\s*\((.*)\)\s*;?\s*$', sql, flags=re.I | re.S)
    if not m: return sql
    name, body = m.group(2), m.group(3)
    parts = [p.strip() for p in _split_top(body)]
    cons = [p for p in parts if re.match(r'(PRIMARY\s+KEY|UNIQUE|FOREIGN\s+KEY|CHECK|CONSTRAINT)\b', p, flags=re.I)]
    cols = [p for p in parts if p not in cons]
    keyed = set()
    for c in cons:
        mm = re.match(r'(?:PRIMARY\s+KEY|UNIQUE)\s*\(([^)]*)\)', c, flags=re.I)
        if mm: keyed |= {x.strip().strip('`"') for x in mm.group(1).split(',')}
    out = []
    for c in cols:
        mm = re.match(r'["`]?(\w+)["`]?\s*(.*)$', c, flags=re.S)
        col, rest = mm.group(1), mm.group(2)
        if re.match(r'INTEGER\s+PRIMARY\s+KEY(\s+AUTOINCREMENT)?\s*$', rest, flags=re.I):
            out.append('`%s` BIGINT AUTO_INCREMENT PRIMARY KEY' % col); continue
        rest = re.sub(r'\s+AUTOINCREMENT\b', '', rest, flags=re.I)
        is_key = col in keyed or re.search(r'\b(PRIMARY\s+KEY|UNIQUE)\b', rest, flags=re.I)
        if is_key and re.match(r'(TEXT|VARCHAR|CHAR)\b', rest.strip(), flags=re.I) or (is_key and not rest.strip()):
            rest = re.sub(r'^(TEXT|VARCHAR\(\d+\)|CHAR\(\d+\))?', 'VARCHAR(191)', rest.strip(), count=1, flags=re.I)
        else:
            rest = _coltype(rest) if rest.strip() else 'MEDIUMTEXT'
        rest = re.sub(r'\bREFERENCES\s+\w+\s*\([^)]*\)(\s+ON\s+DELETE\s+\w+(\s+\w+)?)?', '', rest, flags=re.I)
        out.append('`%s` %s' % (col, rest))
    for c in cons:
        if re.match(r'(FOREIGN\s+KEY|CHECK)\b', c, flags=re.I): continue
        c = re.sub(r'\(([^)]*)\)', lambda mm: '(' + ','.join('`%s`' % x.strip().strip('`"') for x in mm.group(1).split(',')) + ')', c, count=1)
        out.append(c)
    return 'CREATE TABLE %s`%s` (%s) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci' % (
        'IF NOT EXISTS ' if m.group(1) else '', name, ', '.join(out))


# ------------------------------------------------------------------ connection
class Conn:
    def __init__(self, db):
        self.db = db
        self.row_factory = None        # accepted for compatibility; rows are always Row
        try: self._c = _server(db)
        except pymysql.err.OperationalError as e:
            if e.args and e.args[0] == 1049:             # unknown database: create it (each new company gets one)
                s = _server()
                with s.cursor() as k: k.execute('CREATE DATABASE IF NOT EXISTS `%s` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci' % db)
                s.close(); self._c = _server(db)
            else: raise sqlite3.OperationalError(str(e))
        with self._c.cursor() as k: k.execute("SET SESSION sql_mode='NO_ENGINE_SUBSTITUTION'"); k.execute('SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED')

    # sqlite3 API
    def cursor(self): return self
    def commit(self): pass                                  # autocommit
    def rollback(self): pass
    def close(self):
        try: self._c.close()
        except Exception: pass
    def __enter__(self): return self
    def __exit__(self, *a): pass

    def executescript(self, script):
        for st in _split_statements(script): self.execute(st)
        return Cursor()

    def executemany(self, sql, seq):
        n = 0
        for a in seq: n += max(self.execute(sql, a).rowcount, 0)
        return Cursor(rowcount=n)

    def _columns(self, table):
        with self._c.cursor() as k:
            k.execute('SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, COLUMN_KEY FROM information_schema.COLUMNS '
                      'WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s ORDER BY ORDINAL_POSITION', (self.db, table))
            return k.fetchall()

    def execute(self, sql, params=()):
        if params is None: params = ()
        if isinstance(params, dict): raise sqlite3.ProgrammingError('named parameters are not supported')
        s = sql.strip()
        # --- SQLite-only statements, answered here
        m = re.match(r'PRAGMA\s+table_info\(\s*["`]?(\w+)["`]?\s*\)', s, flags=re.I)
        if m:
            cols = self._columns(m.group(1)); keys = ['cid', 'name', 'type', 'notnull', 'dflt_value', 'pk']
            idx = {k: i for i, k in enumerate(keys)}
            return Cursor([Row(keys, (i, c[0], c[1].upper(), int(c[2] == 'NO'), c[3], int(c[4] == 'PRI')), idx) for i, c in enumerate(cols)])
        if re.match(r'PRAGMA\b', s, flags=re.I): return Cursor()
        if re.search(r'\bsqlite_master\b', s, flags=re.I):
            with self._c.cursor() as k:
                k.execute("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s", (self.db,))
                names = [r[0] for r in k.fetchall()]
            mm = re.search(r"name\s*=\s*(\?|'(\w+)')", s, flags=re.I)
            if mm: names = [n for n in names if n == (params[0] if mm.group(1) == '?' else mm.group(2))]
            return Cursor([Row(['name'], (n,), {'name': 0}) for n in names])
        if re.match(r'CREATE\s+TABLE\b', s, flags=re.I):
            s = _create_table(s); params = ()
            return self._run(s, params, raw=True)
        m = re.match(r'CREATE\s+(UNIQUE\s+)?INDEX\s+(IF\s+NOT\s+EXISTS\s+)?(\w+)\s+ON\s+(\w+)\s*\(([^)]*)\)', s, flags=re.I)
        if m:
            types = {c[0]: c[1].lower() for c in self._columns(m.group(4))}
            cols = []
            for c in m.group(5).split(','):
                c = c.strip().strip('`"')
                cols.append('`%s`(64)' % c if 'text' in types.get(c, '') else '`%s`' % c)
            st = 'CREATE %sINDEX IF NOT EXISTS `%s` ON `%s` (%s)' % (m.group(1) or '', m.group(3), m.group(4), ', '.join(cols))
            return self._run(st, (), raw=True)
        m = re.match(r'ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)\s+(.*)$', s, flags=re.I | re.S)
        if m:
            return self._run('ALTER TABLE `%s` ADD COLUMN `%s` %s' % (m.group(1), m.group(2), _coltype(m.group(3))), (), raw=True)
        if re.match(r'(BEGIN|COMMIT|END)\b', s, flags=re.I): return Cursor()
        return self._run(_dml(s), tuple(params))

    def _run(self, sql, params, raw=False):
        try:
            with self._c.cursor() as k:
                if raw: k.execute(sql)
                else: k.execute(sql, params)
                rows = []
                if k.description:
                    keys = [d[0] for d in k.description]; idx = {n: i for i, n in enumerate(keys)}
                    rows = [Row(keys, tuple(_val(v) for v in r), idx) for r in k.fetchall()]
                return Cursor(rows, k.lastrowid, k.rowcount, k.description)
        except pymysql.err.IntegrityError as e:
            raise sqlite3.IntegrityError(str(e))
        except (pymysql.err.OperationalError, pymysql.err.ProgrammingError, pymysql.err.InternalError) as e:
            code = e.args[0] if e.args else 0
            if code in (2006, 2013):                     # lost connection: reconnect once
                self._c = _server(self.db); return self._run(sql, params, raw)
            if code == 1060: raise sqlite3.OperationalError('duplicate column name: ' + str(e))
            raise sqlite3.OperationalError(str(e))
        except pymysql.err.DataError as e:
            raise sqlite3.IntegrityError(str(e))


def _split_statements(script):
    out, cur, q = [], '', False
    for ch in script:
        if ch == "'": q = not q
        if ch == ';' and not q:
            if cur.strip(): out.append(cur.strip())
            cur = ''
        else: cur += ch
    if cur.strip(): out.append(cur.strip())
    return out
