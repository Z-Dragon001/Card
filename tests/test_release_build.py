import json
from pathlib import Path

import pytest


def test_release_resources_are_allowlisted_and_exclude_live_data(tmp_path):
    from tools.build_linux_release import copy_resources
    root = tmp_path/'repo'
    for name in ('config/rules.json','spider/spider_core.py','deploy/linux/run.py',
                 'deploy/linux/card_audit_admin/__init__.py','deploy/linux/install.sh',
                 'deploy/linux/README.md','uv.lock','data/secret.db','.env','models/huge.gguf'):
        file = root/name; file.parent.mkdir(parents=True, exist_ok=True); file.write_text('content')
    stage = tmp_path/'release'; stage.mkdir()
    copy_resources(root, stage)
    assert (stage/'admin/run.py').exists()
    assert (stage/'config/rules.json').exists()
    assert not (stage/'data').exists() and not (stage/'.env').exists()
    assert not (stage/'models').exists()


def test_runtime_copy_rejects_venv_and_does_not_copy_site_packages(tmp_path):
    from tools.build_linux_release import copy_runtime
    source = tmp_path/'runtime'; source.mkdir()
    (source/'pyvenv.cfg').write_text('home=/usr/bin')
    with pytest.raises(ValueError, match='独立'): copy_runtime(source, tmp_path/'out')
    (source/'pyvenv.cfg').unlink()
    for name in ('bin/python3.12','lib/python3.12/os.py','lib/python3.12/EXTERNALLY-MANAGED',
                 'lib/python3.12/site-packages/secret.txt'):
        file = source/name; file.parent.mkdir(parents=True, exist_ok=True); file.write_text('content')
    copy_runtime(source, tmp_path/'out')
    assert (tmp_path/'out/bin/python3.12').exists()
    assert not (tmp_path/'out/lib/python3.12/site-packages/secret.txt').exists()
    assert (source/'lib/python3.12/EXTERNALLY-MANAGED').exists()
    assert not (tmp_path/'out/lib/python3.12/EXTERNALLY-MANAGED').exists()


def test_manifest_records_complete_payload_without_following_links(tmp_path):
    from tools.build_linux_release import manifest_for
    (tmp_path/'asset.txt').write_bytes(b'asset')
    value = manifest_for(tmp_path, '1.1.0', ['1.0.0'], 1)
    assert value['platform'] == 'ubuntu22.04-arm64'
    assert set(value['files']) == {'asset.txt'}
    assert len(value['files']['asset.txt']) == 64
    with pytest.raises(ValueError): manifest_for(tmp_path, '../bad', [], 1)


def test_builder_refuses_non_target_machine_before_building(monkeypatch):
    from tools.build_linux_release import check_build_platform
    monkeypatch.setattr('platform.system', lambda:'Windows')
    with pytest.raises(ValueError, match='Ubuntu'): check_build_platform()
