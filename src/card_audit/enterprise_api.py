from fastapi import APIRouter, Request

from card_audit.providers.qcc import QccQuery, QccResponse


router = APIRouter(prefix='/api/enterprise', tags=['企业信息'])


@router.post('/query', response_model=QccResponse)
def query_enterprise(payload: QccQuery, request: Request):
    """显式查询一个企查查接口；上游业务状态以 success/status/error 判断。"""
    return request.app.state.qcc_client.query(payload)
