import pytest
import os


def test_cann_service_permissions_use_existing_device_groups_only(monkeypatch):
    import sys
    from types import SimpleNamespace
    from deploy.linux.card_audit_admin import host
    group=SimpleNamespace(gr_name='HwHiAiUser',gr_gid=1001)
    def by_name(name):
        if name=='HwHiAiUser':return group
        raise KeyError(name)
    monkeypatch.setitem(sys.modules,'grp',SimpleNamespace(getgrnam=by_name,getgrgid=lambda gid:group))
    assert 'HwHiAiUser' in host.accelerator_groups()
    monkeypatch.setitem(sys.modules,'grp',SimpleNamespace(getgrnam=lambda name:(_ for _ in ()).throw(KeyError(name)),getgrgid=lambda gid:group))
    assert host.accelerator_groups()==[]


def test_configure_cann_refreshes_service_and_restarts_without_changing_model_data(monkeypatch):
    from deploy.linux.card_audit_admin.cli import dispatch_existing
    from argparse import Namespace
    calls=[]
    class Host:
        def current_version(self):return '1.0.2'
        def configure_cann(self):calls.append('configure');return {'configured':True}
    class Manager:
        def journal(self):return {'phase':'complete'}
    assert dispatch_existing(Namespace(command='configure-cann'),Host(),Manager())=={'configured':True}
    assert calls==['configure']


def test_managed_port_parsing_is_independent_of_broken_application(tmp_path):
    from deploy.linux.card_audit_admin.host import read_port
    env = tmp_path/'.env'
    assert read_port(env) == 8010
    env.write_text('CARD_AUDIT_PORT="8020" # intranet\n')
    assert read_port(env) == 8020
    env.write_text('CARD_AUDIT_PORT=${PORT}\n')
    with pytest.raises(ValueError, match='PORT'): read_port(env)


def test_recovery_command_does_not_preflight_broken_release():
    # Exercise command routing with a deliberately broken current application.
    # No Linux service or real project data is touched.
    from deploy.linux.card_audit_admin.cli import dispatch_existing
    class Host:
        def current_version(self): return 'broken'
        def preflight(self, *args): raise AssertionError('would prevent recovery')
    class Manager:
        def recover(self): return {'recovered':True}
    from argparse import Namespace
    assert dispatch_existing(Namespace(command='recover'), Host(), Manager()) == {'recovered':True}


@pytest.mark.skipif(os.name != 'posix' or getattr(os,'geteuid',lambda:1)() != 0,
                    reason='需要 Linux root 临时目录权限检查')
def test_fresh_managed_directories_allow_service_traversal_under_private_umask(tmp_path, monkeypatch):
    from deploy.linux.card_audit_admin import cli
    root = tmp_path/'instance'
    monkeypatch.setattr(cli,'ROOT',root)
    previous = os.umask(0o077)
    try: cli.secure_root()
    finally: os.umask(previous)
    for path in (root,root/'state',root/'releases'):
        assert path.stat().st_mode & 0o777 == 0o755
    assert (root/'backups').stat().st_mode & 0o777 == 0o700
