import os
from pathlib import Path
import pytest


def test_stable_bootstrap_selects_active_admin_and_retains_recovery_fallback(tmp_path):
    from deploy.linux.run import active_entry
    stable = tmp_path/'admin/run.py'; stable.parent.mkdir(); stable.write_text('bootstrap')
    active = tmp_path/'releases/1.1.0/admin/run.py'; active.parent.mkdir(parents=True); active.write_text('new')
    try: (tmp_path/'current').symlink_to('releases/1.1.0', target_is_directory=True)
    except OSError: pytest.skip('当前 Windows 未授权符号链接；Linux 验收需运行此检查')
    assert active_entry(stable, tmp_path, False) == active
    assert active_entry(stable, tmp_path, True) == stable
    assert active_entry(active, tmp_path, False) == active
