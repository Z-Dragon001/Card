"""Read-only crawler import; preserve source rows and normalize person occurrences."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from zipfile import BadZipFile

from openpyxl import load_workbook

from card_audit.data_sources.excel import HEADER_ALIASES, parse_requested_card_types
from card_audit.models import (ApplicationRecord, BusinessType, DataSourceInfo, OperatorApplicant,
                               OperatorListCompleteness, OperatorRequestState, RequestedCardType)
from card_audit.normalization import identifier, parse_datetime, phone, text

BUSINESS_LABELS = {'新办': BusinessType.NEW, '补办': BusinessType.REPLACE,
                   '注销': BusinessType.CANCEL, '变更': BusinessType.CHANGE}
APPLICATION_STATUSES = ('已处理','受理中','已提交','制卡中','需提供介质','暂存','导入中','退单','强制办结')
HISTORY_STATUSES = {'制卡中','已处理'}
VOLUME_STATUSES = {'已处理','受理中','已提交','制卡中','退单','强制办结'}


class SpiderApplicationDataSource:
    def __init__(self, directory: Path, db_path: Path):
        self.directory, self.db_path = Path(directory), Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._records: list[ApplicationRecord] = []
        self._info = DataSourceInfo(available=False, path=str(self.directory))
        with self._connect() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS import_files (
                    path TEXT PRIMARY KEY, version TEXT NOT NULL, modified_at REAL NOT NULL,
                    row_count INTEGER NOT NULL, imported_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS application_snapshots (
                    source_file TEXT NOT NULL, source_version TEXT NOT NULL,
                    source_sheet TEXT NOT NULL, source_row INTEGER NOT NULL,
                    business_type TEXT NOT NULL, application_no TEXT NOT NULL,
                    observed_at REAL NOT NULL, record_json TEXT NOT NULL,
                    PRIMARY KEY(source_file, source_version, source_sheet, source_row));
                CREATE TABLE IF NOT EXISTS applications (
                    business_type TEXT NOT NULL, application_no TEXT NOT NULL,
                    credit_code TEXT NOT NULL, company_name TEXT NOT NULL, status TEXT NOT NULL,
                    application_time TEXT, company_address TEXT NOT NULL, region_address TEXT NOT NULL,
                    source_version TEXT NOT NULL, record_json TEXT NOT NULL,
                    PRIMARY KEY(business_type, application_no));
                CREATE INDEX IF NOT EXISTS idx_spider_filter ON applications(business_type,status,application_time);
                CREATE INDEX IF NOT EXISTS idx_spider_credit ON applications(credit_code);
                CREATE TABLE IF NOT EXISTS application_people (
                    business_type TEXT NOT NULL, application_no TEXT NOT NULL, role TEXT NOT NULL,
                    sequence INTEGER NOT NULL, name TEXT NOT NULL, person_id TEXT NOT NULL,
                    phone TEXT NOT NULL, card_no TEXT NOT NULL,
                    PRIMARY KEY(business_type,application_no,role,sequence));
                CREATE INDEX IF NOT EXISTS idx_spider_person ON application_people(person_id,role);
                CREATE INDEX IF NOT EXISTS idx_spider_phone ON application_people(phone);
            ''')
        self._load()

    @contextmanager
    def _connect(self):
        c = sqlite3.connect(self.db_path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA journal_mode=WAL')
        try:
            with c:yield c
        finally:c.close()

    @staticmethod
    def _parse_file(path):
        parts = path.stem.split('_')
        if len(parts) < 3 or parts[0] not in BUSINESS_LABELS or parts[1] not in APPLICATION_STATUSES:
            raise ValueError(f'文件名不符合“业务_状态_日期.xlsx”：{path.name}')
        return BUSINESS_LABELS[parts[0]], parts[1]

    def _read(self, path, version, business, status):
        result, warnings = [], []
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in book:
                rows = sheet.iter_rows(values_only=True)
                headers = [str(v).strip() if v is not None else '' for v in next(rows, ())]
                if not any(headers):
                    continue
                required = ['申请单编号', '统一社会信用代码']
                if any(h not in headers for h in required) or not ({'单位名称','企业名称'} & set(headers)):
                    raise ValueError(f'{path.name}/{sheet.title} 缺少申请单编号、信用代码或单位名称列')
                for number, values in enumerate(rows, 2):
                    if not any(text(v) for v in values):
                        continue
                    raw = dict(zip(headers, values))
                    def get(field):
                        return next((raw[a] for a in HEADER_ALIASES[field] if text(raw.get(a))), '')
                    no = identifier(get('application_no'))
                    if not no:
                        warnings.append(f'{path.name}/{sheet.title}:{number} 缺申请单号，未导入')
                        continue
                    row_business = text(get('application_type')).replace('业务','')
                    if row_business and row_business != next(k for k,v in BUSINESS_LABELS.items() if v == business):
                        raise ValueError(f'{path.name}:{number} 业务列与文件名冲突')
                    row_status = text(get('application_status')) or status
                    if row_status not in APPLICATION_STATUSES or row_status != status:
                        raise ValueError(f'{path.name}:{number} 状态列与文件名冲突')
                    data = {field: text(get(field)) for field in HEADER_ALIASES}
                    for field in ('application_time','cancellation_time','established_at'):
                        data[field] = parse_datetime(get(field))
                    for field in ('application_no','unified_social_credit_code','agent_id','legal_person_id'):
                        data[field] = identifier(data[field])
                    for field in ('agent_phone','legal_person_phone'):
                        data[field] = phone(data[field])
                    cards = parse_requested_card_types(data['card_type'])
                    operators, row_warnings = [], []
                    structured = text(raw.get('操作员_JSON'))
                    if structured:
                        try:
                            items = json.loads(structured)
                            if not isinstance(items,list) or any(not isinstance(o,dict) for o in items):
                                raise ValueError('应为对象列表')
                            for seq, o in enumerate(items,1):
                                operators.append(OperatorApplicant(sequence=seq,name=text(o.get('姓名')),
                                    person_id=identifier(o.get('证件号码')),phone=phone(o.get('电话')),
                                    card_no=identifier(o.get('卡号')),document_type=text(o.get('证件类型')),
                                    source_sheet=sheet.title,source_row=number,raw_data=o))
                        except (ValueError,TypeError) as exc:
                            raise ValueError(f'{path.name}:{number} 操作员JSON无效：{exc}') from exc
                    elif any(text(raw.get(k)) for k in ('操作员姓名','操作员证件号码','操作员电话')):
                        # Crawler legacy columns join people with separators; never merge them into one identity.
                        split = lambda v: [text(x) for x in re.split(r'[\n;；、|]+', text(v))]
                        columns = [split(raw.get(k)) for k in ('操作员姓名','操作员证件号码','操作员电话','操作员卡号')]
                        for idx in range(max(map(len,columns))):
                            vals = [col[idx] if idx < len(col) else '' for col in columns]
                            operators.append(OperatorApplicant(sequence=idx+1,name=vals[0],person_id=identifier(vals[1]),
                                phone=phone(vals[2]),card_no=identifier(vals[3]),source_sheet=sheet.title,source_row=number))
                    requested = RequestedCardType.OPERATOR in cards or bool(operators)
                    state = OperatorRequestState.REQUESTED if requested else (
                        OperatorRequestState.NONE if RequestedCardType.LEGAL in cards else OperatorRequestState.UNKNOWN)
                    expected = text(raw.get('操作员数量'))
                    complete = bool(structured) and (not expected or expected == str(len(operators)))
                    completeness = OperatorListCompleteness.COMPLETE if (complete or state == OperatorRequestState.NONE) else OperatorListCompleteness.PARTIAL
                    if requested and not complete:
                        row_warnings.append('操作员明细或数量尚未完整核验')
                    if get('application_time') and data['application_time'] is None:
                        row_warnings.append('申请时间格式无法识别')
                    if operators:
                        data.update(operator_name=operators[0].name,operator_id=operators[0].person_id,
                                    operator_phone=operators[0].phone,operator_card_no=operators[0].card_no)
                    data['application_status'] = row_status
                    result.append(ApplicationRecord(**data,business_type=business,
                        record_id=f'{business.value}:{no}',requested_card_types=cards,operators=operators,
                        operator_request_state=state,operator_list_completeness=completeness,
                        company_address_region=text(raw.get('企业地址（含省市区）')) or data['company_address'],
                        source_file=path.name,source_sheet=sheet.title,source_row=number,source_version=version,
                        raw_data=raw,data_warnings=row_warnings))
        finally:
            book.close()
        return result,warnings

    def refresh(self, force=False, business_type=None):
        with self._lock:
            if not self.directory.exists():
                self._info.warnings = [f'爬虫数据目录不存在：{self.directory}']
                return self.info(business_type)
            files = sorted(p for p in self.directory.glob('*.xlsx') if not p.name.startswith('~$'))
            warnings, versions, imports = [], [], []
            try:
                with self._connect() as c:
                    for path in files:
                        business,status = self._parse_file(path)
                        version = hashlib.sha256(path.read_bytes()).hexdigest()
                        modified=path.stat().st_mtime
                        versions.append(path.name+version+str(path.stat().st_mtime_ns))
                        old = c.execute('SELECT version,modified_at FROM import_files WHERE path=?',(path.name,)).fetchone()
                        if old and old['version'] == version:
                            if old['modified_at'] != modified:
                                c.execute('UPDATE import_files SET modified_at=? WHERE path=?',(modified,path.name))
                                c.execute('UPDATE application_snapshots SET observed_at=? WHERE source_file=? AND source_version=?',
                                          (modified,path.name,version))
                            continue
                        records, notes = self._read(path,version,business,status)
                        warnings.extend(notes)
                        imports.append((path,version,records))
                    for path,version,records in imports:
                        observed = path.stat().st_mtime
                        c.execute('INSERT OR REPLACE INTO import_files VALUES (?,?,?,?,?)',
                                  (path.name,version,observed,len(records),datetime.now(UTC).isoformat()))
                        for r in records:
                            c.execute('INSERT OR IGNORE INTO application_snapshots VALUES (?,?,?,?,?,?,?,?)',
                                (path.name,version,r.source_sheet,r.source_row,r.business_type.value,r.application_no,observed,r.model_dump_json()))
                    # Keep snapshots as provenance. Removed files no longer contribute to current applications.
                    active = {p.name for p in files}
                    for row in c.execute('SELECT path FROM import_files').fetchall():
                        if row['path'] not in active:
                            c.execute('DELETE FROM import_files WHERE path=?',(row['path'],))
                    rows = c.execute('''SELECT s.* FROM application_snapshots s JOIN import_files f
                        ON s.source_file=f.path AND s.source_version=f.version
                        ORDER BY f.modified_at,s.source_file,s.source_sheet,s.source_row''').fetchall()
                    latest = {}
                    for row in rows:
                        latest[(row['business_type'],row['application_no'])] = ApplicationRecord.model_validate_json(row['record_json'])
                    c.execute('DELETE FROM applications'); c.execute('DELETE FROM application_people')
                    for r in latest.values():
                        c.execute('INSERT INTO applications VALUES (?,?,?,?,?,?,?,?,?,?)',
                            (r.business_type.value,r.application_no,r.unified_social_credit_code,r.company_name,
                             r.application_status,r.application_time.isoformat() if r.application_time else None,
                             r.company_address,r.company_address_region,r.source_version,r.model_dump_json()))
                        people = [('AGENT',0,r.agent_name,r.agent_id,r.agent_phone,''),
                                  ('LEGAL',0,r.legal_person_name,r.legal_person_id,r.legal_person_phone,r.legal_card_no)]
                        people += [('OPERATOR',o.sequence,o.name,o.person_id,o.phone,o.card_no) for o in r.operators]
                        c.executemany('INSERT INTO application_people VALUES (?,?,?,?,?,?,?,?)',
                                      [(r.business_type.value,r.application_no,*p) for p in people])
                self._load()
                self._info = DataSourceInfo(available=bool(files),path=str(self.directory),
                    source_version=hashlib.sha256('|'.join(versions).encode()).hexdigest(),
                    record_count=len(self._records),warnings=warnings,
                    modified_at=datetime.fromtimestamp(max((p.stat().st_mtime for p in files),default=0),UTC))
            except (OSError, ValueError, BadZipFile) as exc:
                self._info.warnings = [f'导入失败，保留上次成功数据：{exc}']
                raise ValueError(self._info.warnings[0]) from exc
            return self.info(business_type)

    def _load(self):
        with self._connect() as c:
            self._records = [ApplicationRecord.model_validate_json(row['record_json']) for row in c.execute('SELECT record_json FROM applications')]
        if self._records:
            self._info.available = True
            self._info.record_count = len(self._records)

    def info(self,business_type=None):
        info = self._info.model_copy(deep=True)
        if business_type is not None:
            info.business_type = business_type
            info.record_count = sum(r.business_type == business_type for r in self._records)
        return info

    def infos(self):
        return {kind:self.info(kind) for kind in BusinessType}

    def list_applications(self,query='',page=1,page_size=50,application_status='',date_from=None,date_to=None,business_type=BusinessType.NEW):
        if date_from and date_to and date_from > date_to:
            raise ValueError('开始日期不能晚于结束日期')
        q = text(query).lower()
        with self._lock:
            rows = [r for r in self._records if (business_type is None or r.business_type == business_type)
                    and (not application_status or r.application_status == application_status)
                    and (not date_from or (r.application_time and r.application_time.date() >= date_from))
                    and (not date_to or (r.application_time and r.application_time.date() <= date_to))
                    and (not q or q in ' '.join([r.application_no,r.company_name,r.unified_social_credit_code,r.agent_name,*[o.name for o in r.operators]]).lower())]
            rows.sort(key=lambda r:(r.application_time or datetime.min,r.application_no),reverse=True)
            return [r.model_copy(deep=True) for r in rows[(page-1)*page_size:page*page_size]],len(rows)

    def get_application(self,application_no,business_type=BusinessType.NEW):
        with self._lock:
            for r in self._records:
                if r.application_no == identifier(application_no) and r.business_type == business_type:
                    return r.model_copy(deep=True)
        raise KeyError(f'申请单不存在：{application_no}')

    def get_applications(self,application_nos,business_type=BusinessType.NEW):
        return [self.get_application(n,business_type) for n in application_nos]

    def get_all_for_analysis(self,business_type=None):
        with self._lock:
            return [r.model_copy(deep=True) for r in self._records if business_type is None or r.business_type == business_type]
