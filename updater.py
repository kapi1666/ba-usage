# -*- coding: utf-8 -*-
"""Data pipeline for the Blue Archive student usage site.

* compute_db()      : one Plana Stats DuckDB -> raid blocks + per-student stats
* merge()           : fold a computed raid into the site dataset (data.js)
* update_site()     : fetch the upstream manifest, download new JP databases, merge
* rebuild_from_dir(): full rebuild from a local folder of databases

“只当助战 / 完全不用该学生”按整期（大决战三个护甲合起来）判定，
阵容则列出该玩家这一期每一支护甲的队伍。
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

TERRAIN = {'Indoor': '室内', 'Outdoor': '室外', 'Street': '市街', 'Urban': '市街'}
ARMOR = {'Heavy': '重装甲', 'Light': '轻装甲', 'Special': '特殊装甲', 'Elastic': '弹力装甲'}
ARMOR_RANK = {'Heavy': 0, 'Light': 1, 'Special': 2, 'Elastic': 3, '': -1}
BRACKETS = ['1-20000名', '1-1000名', '1-100名', 'Lunatic难度']
BR_RANK = {b: i for i, b in enumerate(BRACKETS)}

MANIFEST_URL = 'https://d10ckrrtuobdz8.cloudfront.net/v2/manifest.json'
CDN_BASE = 'https://d10ckrrtuobdz8.cloudfront.net/v2/'
SERVER = 'JP'


def terrain_cn(t):
    parts = [TERRAIN.get(p.strip(), p.strip()) for p in str(t).split(',') if p.strip()]
    return '/'.join(dict.fromkeys(parts))


def raid_meta(meta):
    t = terrain_cn(meta.get('terrain'))
    kind = 'GA' if str(meta.get('type', '')).startswith('Grand') else 'TA'
    if kind == 'GA':
        title = f"大决战 {meta.get('season')} {meta.get('label')}"
        sub = f"{ARMOR.get(meta.get('armor'), meta.get('armor'))} · {t} · {meta.get('date')}"
    else:
        title = f"总力战 {meta.get('season')} {meta.get('label')}"
        sub = f"{t} · {meta.get('date')}"
    return kind, title, sub


def season_finished(meta, now=None):
    """这一期是否已经结束（没结束的属于 live 数据，先不收录）。"""
    now = now or datetime.now(timezone.utc)
    end = meta.get('end_at') or meta.get('end_date')
    dt = None
    if end:
        s = str(end).strip()
        if len(s) == 8 and s.isdigit():
            dt = datetime.strptime(s, '%Y%m%d').replace(hour=12, tzinfo=timezone.utc)
        else:
            try:
                dt = datetime.fromisoformat(s)
            except ValueError:
                dt = None
    if dt is None:
        d = meta.get('date')
        if not d:
            return True
        dt = datetime.strptime(str(d), '%Y%m%d').replace(hour=12, tzinfo=timezone.utc) + timedelta(days=7)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return now >= dt


def _round(x, n):
    return round(float(x), n)


def _team_rows(teams, cap=3):
    """{runid: [(slot, sid), ...]} -> [[sid,...], ...]（每个 runid 是一支 6 人队）"""
    out, seen = [], set()
    for _, rows in sorted(teams.items()):
        if not rows:
            continue
        t = tuple(sid for _, sid in sorted(rows))
        if t in seen:
            continue
        seen.add(t)
        out.append(list(t))
        if len(out) >= cap:
            break
    return out


# ------------------------------------------------------------------ 阵容参考

def _conditions(con, runs_t, stud_t, rank_t, sids):
    """返回 {sid: (rank, crunid)} for 'a'(只当助战) 和 'w'(完全不用)。"""
    if not sids:
        return {'a': {}, 'w': {}}
    idlist = ','.join(str(int(x)) for x in sids)

    assist_best = {}
    for sid, rank, crunid in con.sql(f"""
        WITH a AS (
            SELECT r.crunid, min(k.rank) AS rank, s.sid, bool_and(s.assist) AS oa
            FROM {stud_t} s JOIN {runs_t} r USING(runid) JOIN {rank_t} k USING(crunid)
            WHERE s.sid IN ({idlist})
            GROUP BY r.crunid, s.sid
        )
        SELECT sid, min(rank), arg_min(crunid, rank) FROM a WHERE oa GROUP BY sid
    """).fetchall():
        assist_best[int(sid)] = (int(rank), int(crunid))

    rank_of = dict((int(c), int(r)) for c, r in
                   con.sql(f"SELECT k.crunid, k.rank FROM {rank_t} k "
                           f"WHERE k.crunid IN (SELECT DISTINCT crunid FROM {runs_t})").fetchall())
    order = sorted(rank_of.items(), key=lambda kv: kv[1])

    absent = {}
    pending = set(int(x) for x in sids)
    idx, chunk = 0, 200
    while pending and idx < len(order):
        part = order[idx:idx + chunk]
        ids = ','.join(str(c) for c, _ in part)
        pres = {}
        for crunid, sid in con.sql(
                f"SELECT DISTINCT r.crunid, s.sid FROM {stud_t} s JOIN {runs_t} r USING(runid) "
                f"WHERE r.crunid IN ({ids})").fetchall():
            pres.setdefault(int(crunid), set()).add(int(sid))
        for crunid, rank in part:
            if not pending:
                break
            have = pres.get(crunid)
            if have is None:          # 这名玩家没有该护甲的数据
                continue
            for sid in [x for x in pending if x not in have]:
                absent[sid] = (rank, crunid)
                pending.discard(sid)
        idx += chunk
    return {'a': assist_best, 'w': absent}


def _run_teams(con, runs_t, stud_t, armor, crunids):
    """crunid -> [[armor, [sid,...]], ...]"""
    if not crunids:
        return {}
    ids = ','.join(str(c) for c in crunids)
    per = {}
    for crunid, runid, slot, sid in con.sql(
            f"SELECT r.crunid, r.runid, s.slot, s.sid FROM {stud_t} s "
            f"JOIN {runs_t} r USING(runid) WHERE r.crunid IN ({ids})").fetchall():
        per.setdefault(int(crunid), {}).setdefault(int(runid), []).append((int(slot), int(sid)))
    return {c: [[armor, t] for t in _team_rows(teams)] for c, teams in per.items()}


# ------------------------------------------------------------------ 计算一期

def compute_db(path, meta, unf_path=None):
    """Return (raids, stats) for one database file.

    大决战的护甲排名必须用「完整榜单」算：官方 unfiltered_runs.parquet 里是一整张
    榜（JP 约 26 万人），而 .db 里的 complete_runs 只有抓到队伍的 3~4 万人，
    若在 .db 内部排名会整体前移（S37 弹力甲 12450 vs 真实 12848）。
    """
    import duckdb
    con = duckdb.connect(path, read_only=True)
    tables = set(t for (t,) in con.sql("show tables").fetchall())
    is_ta = 'students' in tables
    if is_ta:
        pairs = [('runs', 'students', '')]
    else:
        pairs = sorted((f'runs_{a}', f'students_{a}', a) for t in tables
                       if t.startswith('students_') for a in [t[len('students_'):]])

    # 大决战：每种护甲各有一份“该护甲分数排名”，分段按它来
    rank_tables = {}
    if not is_ta and unf_path:
        con.sql(f"CREATE OR REPLACE TEMP TABLE unf AS SELECT * FROM read_parquet('{unf_path}')")
        # 三甲总分排名（榜单里的 rank 列就是总分名次），大决战的 1-20000 档用它
        con.sql("CREATE OR REPLACE TEMP TABLE rk_total AS SELECT crunid, rank FROM unf WHERE rank IS NOT NULL AND rank > 0")
        rank_tables['rk_total'] = 'rk_total'
    for t in pairs:
        armor = t[2]
        if not armor:
            rank_tables[''] = 'complete_runs'
            continue
        col = f'{armor}_point'
        if not is_ta and unf_path:
            con.sql(f"CREATE OR REPLACE TEMP TABLE rk_{armor} AS "
                    f"SELECT crunid, row_number() OVER (ORDER BY {col} DESC, rank ASC) AS rank "
                    f"FROM unf WHERE {col} IS NOT NULL")
        else:
            con.sql(f"CREATE OR REPLACE TEMP TABLE rk_{armor} AS "
                    f"SELECT crunid, row_number() OVER (ORDER BY {col} DESC, point DESC) AS rank "
                    f"FROM complete_runs WHERE {col} IS NOT NULL")
        rank_tables[armor] = f'rk_{armor}'

    raids = {}
    stats = {}
    for runs_t, stud_t, armor in pairs:
        rank_t = rank_tables[armor]

        lun = None
        if is_ta and 'difficulty_stats' in tables:
            row = con.sql("SELECT start_rank, end_rank FROM difficulty_stats "
                          "WHERE lower(difficulty_level)='lunatic'").fetchall()
            if row:
                lun = (int(row[0][0]), int(row[0][1]))

        ranges = [('1-20000名', 1, 20000), ('1-1000名', 1, 1000), ('1-100名', 1, 100)]
        if lun:
            ranges.append(('Lunatic难度', lun[0], lun[1]))

        key = f"{meta['db']}|{armor}"
        kind, title, sub = raid_meta(dict(meta, armor=armor))

        per_sid = {}
        for label, lo, hi in ranges:
            # 大决战的 1-20000 档改用「三甲总分前 20000 名」取样；
            # 1-1000 / 1-100 仍然是「该护甲自己的前 1000 / 100 名」。
            src = rank_t
            if (not is_ta) and label == '1-20000名' and 'rk_total' in rank_tables:
                src = 'rk_total'
            nominal = int(con.sql(f"SELECT count(*) FROM {src} WHERE rank BETWEEN {lo} AND {hi}").fetchall()[0][0] or 0)
            # 分母：该分段里真正抓到队伍记录的人数（没队伍的人无法判断用没用）
            with_team = int(con.sql(f"SELECT count(DISTINCT k.crunid) FROM {src} k "
                                    f"WHERE k.rank BETWEEN {lo} AND {hi} "
                                    f"AND k.crunid IN (SELECT crunid FROM {runs_t})").fetchall()[0][0] or 0)
            denom = with_team
            if denom == 0:
                continue
            rows = con.sql(f"""
                SELECT s.sid AS sid,
                       count(DISTINCT k.crunid) AS users,
                       count(DISTINCT CASE WHEN NOT s.assist THEN k.crunid END) AS own_users,
                       count(DISTINCT CASE WHEN s.assist THEN k.crunid END) AS assist_users,
                       sum(CASE WHEN s.build IN ('one','two','three','four','five') THEN 1 ELSE 0 END) AS g0,
                       sum(CASE WHEN s.build='UE30' THEN 1 ELSE 0 END) AS s1,
                       sum(CASE WHEN s.build='UE40' THEN 1 ELSE 0 END) AS s2,
                       sum(CASE WHEN s.build='UE50' THEN 1 ELSE 0 END) AS s3,
                       sum(CASE WHEN s.build='UE60' THEN 1 ELSE 0 END) AS s4
                FROM {stud_t} s JOIN {runs_t} r USING(runid) JOIN {src} k USING(crunid)
                WHERE k.rank BETWEEN {lo} AND {hi}
                GROUP BY 1
            """).fetchall()
            for sid, users, own_users, assist_users, g0, s1, s2, s3, s4 in rows:
                uniq = int(users or 0)          # 去重后的使用人数
                own = int(own_users or 0)
                assist = int(assist_users or 0)
                users = own + assist           # 自出 + 借取 各算一次，可能超过分母
                if users == 0 or uniq == 0:
                    continue
                tot = (g0 or 0) + (s1 or 0) + (s2 or 0) + (s3 or 0) + (s4 or 0)
                if not tot:
                    continue
                per_sid.setdefault(int(sid), {})[label] = {
                    'b': label,
                    'u': _round(100.0 * users / denom, 2),      # (自出 + 借取) / 玩家数
                    'o': _round(100.0 * own / denom, 2),        # 分段内自出率 = 自出 / 玩家数
                    'p': _round(100.0 * own / uniq, 2),         # 自出占比 = 自出人数 / 使用人数
                    'n': users,
                    'nu': uniq,
                    'no': own,
                    'ns': assist,
                    'd': denom,
                    'dn': nominal,
                    's': [_round(100.0 * (g0 or 0) / tot, 2), _round(100.0 * (s1 or 0) / tot, 2),
                          _round(100.0 * (s2 or 0) / tot, 2), _round(100.0 * (s3 or 0) / tot, 2),
                          _round(100.0 * (s4 or 0) / tot, 2)],
                }

        if not per_sid:
            continue
        have = sorted({b['b'] for v in per_sid.values() for b in v.values()}, key=lambda b: BR_RANK[b])
        zero = {b: {'b': b, 'u': 0.0, 'o': 0.0, 'p': 0.0, 'n': 0, 'nu': 0, 'd': 0, 'dn': 0,
                    's': [0.0, 0.0, 0.0, 0.0, 0.0]} for b in have}
        qual = []
        for sid, brs in per_sid.items():
            mx = max(x['u'] for x in brs.values())
            b100 = brs.get('1-100名')
            if mx > 20.0:
                qual.append((sid, 'full'))
            elif b100 and b100['n'] > 0:
                # 1-100 名不受 20% 门槛限制：只要有人在百名内用过就收录（只展示这一段）
                qual.append((sid, 'only100'))
        if not qual:
            continue

        raids[key] = {'k': key, 'db': meta['db'], 'type': kind, 'season': meta.get('season'),
                      'label': meta.get('label'), 'date': int(meta.get('date') or 0),
                      'start': meta.get('start_at') or '', 'terrain': terrain_cn(meta.get('terrain')),
                      'armor': armor, 'title': title, 'sub': sub}

        qual_sids = [s for s, _ in qual]
        cond = _conditions(con, runs_t, stud_t, rank_t, qual_sids)
        need = set()
        for sid in qual_sids:
            for kind2 in ('a', 'w'):
                hit = cond[kind2].get(sid)
                if hit:
                    need.add(hit[1])
        teams = _run_teams(con, runs_t, stud_t, armor, need)

        for sid, mode in qual:
            # 无论是因为某分段 > 20% 还是仅在百名内出现，都存全部段落的数据
            full = [per_sid[sid].get(b, zero[b]) for b in have]
            out = {'k': key, 'br': full}
            e = {}
            for kind2 in ('a', 'w'):
                hit = cond[kind2].get(sid)
                if hit:
                    e[kind2] = {'r': hit[0], 't': teams.get(hit[1], [])}
            if e:
                out['e'] = e
            stats.setdefault(sid, []).append(out)

    con.close()
    return raids, stats


# ------------------------------------------------------------------ students

def read_students_txt(text):
    out = []
    for line in text.splitlines():
        line = line.rstrip('\n')
        if not line or line.startswith('#'):
            continue
        p = line.split('\t')
        if p[0] == 'Id':
            continue
        try:
            sid = int(p[0])
        except ValueError:
            continue
        out.append({'id': sid, 'name': p[1], 'school': p[2] if len(p) > 2 else '',
                    'star': int(p[3]) if len(p) > 3 and p[3].isdigit() else 0,
                    'armor': p[7] if len(p) > 7 else ''})
    return out


STUDENTS_URL = 'https://yuzutrends.app/txt/en/students.txt'


def base_data(site_dir):
    meta_dir = os.path.join(site_dir, '_meta')
    txt = open(os.path.join(meta_dir, 'students.txt'), encoding='utf-8-sig').read()
    return {
        'meta': {'server': SERVER, 'generatedAt': time.strftime('%Y-%m-%d %H:%M', time.localtime()),
                 'latestDate': 0, 'raidCount': 0, 'blockCount': 0,
                 'source': 'Plana Stats (via Yuzu Trends)'},
        'students': read_students_txt(txt),
        'raids': {},
        'stats': {},
    }


def refresh_students(data, log=print):
    try:
        raw, _ = http_get(STUDENTS_URL, timeout=40)
        lst = read_students_txt(raw.decode('utf-8-sig'))
        if len(lst) >= len(data.get('students') or []):
            data['students'] = lst
            log(f'students refreshed: {len(lst)}')
            return True
    except Exception as e:
        log(f'students refresh skipped: {e}')
    return None


# ------------------------------------------------------------------ 合并 / 读写

def load_data(path):
    with open(path, encoding='utf-8') as f:
        txt = f.read()
    i = txt.index('=')
    j = txt.rindex(';')
    return json.loads(txt[i + 1:j])


def dump_data(data, path):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write('window.BA_DATA=')
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
        f.write(';\n')
    os.replace(tmp, path)
    bump_build(os.path.dirname(os.path.abspath(path)), data)


def bump_build(site_dir, data):
    """把这次生成的版本号写进 index.html，让浏览器不会拿旧的 data.js/app.js。"""
    idx = os.path.join(site_dir, 'index.html')
    stamp = str(((data or {}).get('meta') or {}).get('generatedAt') or '')
    stamp = re.sub(r'[^0-9]', '', stamp)[:12]
    if not stamp or not os.path.exists(idx):
        return
    try:
        with open(idx, encoding='utf-8') as f:
            html = f.read()
        m = re.search(r"window\.BA_BUILD='([^']*)'", html)
        old = m.group(1) if m else None
        if old is not None:
            html = html.replace(f"window.BA_BUILD='{old}'", f"window.BA_BUILD='{stamp}'")
            html = html.replace(f'?v={old}', f'?v={stamp}')
        with open(idx, 'w', encoding='utf-8') as f:
            f.write(html)
    except Exception:
        pass


def resort(data, sid):
    raids = data['raids']
    lst = data['stats'].get(str(sid)) or []
    lst.sort(key=lambda e: (raids[e['k']]['date'], -ARMOR_RANK.get(raids[e['k']]['armor'], 0)), reverse=True)
    if lst:
        data['stats'][str(sid)] = lst


def merge(data, raids, stats):
    for k in raids:
        db = raids[k]['db']
        for sid, lst in data['stats'].items():
            lst[:] = [e for e in lst if not e['k'].startswith(db + '|')]
    for k, v in raids.items():
        data['raids'][k] = v
    touched = set()
    for sid, lst in stats.items():
        cur = data['stats'].setdefault(str(sid), [])
        drop = {e['k'] for e in lst}
        cur[:] = [e for e in cur if e['k'] not in drop]
        cur.extend(lst)
        touched.add(str(sid))
    data['stats'] = {k: v for k, v in data['stats'].items() if v}
    for sid in touched:
        resort(data, sid)
    refresh_meta(data)


def refresh_meta(data):
    raids = data['raids']
    data['meta'].update({
        'generatedAt': time.strftime('%Y-%m-%d %H:%M', time.localtime()),
        'latestDate': max((r['date'] for r in raids.values()), default=0),
        'raidCount': len({r['db'] for r in raids.values()}),
        'blockCount': len(raids),
    })


# ------------------------------------------------------------------ 上游

def http_get(url, timeout=120):
    import urllib.request
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept-Encoding': 'identity'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), dict(r.headers)


def fetch_manifest():
    raw, _ = http_get(MANIFEST_URL)
    return json.loads(raw.decode('utf-8'))


def download_db(db, dest_dir):
    raw, headers = http_get(CDN_BASE + db)
    enc = (headers.get('Content-Encoding') or '').lower()
    if 'br' in enc:
        try:
            import brotli
        except ImportError:
            import brotlicffi as brotli
        raw = brotli.decompress(raw)
    elif 'gzip' in enc:
        import gzip
        raw = gzip.decompress(raw)
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, db.replace('/', '_'))
    with open(dest, 'wb') as f:
        f.write(raw)
    return dest


def unfiltered_name(db):
    """JP/20260916.db -> JP/20260916_unfiltered_runs.parquet"""
    return db[:-3] + '_unfiltered_runs.parquet' if db.endswith('.db') else db


def ensure_unfiltered(meta, dest_dir, log=print):
    """下载（缓存）官方完整榜单 parquet；大决战护甲排名要用它。"""
    rel = meta.get('unfiltered_runs') or unfiltered_name(meta.get('db', ''))
    if not rel:
        return None
    dest = os.path.join(dest_dir, rel.replace('/', '_'))
    if os.path.exists(dest) and os.path.getsize(dest) > 1000:
        return dest
    try:
        raw, headers = http_get(CDN_BASE + rel)
        enc = (headers.get('Content-Encoding') or '').lower()
        if 'br' in enc:
            import brotli
            raw = brotli.decompress(raw)
        elif 'gzip' in enc:
            import gzip
            raw = gzip.decompress(raw)
        os.makedirs(dest_dir, exist_ok=True)
        with open(dest, 'wb') as f:
            f.write(raw)
        log(f'parquet ready: {rel} ({len(raw)} bytes)')
        return dest
    except Exception as e:
        log(f'parquet failed {rel}: {e}')
        return None


def update_site(site_dir, log=print):
    """检查上游，下载并合并新一期（跳过还没结束的期次）。"""
    data_path = os.path.join(site_dir, 'data.js')
    started = time.time()
    data = load_data(data_path)
    manifest = fetch_manifest()
    jp = (manifest.get('databases') or manifest).get(SERVER) or []
    known = {r['db'] for r in data['raids'].values()}
    live = [m for m in jp if m.get('db') and not season_finished(m)]
    new = [m for m in jp if m.get('db') and m['db'] not in known and season_finished(m)]
    log(f'upstream: {len(jp)} JP seasons, local: {len(known)}, new: {len(new)}, live(skip): {len(live)}')
    if not new:
        return {'ok': True, 'added': [], 'checks': len(jp), 'live': [m['db'] for m in live],
                'meta': data['meta'], 'seconds': round(time.time() - started, 1)}
    refresh_students(data, log)
    added = []
    cache = os.path.join(site_dir, '_cache', 'dbs')
    for m in new:
        log(f'downloading {m["db"]} ...')
        path = download_db(m['db'], cache)
        unf = ensure_unfiltered(m, cache, log) if str(m.get('type', '')).startswith('Grand') else None
        raids, stats = compute_db(path, m, unf)
        merge(data, raids, stats)
        added.append({'db': m['db'], 'label': m.get('label'), 'date': m.get('date'),
                      'season': m.get('season'), 'type': m.get('type')})
        log(f'merged {m["db"]}: {len(raids)} blocks')
    dump_data(data, data_path)
    with open(os.path.join(site_dir, '_meta', 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump({'databases': {SERVER: jp}}, f, ensure_ascii=False)
    return {'ok': True, 'added': added, 'checks': len(jp), 'live': [m['db'] for m in live],
            'meta': data['meta'], 'seconds': round(time.time() - started, 1)}


def rebuild_from_dir(dbs_dir, site_dir, log=print):
    """用本地数据库全量重建 data.js（没结束的期次跳过）。"""
    manifest = json.load(open(os.path.join(site_dir, '_meta', 'manifest.json'), encoding='utf-8'))
    jp = (manifest.get('databases') or manifest).get(SERVER) or []
    by_db = {m['db']: m for m in jp if m.get('db')}
    data = base_data(site_dir)
    for fn in sorted(os.listdir(dbs_dir)):
        if not fn.endswith('.db'):
            continue
        server, date = fn[:-3].split('_')
        key = f'{server}/{date}.db'
        m = by_db.get(key)
        if not m:
            continue
        if not season_finished(m):
            log(f'skip live: {key}')
            continue
        try:
            unf = ensure_unfiltered(m, dbs_dir, log) if str(m.get('type', '')).startswith('Grand') else None
            raids, stats = compute_db(os.path.join(dbs_dir, fn), m, unf)
            merge(data, raids, stats)
            log(f'{key}: {len(raids)} blocks')
        except Exception as e:
            log(f'ERR {key}: {e}')
    data['stats'] = {k: v for k, v in data['stats'].items() if v}
    refresh_meta(data)
    dump_data(data, os.path.join(site_dir, 'data.js'))
    return data['meta']


if __name__ == '__main__':
    here = os.path.dirname(os.path.abspath(__file__))
    mode = sys.argv[1] if len(sys.argv) > 1 else '--update'
    if mode == '--rebuild':
        dbs = sys.argv[2] if len(sys.argv) > 2 else os.path.join(here, '..', 'dbs')
        print(rebuild_from_dir(os.path.abspath(dbs), here))
    else:
        print(json.dumps(update_site(here), ensure_ascii=False, indent=1))
