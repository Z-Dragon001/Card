import hashlib
import io
import json
import subprocess
import tarfile

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa


@pytest.fixture
def signing(tmp_path):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = tmp_path/'public.pem'
    public.write_bytes(private.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    return private, public


def make_bundle(tmp_path, signing, *, version='1.1.0', extra=None, platform='ubuntu22.04-arm64'):
    files = {'python/bin/python3.12': b'pretend runtime', 'config/rules.json': b'{}', 'admin/run.py': b'pass'}
    files.update(extra or {})
    manifest = {'format': 1, 'version': version, 'platform': platform, 'schema': 1,
                'upgrade_from': ['1.0.0'], 'files': {k: hashlib.sha256(v).hexdigest() for k,v in files.items()}}
    package = tmp_path/(version+'.tar.gz')
    with tarfile.open(package, 'w:gz') as tar:
        for name, data in {'release.json': json.dumps(manifest).encode(), **files}.items():
            item = tarfile.TarInfo(name); item.size = len(data); item.mode = 0o755 if '/bin/' in name else 0o644
            tar.addfile(item, io.BytesIO(data))
    signature = package.with_suffix('.sig')
    signature.write_bytes(signing[0].sign(package.read_bytes(), padding.PKCS1v15(), hashes.SHA256()))
    return package, signature


def test_valid_bundle_extracts_only_signed_files(tmp_path, signing):
    from deploy.linux.card_audit_admin.bundle import unpack
    package, signature = make_bundle(tmp_path, signing)
    manifest = unpack(package, signature, signing[1], tmp_path/'out')
    assert manifest['version'] == '1.1.0'
    assert (tmp_path/'out/config/rules.json').read_bytes() == b'{}'


def test_no_disk_reserve_refuses_before_extracting_signed_archive(tmp_path, signing):
    from deploy.linux.card_audit_admin.bundle import unpack
    package, signature = make_bundle(tmp_path, signing)
    def no_space(required):
        assert required > 0
        raise ValueError('磁盘空间不足')
    with pytest.raises(ValueError, match='空间'):
        unpack(package, signature, signing[1], tmp_path/'out', before_extract=no_space)
    assert not (tmp_path/'out').exists()


def test_tampered_bundle_does_not_extract(tmp_path, signing):
    from deploy.linux.card_audit_admin.bundle import unpack
    package, signature = make_bundle(tmp_path, signing)
    with package.open('ab') as f: f.write(b'tampered')
    with pytest.raises(ValueError, match='签名'):
        unpack(package, signature, signing[1], tmp_path/'out')
    assert not (tmp_path/'out').exists()


@pytest.mark.parametrize('name', ['../escape', '/absolute', 'a/../../escape', 'a\\..\\escape'])
def test_signed_path_traversal_is_rejected(tmp_path, signing, name):
    from deploy.linux.card_audit_admin.bundle import unpack
    package, signature = make_bundle(tmp_path, signing, extra={name: b'evil'})
    with pytest.raises(ValueError): unpack(package, signature, signing[1], tmp_path/'out')
    assert not (tmp_path/'escape').exists()


def test_wrong_architecture_and_undeclared_upgrade_rejected(tmp_path, signing):
    from deploy.linux.card_audit_admin.bundle import unpack, check_upgrade
    package, signature = make_bundle(tmp_path, signing, platform='ubuntu22.04-amd64')
    with pytest.raises(ValueError, match='平台'):
        unpack(package, signature, signing[1], tmp_path/'out')
    with pytest.raises(ValueError, match='升级'):
        check_upgrade({'version':'2.0.0', 'upgrade_from':['1.1.0']}, '1.0.0')
    with pytest.raises(ValueError, match='回退'):
        check_upgrade({'version':'1.0.0', 'upgrade_from':['2.0.0']}, '2.0.0')


def test_signed_symlink_rejected_before_extraction(tmp_path, signing):
    from deploy.linux.card_audit_admin.bundle import unpack
    package, _ = make_bundle(tmp_path, signing)
    bad = tmp_path/'link.tar.gz'
    with tarfile.open(package) as source, tarfile.open(bad, 'w:gz') as tar:
        for item in source:
            tar.addfile(item, source.extractfile(item))
        link = tarfile.TarInfo('outside'); link.type = tarfile.SYMTYPE; link.linkname = '/etc'
        tar.addfile(link)
    sig = tmp_path/'bad.sig'
    sig.write_bytes(signing[0].sign(bad.read_bytes(), padding.PKCS1v15(), hashes.SHA256()))
    with pytest.raises(ValueError): unpack(bad, sig, signing[1], tmp_path/'out')
    assert not (tmp_path/'out').exists()
