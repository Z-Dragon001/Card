import ipaddress
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.responses import JSONResponse

from .schemas import ModelSave, QccSave, QccTest, Deployment, RuntimeInstall, StopRequest
from .store import ConfigurationConflict


def guard(request: Request):
    # Settings are shared with everyone who can reach this instance. No login is
    # required; retain browser same-origin checks and numeric hosts against rebinding.
    origin=request.headers.get('origin')
    if origin and origin.rstrip('/')!=str(request.base_url).rstrip('/'):
        raise HTTPException(403,'设置操作只能从本审核工作台发起')
    if request.headers.get('sec-fetch-site')=='cross-site':raise HTTPException(403,'不允许跨站访问设置')
    # Allow the server's IP address as well as local access, without trusting arbitrary DNS names.
    name=urlsplit(str(request.base_url)).hostname
    if name not in {'localhost','testserver'}:
        try:ipaddress.ip_address(name)
        except ValueError:raise HTTPException(403,'请通过服务器 IP 地址或 localhost 打开设置') from None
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
