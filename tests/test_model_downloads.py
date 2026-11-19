import hashlib
import threading
import zipfile
from pathlib import Path

import httpx
import pytest

from card_audit.integrations import downloads


def asset(name, data=b'archive'):
    return dict(name=name, size=len(data), digest='sha256:'+hashlib.sha256(data).hexdigest(),
        browser_download_url='https://github.com/ggml-org/llama.cpp/releases/download/b12359/'+name)


@pytest.mark.parametrize('backend', ['cpu','cuda'])
def test_release_follows_verified_marker_and_includes_cuda_dependencies(monkeypatch,backend):
    marker=b'b12359\n'
    cpu=asset('llama-b12359-bin-win-cpu-x64.zip')
    cuda=asset('llama-b12359-bin-win-cuda-12.4-x64.zip')
    companion=asset('cudart-llama-bin-win-cuda-12.4-x64.zip')
    def get(url, **kwargs):
        if url.endswith('/latest'):data={'tag_name':'v1.0.0','assets':[asset('nightly-tag.txt',marker)]}
        else:
            assert url.endswith('/tags/b12359')
            data={'tag_name':'b12359','assets':[cpu,cuda,companion]}
        return httpx.Response(200,json=data,request=httpx.Request('GET',url))
    monkeypatch.setattr(httpx,'get',get)
    monkeypatch.setattr(downloads,'read_small_asset',lambda _:marker,raising=False)
    monkeypatch.setattr(downloads.platform,'machine',lambda:'AMD64')
    monkeypatch.setattr(downloads.platform,'system',lambda:'Windows')
    release=downloads.runtime_release(backend)
    expected=[cpu] if backend=='cpu' else [cuda,companion]
    assert release['version']=='b12359'
    assert [a['name'] for a in release['archives']]==[a['name'] for a in expected]


def test_completed_partial_download_is_reused_without_network(tmp_path,monkeypatch):
    target=tmp_path/'model.gguf';data=b'complete model'
    target.with_suffix('.gguf.part').write_bytes(data)
    monkeypatch.setattr(httpx,'Client',lambda **kw:pytest.fail('completed file must not be downloaded'))
    downloads.download('https://huggingface.co/o/r/resolve/main/model.gguf',target,
        hashlib.sha256(data).hexdigest(),threading.Event(),lambda *_:None)
    assert target.read_bytes()==data


def test_runtime_archive_rejects_path_escape(tmp_path):
    archive=tmp_path/'runtime.zip'
    with zipfile.ZipFile(archive,'w') as out:out.writestr('../escape.exe',b'bad')
    with pytest.raises(ValueError):downloads.extract_runtime(archive,tmp_path/'runtime',threading.Event())
    assert not (tmp_path/'escape.exe').exists()
