"""Copy the portal's SQLite files into MariaDB, then check that every table matches.

    PORTAL_DB=mysql://portal:PASS@localhost/portal_  python3 migrate_mysql.py /var/lib/24portal [--fresh]

- master.db -> portal_master, companies/<n>.db -> portal_c<n>
- tables are created from the exact SQLite table definitions (same columns, same order)
- --fresh drops the portal_* tables first (for a re-run); without it, a database that already has tables is refused
- the SQLite files are only read, never changed
Exit code 0 only if every table has the same rows and the same totals in every number column.
"""
import os, sys, sqlite3, glob, re
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import dbx

if not dbx.MYSQL: sys.exit('set PORTAL_DB=mysql://user:pass@localhost/portal_ first')
src = sys.argv[1] if len(sys.argv) > 1 else '/var/lib/24portal'
fresh = '--fresh' in sys.argv
files = [os.path.join(src, 'master.db')] + sorted(glob.glob(os.path.join(src, 'companies', '*.db')), key=lambda p: int(re.findall(r'\d+', os.path.basename(p))[0]))
ok = True

for path in files:
    name = dbx.dbname(path)
    s = sqlite3.connect('file:%s?mode=ro' % path, uri=True); s.row_factory = sqlite3.Row
    m = dbx.Conn(name)
    with m._c.cursor() as k:
        k.execute('SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s', (name,))
        have = [r[0] for r in k.fetchall()]
        if have and not fresh: sys.exit('%s already has tables; use --fresh to replace them' % name)
        k.execute('SET FOREIGN_KEY_CHECKS=0')
        for t in have: k.execute('DROP TABLE `%s`' % t)
    tables = s.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
    print('==', os.path.basename(path), '->', name, '(%d tables)' % len(tables))
    for t in tables:
        m.execute(t['sql'])                                   # translated by dbx (types, keys, quoting)
        cols = [r[1] for r in s.execute('PRAGMA table_info("%s")' % t['name'])]
        rows = s.execute('SELECT * FROM "%s"' % t['name']).fetchall()
        if rows:
            sql = 'INSERT INTO `%s` (%s) VALUES (%s)' % (t['name'], ','.join('`%s`' % c for c in cols), ','.join(['%s'] * len(cols)))
            with m._c.cursor() as k:
                for i in range(0, len(rows), 500):
                    k.executemany(sql, [tuple(r) for r in rows[i:i + 500]])
        # check: row count and the total of every number column
        n_s = len(rows)
        with m._c.cursor() as k:
            k.execute('SELECT COUNT(*) FROM `%s`' % t['name']); n_m = k.fetchone()[0]
        bad = [] if n_s == n_m else ['rows %d vs %d' % (n_s, n_m)]
        for c in cols:
            vals = [r[c] for r in rows if isinstance(r[c], (int, float)) and not isinstance(r[c], bool)]
            if not vals: continue
            with m._c.cursor() as k:
                k.execute('SELECT SUM(`%s`) FROM `%s`' % (c, t['name'])); tot = k.fetchone()[0]
            if abs(float(tot or 0) - float(sum(vals))) > 0.005: bad.append('%s total %s vs %s' % (c, sum(vals), tot))
        print('   %-24s %5d rows  %s' % (t['name'], n_s, 'OK' if not bad else 'MISMATCH ' + '; '.join(bad)))
        ok = ok and not bad
    for ix in s.execute("SELECT sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL").fetchall():
        m.execute(ix['sql'])
    # carry the auto-increment counters forward so new rows never reuse an old number
    with m._c.cursor() as k:
        for t in tables:
            try:
                k.execute('SELECT MAX(id) FROM `%s`' % t['name']); mx = k.fetchone()[0]
                if mx: k.execute('ALTER TABLE `%s` AUTO_INCREMENT=%d' % (t['name'], int(mx) + 1))
            except Exception: pass
        k.execute('SET FOREIGN_KEY_CHECKS=1')
    s.close(); m.close()

print('\nALL TABLES MATCH' if ok else '\nSOME TABLES DO NOT MATCH — do not switch')
sys.exit(0 if ok else 1)
