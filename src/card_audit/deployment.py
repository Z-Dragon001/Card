"""Packaged service entry point; validate managed paths before opening databases."""
import argparse
import json
from pathlib import Path

from card_audit.config import Settings


def validate_paths(settings, root):
    root = Path(root).resolve()
    shared = root/'shared'
    if settings.host not in {'127.0.0.1','0.0.0.0'} or not 1 <= settings.port <= 65535:
        raise ValueError('安装版地址必须为 127.0.0.1 或 0.0.0.0，并使用有效端口')
    if settings.project_dir.resolve() != shared:
        raise ValueError('project_dir 必须指向受管 shared 目录')
    for name in type(settings).model_fields:
        value = getattr(settings, name)
        if not isinstance(value, Path) or name in {'project_dir', 'maintenance_file', 'release_manifest'}:
            continue
        allowed = root/'releases' if name in {'crawler_dir', 'rule_config_path'} else (
            shared/'spider_data' if name == 'spider_data_dir' else shared/'data')
        if not value.resolve().is_relative_to(allowed):
            raise ValueError(f'{name} 超出安装器可备份和管理的目录：{allowed}')
    for name, expected in [('maintenance_file', root/'state/maintenance')]:
        if getattr(settings, name) is not None and getattr(settings, name).resolve() != expected:
            raise ValueError(f'{name} 不属于本实例')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--root', default='/opt/card-audit')
    args = parser.parse_args()
    settings = Settings()
    validate_paths(settings, args.root)
    if args.check:
        # Imports validate all bundled native dependencies without constructing stores.
        import card_audit.main
        import cryptography.fernet
        import pandas
        import selenium
        print(json.dumps({'port': settings.port, 'host': settings.host}))
    else:
        from card_audit.main import create_app
        import uvicorn
        uvicorn.run(create_app(settings), host=settings.host, port=settings.port,
                    reload=False, workers=1, proxy_headers=False)


if __name__ == '__main__':
    main()
