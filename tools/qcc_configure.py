#!/usr/bin/env python3
"""Read or save QCC settings through the running application's settings API."""
import argparse
import getpass
import json
import sys
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api(base,method='GET',payload=None):
    data=json.dumps(payload).encode('utf-8') if payload is not None else None
    request=urllib.request.Request(base+'/api/settings/qcc',data=data,method=method,
        headers={'Content-Type':'application/json','Origin':base})
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    with opener.open(request,timeout=30) as response:
        result=json.load(response)
    if not isinstance(result,dict) or not {'version','enabled','api_key_set','secret_key_set'}<=result.keys():
        raise ValueError('接口返回结构不符合企查查配置接口，请核对访问地址和应用版本')
    return result


def show_status(data):
    print('配置版本：'+str(data['version']))
    print('企查查状态：'+('已启用' if data['enabled'] else '已停用'))
    for name in ('enabled','api_key_set','secret_key_set'):
        print(name+': '+str(bool(data[name])).lower())


def main(argv=None):
    parser=argparse.ArgumentParser(description='企查查配置工具：默认仅查看状态；不会发起企查查付费查询。')
    parser.add_argument('--base-url',default='http://127.0.0.1:8010',help='审核系统地址，默认本机 8010 端口')
    parser.add_argument('--configure',action='store_true',help='交互输入密钥，通过应用加密保存并启用企查查')
    args=parser.parse_args(argv)
    base=args.base_url.rstrip('/')
    parsed=urllib.parse.urlsplit(base)
    if (parsed.scheme not in {'http','https'} or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment):
        print('地址格式应为 http://服务器IP:端口，不包含页面路径或账号。',file=sys.stderr)
        return 1
    try:
        current=api(base);show_status(current)
        if not args.configure:
            print('若三个状态均为 true，请重新发起一次审核；历史审核证据不会随配置保存而改变。')
            return 0
        print('输入不会显示；留空保留服务器已保存的对应密钥。本次保存会启用企业核验。')
        key=getpass.getpass('API Key：').strip()
        secret=getpass.getpass('Secret Key：').strip()
        if not (key or current['api_key_set']) or not (secret or current['secret_key_set']):
            raise ValueError('缺少完整的 API Key 和 Secret Key，未保存任何更改')
        payload=dict(version=current['version'],enabled=True,api_key=key,secret_key=secret,
            timeout_seconds=current['timeout_seconds'],max_pages=current['max_pages'],cache_ttl_days=current['cache_ttl_days'])
        saved=api(base,'PUT',payload)
        print('已通过应用加密保存；新审核会使用此配置，无需重启服务。')
        show_status(saved)
        print('请重新发起审核。此前的审核结果不会自动更新。')
        return 0
    except urllib.error.HTTPError as error:
        if error.code==409:message='配置已被其他人更新，请重新运行工具。'
        elif error.code==403:message='访问被拒绝，请使用审核系统的 IP 或 localhost 地址。'
        else:message=f'配置接口返回 HTTP {error.code}，请检查服务状态和页面配置。'
        print(message,file=sys.stderr)
    except urllib.error.URLError:
        print('无法连接审核系统，请检查服务、IP 和端口。',file=sys.stderr)
    except (ValueError,OSError,EOFError):
        print('配置未完成：请核对地址、服务状态及两项密钥；未确认保存成功。',file=sys.stderr)
    except KeyboardInterrupt:
        print('\n已取消。',file=sys.stderr)
    return 1


if __name__=='__main__':
    raise SystemExit(main())
