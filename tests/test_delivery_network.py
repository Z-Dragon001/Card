import io
import urllib.request
import pytest


def test_download_requires_https_and_rejects_credentials(tmp_path):
    from deploy.linux.card_audit_admin.network import download
    for url in ('http://example.com/a','https://user:password@example.com/a','file:///tmp/a'):
        with pytest.raises(ValueError): download(url, tmp_path/'package')
    assert not (tmp_path/'package').exists()


def test_redirect_stays_on_same_https_origin():
    from deploy.linux.card_audit_admin.network import SameOriginRedirect
    handler = SameOriginRedirect()
    request = urllib.request.Request('https://example.com/package')
    for url in ('http://example.com/a','https://other.example/a'):
        with pytest.raises(ValueError): handler.redirect_request(request, None, 302, '', {}, url)
    assert handler.redirect_request(request, None, 302, '', {}, 'https://example.com/v2').full_url.endswith('/v2')


def test_failed_or_oversized_download_never_publishes_partial_file(tmp_path):
    from deploy.linux.card_audit_admin.network import download
    class Response(io.BytesIO):
        headers = {'Content-Length':'20'}
    class Opener:
        def open(self, *args, **kwargs): return Response(b'truncated')
    with pytest.raises(ValueError, match='完整'):
        download('https://example.com/pkg', tmp_path/'package', opener=Opener())
    assert not (tmp_path/'package').exists()
    with pytest.raises(ValueError, match='大小'):
        download('https://example.com/pkg', tmp_path/'package', limit=5, opener=Opener())
    assert list(tmp_path.iterdir()) == []
