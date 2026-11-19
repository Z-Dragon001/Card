from pathlib import Path
import pytest
from card_audit.config import Settings


def test_packaged_settings_reject_database_outside_backup_root(tmp_path, monkeypatch):
    from card_audit.deployment import validate_paths
    shared = tmp_path/'shared'; shared.mkdir()
    monkeypatch.chdir(shared)
    monkeypatch.delenv('CARD_AUDIT_ENTERPRISE_CACHE_DB_PATH', raising=False)
    settings = Settings(_env_file=None, project_dir=shared, system_db_path=tmp_path/'outside.db',
                        crawler_dir=tmp_path/'releases/1.0.0/spider',
                        rule_config_path=tmp_path/'releases/1.0.0/config/rules.json')
    with pytest.raises(ValueError, match='system_db_path'): validate_paths(settings, tmp_path)


def test_packaged_paths_resolve_relative_to_shared(tmp_path, monkeypatch):
    from card_audit.deployment import validate_paths
    shared = tmp_path/'shared'; shared.mkdir(); monkeypatch.chdir(shared)
    monkeypatch.delenv('CARD_AUDIT_ENTERPRISE_CACHE_DB_PATH', raising=False)
    settings = Settings(_env_file=None, project_dir=shared,
                        crawler_dir=tmp_path/'releases/1.0.0/spider',
                        rule_config_path=tmp_path/'releases/1.0.0/config/rules.json')
    validate_paths(settings, tmp_path)
    assert settings.system_db_path.resolve().is_relative_to(shared/'data')
