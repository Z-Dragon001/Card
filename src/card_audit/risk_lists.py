from __future__ import annotations

import sqlite3
import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from card_audit.normalization import compact, identifier, text

KINDS = {'USER','REGION','COMPANY'}


class RiskListStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self._connect() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS risk_list_settings(kind TEXT PRIMARY KEY,enabled INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS risk_entries(
                    id TEXT PRIMARY KEY,kind TEXT NOT NULL,subject TEXT NOT NULL,category TEXT NOT NULL,
                    identifier TEXT NOT NULL,match_key TEXT NOT NULL,reason TEXT NOT NULL,enabled INTEGER NOT NULL,
                    updated_at TEXT NOT NULL,UNIQUE(kind,match_key));
                CREATE TABLE IF NOT EXISTS rule_overrides(
                    rule_id TEXT PRIMARY KEY,enabled INTEGER NOT NULL,priority TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS risk_imports(
                    id TEXT PRIMARY KEY,kind TEXT NOT NULL,row_count INTEGER NOT NULL,created_at TEXT NOT NULL);
            ''')
            c.executemany('INSERT OR IGNORE INTO risk_list_settings VALUES (?,1)',[(k,) for k in sorted(KINDS)])
            if 'threshold_json' not in {r['name'] for r in c.execute('PRAGMA table_info(rule_overrides)')}:
                c.execute('ALTER TABLE rule_overrides ADD COLUMN threshold_json TEXT')

    @contextmanager
    def _connect(self):
        c=sqlite3.connect(self.path,timeout=30); c.row_factory=sqlite3.Row
        c.execute('PRAGMA journal_mode=WAL')
        try:
            with c:yield c
        finally:c.close()

    @staticmethod
    def _kind(kind):
        if kind not in KINDS:
            raise ValueError('名单分类必须为 USER、REGION 或 COMPANY')

    def list(self,kind,query='',enabled=None):
        self._kind(kind)
        with self._connect() as c:
            active=bool(c.execute('SELECT enabled FROM risk_list_settings WHERE kind=?',(kind,)).fetchone()[0])
            rows=[dict(r) for r in c.execute('SELECT * FROM risk_entries WHERE kind=? ORDER BY updated_at DESC,id',(kind,))]
        for row in rows: row['enabled']=bool(row['enabled'])
        filtered=[r for r in rows if (enabled is None or r['enabled']==enabled)
                  and (not query or query.lower() in ' '.join(str(v) for v in r.values()).lower())]
        return dict(enabled=active,items=filtered,total=len(filtered),all_count=len(rows),
                    active_count=sum(r['enabled'] for r in rows),updated_at=max((r['updated_at'] for r in rows),default=''))

    def set_enabled(self,kind,enabled):
        self._kind(kind)
        with self._connect() as c:
            c.execute('UPDATE risk_list_settings SET enabled=? WHERE kind=?',(int(enabled),kind))
        return self.list(kind)

    def _validate(self,kind,row):
        self._kind(kind)
        subject=text(row.get('subject'))
        value=identifier(row.get('identifier'))
        if not subject:
            raise ValueError('名单主体不能为空')
        if kind != 'REGION' and not value:
            raise ValueError('用户证件号或公司信用代码不能为空')
        if kind == 'COMPANY' and len(value) != 18:
            raise ValueError('统一社会信用代码必须为18位')
        key=compact(subject) if kind=='REGION' else value
        if kind=='REGION' and not key:
            raise ValueError('地区主体不能仅包含空格或标点')
        enabled=row.get('enabled',True)
        if enabled is None or enabled=='':enabled=True
        if isinstance(enabled,str):
            if enabled not in {'true','false','1','0','启用','停用','ACTIVE','INACTIVE'}:
                raise ValueError('启用状态必须为启用/停用或 true/false')
            enabled=enabled in {'true','1','启用','ACTIVE'}
        return (subject,text(row.get('category')),value,key,text(row.get('reason')),int(bool(enabled)))

    def _write(self,c,kind,values):
        subject,category,value,key,reason,enabled=values
        existing=c.execute('SELECT id FROM risk_entries WHERE kind=? AND match_key=?',(kind,key)).fetchone()
        item_id=existing['id'] if existing else str(uuid.uuid4())
        c.execute('''INSERT INTO risk_entries VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(kind,match_key) DO UPDATE SET subject=excluded.subject,category=excluded.category,
            identifier=excluded.identifier,reason=excluded.reason,enabled=excluded.enabled,updated_at=excluded.updated_at''',
            (item_id,kind,subject,category,value,key,reason,enabled,datetime.now(UTC).isoformat()))
        row=dict(c.execute('SELECT * FROM risk_entries WHERE id=?',(item_id,)).fetchone())
        row['enabled']=bool(row['enabled'])
        return row

    def upsert(self,kind,row):
        values=self._validate(kind,row)
        with self._connect() as c:
            return self._write(c,kind,values)

    def update(self,kind,item_id,changes):
        with self._connect() as c:
            row=c.execute('SELECT * FROM risk_entries WHERE id=? AND kind=?',(item_id,kind)).fetchone()
            if not row: raise KeyError('名单记录不存在')
            data={**dict(row),**changes}
            validated=self._validate(kind,data)
            duplicate=c.execute('SELECT id FROM risk_entries WHERE kind=? AND match_key=? AND id<>?',
                                (kind,validated[3],item_id)).fetchone()
            if duplicate:raise ValueError('相同主体标识已存在，请编辑已有记录')
            # A key change must retain the identity and reject collisions.
            c.execute('UPDATE risk_entries SET subject=?,category=?,identifier=?,match_key=?,reason=?,enabled=?,updated_at=? WHERE id=?',
                      (*validated,datetime.now(UTC).isoformat(),item_id))
        return {**data,'enabled':bool(validated[-1])}

    def delete(self,kind,item_id):
        self._kind(kind)
        with self._connect() as c:
            return c.execute('DELETE FROM risk_entries WHERE kind=? AND id=?',(kind,item_id)).rowcount > 0

    def import_rows(self,kind,rows):
        if not rows: raise ValueError('文件没有有效名单记录')
        validated=[]
        for index,row in enumerate(rows,2):
            try: validated.append(self._validate(kind,row))
            except ValueError as exc: raise ValueError(f'第{index}行：{exc}') from exc
        with self._connect() as c:
            for values in validated: self._write(c,kind,values)
            c.execute('INSERT INTO risk_imports VALUES (?,?,?,?)',
                      (str(uuid.uuid4()),kind,len(validated),datetime.now(UTC).isoformat()))
        return {'imported':len(validated),'total':self.list(kind)['total']}

    def match(self,kind,value):
        if not text(value): return []
        data=self.list(kind)
        if not data['enabled']: return []
        key=compact(value) if kind=='REGION' else identifier(value)
        return [r for r in data['items'] if r['enabled'] and r['match_key'] and
                ((r['match_key'] in key) if kind=='REGION' else (r['match_key']==key))]

    def rule_overrides(self):
        with self._connect() as c:
            return {r['rule_id']:dict(r) for r in c.execute('SELECT * FROM rule_overrides')}

    def policy_inputs(self):
        with self._connect() as c:
            c.execute('BEGIN')
            overrides={r['rule_id']:dict(r) for r in c.execute('SELECT * FROM rule_overrides')}
            settings={r['kind']:bool(r['enabled']) for r in c.execute('SELECT * FROM risk_list_settings')}
            entries=[dict(r) for r in c.execute('SELECT * FROM risk_entries ORDER BY kind,match_key')
                     if r['enabled'] and settings.get(r['kind'])]
        return overrides, entries

    def save_rule(self,rule_id,enabled,priority,threshold=None):
        with self._connect() as c:
            c.execute('INSERT OR REPLACE INTO rule_overrides (rule_id,enabled,priority,updated_at,threshold_json) VALUES (?,?,?,?,?)',
                      (rule_id,int(enabled),str(priority),datetime.now(UTC).isoformat(),json.dumps(threshold) if threshold else None))
