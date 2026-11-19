import copy
import json
import sqlite3

from .secrets import SecretVault


class ConfigurationConflict(ValueError):
    pass


class SettingsStore:
    def __init__(self, settings):
        self.settings=settings
        self.directory=settings.system_db_path.parent/'integrations'
        self.directory.mkdir(parents=True,exist_ok=True)
        self.path=self.directory/'settings.db'
        self.vault=SecretVault(self.directory/'keys')
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS settings (kind TEXT PRIMARY KEY, version INTEGER NOT NULL, payload TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')

    def connect(self):
        return sqlite3.connect(self.path,timeout=30)

    def defaults(self,kind):
        s=self.settings
        if kind=='qcc':
            return dict(enabled=bool(s.qcc_api_key.get_secret_value() and s.qcc_secret_key.get_secret_value()),
                api_key=self.vault.seal(s.qcc_api_key.get_secret_value()),secret_key=self.vault.seal(s.qcc_secret_key.get_secret_value()),
                timeout_seconds=s.qcc_timeout_seconds,max_pages=s.qcc_max_pages,cache_ttl_days=s.enterprise_cache_ttl_days)
        external=dict(name='外部模型',base_url=s.llm_base_url,model=s.llm_model,
            api_key=self.vault.seal(s.llm_api_key),timeout_seconds=s.llm_timeout_seconds,concurrency=1,allow_http=False)
        active=dict(source='external',external=copy.deepcopy(external)) if s.llm_provider=='openai_compatible' and s.llm_base_url else None
        return dict(source='external' if active else 'local',external=external,auto_start=False,active=active)

    def read(self,kind):
        with self.connect() as db:
            row=db.execute('SELECT version,payload FROM settings WHERE kind=?',(kind,)).fetchone()
        return (row[0],json.loads(row[1])) if row else (0,self.defaults(kind))

    def save(self,kind,version,payload):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT version FROM settings WHERE kind=?',(kind,)).fetchone()
            current=row[0] if row else 0
            if current!=version:raise ConfigurationConflict('配置已更新，请刷新后重新编辑')
            db.execute('INSERT OR REPLACE INTO settings VALUES (?,?,?)',(kind,current+1,json.dumps(payload,ensure_ascii=False)))
        return current+1

    @staticmethod
    def public_config(value):
        result=copy.deepcopy(value)
        for key in ('api_key','secret_key'):
            if key in result:result[key+'_set']=bool(result.pop(key))
        return result

    def models(self):
        version,data=self.read('models')
        active=data.get('active')
        return dict(version=version,source=data['source'],sources=['local','external'],
            external=self.public_config(data['external']),auto_start=data['auto_start'],
            active_source=active['source'] if active else None,
            active_deployment_id=active.get('deployment_id') if active else None,
            active_model=(active.get('external',{}).get('model') or active.get('model_name','')) if active else '',
            origin='saved' if version else 'environment')

    def qcc(self):
        version,data=self.read('qcc')
        return dict(version=version,**self.public_config(data))

    def merge_secret(self,previous,incoming,key,clear=False):
        return '' if clear else self.vault.seal(incoming) if incoming else previous.get(key,'')

    def task(self,identifier,value=None):
        with self.connect() as db:
            if value is not None:
                db.execute('INSERT OR REPLACE INTO tasks VALUES (?,?)',(identifier,json.dumps(value,ensure_ascii=False)))
                return value
            row=db.execute('SELECT payload FROM tasks WHERE id=?',(identifier,)).fetchone()
        return json.loads(row[0]) if row else None

    def tasks(self):
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute('SELECT payload FROM tasks ORDER BY rowid DESC LIMIT 30')]
