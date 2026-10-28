import pytest
from card_audit.risk_lists import RiskListStore


def test_global_and_record_switches_persist_and_duplicates_merge(tmp_path):
    path=tmp_path/'audit.db'
    store=RiskListStore(path)
    item=store.upsert('USER',{'subject':'测试','identifier':' p1234567 ','reason':'核查'})
    assert store.match('USER','P1234567')
    store.set_enabled('USER',False)
    assert RiskListStore(path).match('USER','P1234567') == []
    store.set_enabled('USER',True)
    store.upsert('USER',{'subject':'测试','identifier':'P1234567','enabled':False})
    assert store.match('USER','P1234567') == []
    assert len(store.list('USER')['items']) == 1
    assert item['id'] == store.list('USER')['items'][0]['id']


def test_region_normalization_and_atomic_import_validation(tmp_path):
    store=RiskListStore(tmp_path/'audit.db')
    store.upsert('REGION',{'subject':'湖北省 武汉市 洪山区','identifier':'420111'})
    assert store.match('REGION','湖北省武汉市洪山区测试路1号')
    with pytest.raises(ValueError):
        store.import_rows('USER',[{'subject':'甲','identifier':'P1234567'},{'subject':'空编号'}])
    assert store.list('USER')['total'] == 0


def test_blank_enabled_in_upload_defaults_to_active(tmp_path):
    store=RiskListStore(tmp_path/'audit.db')
    store.import_rows('USER',[{'subject':'甲','identifier':'P1234567','enabled':''}])
    assert store.match('USER','P1234567')


def test_punctuation_only_region_is_rejected_before_matching_everyone(tmp_path):
    store=RiskListStore(tmp_path/'audit.db')
    with pytest.raises(ValueError,match='地区主体'):
        store.upsert('REGION',{'subject':'（）'})
    assert store.match('REGION','湖北省武汉市洪山区')==[]
