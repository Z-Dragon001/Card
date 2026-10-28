from datetime import datetime
import json

import pytest
from openpyxl import Workbook

from card_audit.data_sources.spider import SpiderApplicationDataSource
from card_audit.models import BusinessType


def write_spider(path, rows, extra_headers=()):
    book = Workbook()
    sheet = book.active
    headers = ['申请单编号', '统一社会信用代码', '单位名称', '申请卡类型', '申请时间',
               '经办人', '经办人身份证', '经办人电话', '企业地址', '企业地址（含省市区）',
               '法定代表人姓名', '法人身份证号码', '法人电话', '操作员_JSON', '操作员数量', *extra_headers]
    sheet.append(headers)
    for row in rows:
        sheet.append([row.get(h) for h in headers])
    book.save(path)
    book.close()


def test_spider_json_operators_filename_and_idempotent_import(tmp_path):
    directory = tmp_path / 'spider'; directory.mkdir()
    operators = [{'姓名':'操作甲', '证件号码':'P1234567', '电话':'13800000001'},
                 {'姓名':'操作乙', '证件号码':'E8765432', '电话':'13800000002'}]
    write_spider(directory / '新办_已处理_20260901.xlsx', [{
        '申请单编号':'N1','统一社会信用代码':'C1','单位名称':'测试公司',
        '申请卡类型':'法人卡、操作员卡','申请时间':datetime(2026,9,1),
        '操作员_JSON':json.dumps(operators, ensure_ascii=False),'操作员数量':2,
        '企业地址':'将军大道88号园区-610（自主申报）',
        '企业地址（含省市区）':'湖北省 鄂州市 鄂城区 将军大道88号园区-610',
        '冗余原始字段':'保留我'}], ['冗余原始字段'])
    (directory / '~$新办_已处理_20260901.xlsx').write_bytes(b'lock')
    source = SpiderApplicationDataSource(directory, tmp_path / 'business.db')
    assert source.refresh().record_count == 1
    record = source.get_application('N1')
    assert [o.person_id for o in record.operators] == ['P1234567','E8765432']
    assert record.operator_list_completeness == 'COMPLETE'
    assert record.raw_data['冗余原始字段'] == '保留我'
    assert record.application_status == '已处理'
    assert record.company_address_region.startswith('湖北省 鄂州市 鄂城区')
    assert source.refresh(force=True).record_count == 1
    assert source.list_applications(business_type=BusinessType.REPLACE)[1] == 0


def test_spider_new_status_replaces_current_but_keeps_snapshot(tmp_path):
    directory = tmp_path / 'spider'; directory.mkdir()
    row = {'申请单编号':'N1','统一社会信用代码':'C1','单位名称':'测试公司','申请卡类型':'法人卡'}
    write_spider(directory / '新办_已提交_20260901.xlsx', [row])
    source = SpiderApplicationDataSource(directory, tmp_path / 'business.db')
    source.refresh()
    write_spider(directory / '新办_制卡中_20260902.xlsx', [row])
    source.refresh()
    assert source.get_application('N1').application_status == '制卡中'
    assert source.get_application('N1').operator_request_state == 'NONE'
    assert source.info().record_count == 1
    import sqlite3
    with sqlite3.connect(source.db_path) as connection:
        assert connection.execute('SELECT count(*) FROM application_snapshots').fetchone()[0] == 2


def test_invalid_import_preserves_last_good_snapshot(tmp_path):
    directory = tmp_path / 'spider'; directory.mkdir()
    path = directory / '新办_已处理_20260901.xlsx'
    write_spider(path, [{'申请单编号':'N1','单位名称':'测试公司','统一社会信用代码':'C1'}])
    source = SpiderApplicationDataSource(directory, tmp_path / 'business.db')
    source.refresh()
    path.write_bytes(b'broken workbook')
    with pytest.raises(ValueError, match='导入失败'):
        source.refresh(force=True)
    assert source.get_application('N1').company_name == '测试公司'


def test_new_collection_time_updates_unchanged_source_precedence(tmp_path):
    import os
    directory=tmp_path/'spider';directory.mkdir()
    row={'申请单编号':'N1','单位名称':'测试公司','统一社会信用代码':'C1'}
    first=directory/'新办_已提交_20260901.xlsx';second=directory/'新办_制卡中_20260901.xlsx'
    write_spider(first,[row]);write_spider(second,[row])
    os.utime(first,(1000,1000));os.utime(second,(2000,2000))
    source=SpiderApplicationDataSource(directory,tmp_path/'business.db');info=source.refresh()
    assert source.get_application('N1').application_status=='制卡中'
    os.utime(first,(3000,3000))
    refreshed=source.refresh()
    assert source.get_application('N1').application_status=='已提交'
    assert refreshed.source_version!=info.source_version


def test_restored_source_content_keeps_latest_collection_precedence(tmp_path):
    import os
    directory=tmp_path/'spider';directory.mkdir()
    row={'申请单编号':'N1','单位名称':'原公司','统一社会信用代码':'C1'}
    first=directory/'新办_已提交_20260901.xlsx';second=directory/'新办_制卡中_20260901.xlsx'
    write_spider(first,[row]);original=first.read_bytes();write_spider(second,[row])
    os.utime(first,(100,100));os.utime(second,(200,200))
    source=SpiderApplicationDataSource(directory,tmp_path/'business.db');source.refresh()
    write_spider(first,[{**row,'单位名称':'新公司'}]);os.utime(first,(300,300));source.refresh()
    first.write_bytes(original);os.utime(first,(400,400));source.refresh()
    current=source.get_application('N1')
    assert current.application_status=='已提交'
    assert current.company_name=='原公司'
