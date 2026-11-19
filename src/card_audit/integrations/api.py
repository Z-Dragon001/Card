import ipaddress
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.responses import JSONResponse

from .schemas import ModelSave, QccSave, QccTest, Deployment, RuntimeInstall, StopRequest
from .store import ConfigurationConflict


def guard(request: Request):
    # The current application has no user login. Only the backend host may manage
    # credentials, executable paths, downloads, and child processes.
    host=request.client.host if request.client else ''
    try:local=ipaddress.ip_address(host).is_loopback
    except ValueError:local=host=='testclient'
    if not local:raise HTTPException(403,'请在运行审核系统的主机上打开设置管理模型和凭据')
    origin=request.headers.get('origin')
    if origin and origin.rstrip('/')!=str(request.base_url).rstrip('/'):
        raise HTTPException(403,'设置操作只能从本审核工作台发起')
    if request.headers.get('sec-fetch-site')=='cross-site':raise HTTPException(403,'不允许跨站访问设置')
    # Block DNS-rebinding hostnames while supporting localhost, IPv4/IPv6 and tests.
    name=urlsplit(str(request.base_url)).hostname
    if name not in {'localhost','127.0.0.1','::1','testserver'}:
        raise HTTPException(403,'请通过 localhost 或 127.0.0.1 打开本机设置')
    return request.app.state.integrations


class PrivateValidationRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()
        async def handler(request):
            try:
                return await original(request)
            except RequestValidationError as error:
                # Input and exception context may contain API credentials.
                return JSONResponse(status_code=422, content={'detail': [
                    {key: item[key] for key in ('loc', 'msg', 'type')} for item in error.errors()
                ]})
        return handler


router=APIRouter(prefix='/api',tags=['模型与企查查配置'],dependencies=[Depends(guard)],route_class=PrivateValidationRoute)


def perform(function,*args):
    try:return function(*args)
    except ConfigurationConflict as error:raise HTTPException(409,str(error)) from None
    except ValueError as error:raise HTTPException(422,str(error)) from None
    except OSError:raise HTTPException(422,'文件或设备不可访问，请检查路径和权限') from None


@router.get('/settings/models')
def models(service=Depends(guard)):return service.store.models()


@router.put('/settings/models')
def save_model(payload:ModelSave,service=Depends(guard)):return perform(service.save_model,payload)


@router.post('/settings/models/test')
def test_model(payload:ModelSave,service=Depends(guard)):return perform(service.test_model,payload)


@router.get('/settings/qcc')
def qcc(service=Depends(guard)):return service.store.qcc()


@router.put('/settings/qcc')
def save_qcc(payload:QccSave,service=Depends(guard)):return perform(service.save_qcc,payload)


@router.post('/settings/qcc/test')
def test_qcc(payload:QccTest,service=Depends(guard)):return perform(service.test_qcc,payload)


@router.post('/models/hardware/check')
def hardware(service=Depends(guard)):return perform(service.runtime.check)


@router.get('/models/runtime')
def runtime(service=Depends(guard)):return service.runtime.status()


@router.get('/models/catalog')
def catalog(service=Depends(guard)):
    return dict(models=perform(service.runtime.library.catalog))


@router.post('/models/runtime/install',status_code=202)
def install(payload:RuntimeInstall,service=Depends(guard)):return perform(service.runtime.install,payload.backend)


@router.post('/models/deployments',status_code=202)
def deploy(payload:Deployment,service=Depends(guard)):return perform(service.runtime.deploy,payload)


@router.post('/models/tasks/cancel')
def cancel(service=Depends(guard)):return service.runtime.cancel_task()


@router.post('/models/runtime/start',status_code=202)
def start(service=Depends(guard)):return perform(service.start_local)


@router.post('/models/runtime/stop',status_code=202)
def stop(payload:StopRequest,service=Depends(guard)):return perform(service.runtime.stop,payload.force)
