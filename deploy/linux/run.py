#!/usr/bin/env python3
"""Python 3.10+ bootstrap, intentionally independent of application dependencies."""
import sys
import os
from pathlib import Path

sys.dont_write_bytecode = True


def active_entry(script, root, bootstrap):
    script, root = Path(script).resolve(), Path(root).resolve()
    if not bootstrap and script == root/'admin/run.py':
        current = root/'current'
        if current.is_symlink():
            release = current.resolve(strict=True)
            if release.parent != root/'releases': raise ValueError('current 指向非受管程序目录')
            entry = release/'admin/run.py'
            if entry.is_file(): return entry
    return script

if __name__ == '__main__':
    fallback = '--bootstrap' in sys.argv
    if fallback: sys.argv.remove('--bootstrap')
    entry = active_entry(__file__, '/opt/card-audit', fallback)
    if entry != Path(__file__).resolve():
        os.execv('/usr/bin/python3', ['/usr/bin/python3','-I','-B',str(entry),*sys.argv[1:]])
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from card_audit_admin.cli import main
    raise SystemExit(main())
