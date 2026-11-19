import copy
import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass

from card_audit.enterprise_cache import EnterpriseCacheStore
from card_audit.enterprise_risk import EnterpriseRiskService
from card_audit.providers.llm import DisabledLLMProvider, OpenAICompatibleLLMProvider
from card_audit.providers.qcc import QccClient, QccQuery
from .runtime import RequestGate, RuntimeManager, test_generation
from .store import ConfigurationConflict, SettingsStore


class LimitedProvider(OpenAICompatibleLLMProvider):
    def __init__(self,*args,gate,**kwargs):
        super().__init__(*args,**kwargs)
        self.gate=gate

    def _request_json(self,*args,**kwargs):
        with self.gate.slot(self.timeout):return super()._request_json(*args,**kwargs)


@dataclass(frozen=True)
class ProviderSnapshot:
    llm: object
    enterprise: object
    versions: dict


class IntegrationService:
    def __init__(self,settings,profiles):
        self.settings=settings;self.profiles=profiles;self.store=SettingsStore(settings)
        self.runtime=RuntimeManager(self.store);self.lock=threading.RLock();self.tests={};self.providers={}

    def _model_candidate(self,payload):
        version,data=self.store.read('models')
        if version!=payload.version:raise ConfigurationConflict('配置已更新，请刷新后重新编辑')
        data['source']=payload.source;data['auto_start']=payload.auto_start
        if payload.external is not None:
            incoming=payload.external.model_dump()
            incoming['api_key']=self.store.merge_secret(data['external'],incoming['api_key'],'api_key',incoming.pop('clear_api_key'))
            data['external']=incoming
        return data

    def _target(self,data):
        if data['source']=='external':
            config=data['external']
            if not config['base_url'] or not config['model']:raise ValueError('请填写 API 地址和模型名称')
            return dict(source='external',external=config)
        deployment,_=self.runtime.local_target()
        return dict(source='local',deployment_id=deployment['id'],model_name=deployment['model_name'])

    def _fingerprint(self,target):
        data=copy.deepcopy(target)
        if data['source']=='external':
            data['external']['api_key']=self.store.vault.open(data['external']['api_key'])
        return hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()

    def test_model(self,payload):
        with self.lock:
            data=self._model_candidate(payload);target=self._target(data);fingerprint=self._fingerprint(target)
        started=time.monotonic()
        try:
            if target['source']=='external':
                c=target['external']
                test_generation(c['base_url'],c['model'],self.store.vault.open(c['api_key']),c['timeout_seconds'])
            else:
                deployed,gate=self.runtime.local_target()
                with gate.slot(60):test_generation(f"http://127.0.0.1:{deployed['port']}/v1",deployed['model_name'],trust_env=False)
            identifier=uuid.uuid4().hex
            with self.lock:
                self.tests={k:v for k,v in self.tests.items() if time.monotonic()-v[1]<600}
                self.tests[identifier]=(fingerprint,time.monotonic())
            return dict(success=True,test_id=identifier,elapsed_ms=round((time.monotonic()-started)*1000),message='鉴权、生成和 JSON 结构检查通过')
        except Exception as error:
            return dict(success=False,test_id='',elapsed_ms=round((time.monotonic()-started)*1000),
                message='模型测试失败：'+type(error).__name__+'；请检查地址、密钥、模型及 JSON 输出支持')

    def save_model(self,payload):
        with self.lock:
            data=self._model_candidate(payload)
            if payload.activate:
                target=self._target(data)
                tested=self.tests.get(payload.test_id)
                if not tested or tested[0]!=self._fingerprint(target) or time.monotonic()-tested[1]>600:
                    raise ValueError('请先测试当前配置，成功后再启用；测试有效期 10 分钟')
                data['active']=target
            self.store.save('models',payload.version,data)
            return self.store.models()

    def start_local(self):
        with self.lock:version,_=self.store.read('models')
        def activate():
            # Keep the same lock order as snapshot/test/save. A newer external
            # choice made while the model loads must never be overwritten.
            with self.lock,self.runtime.lock:
                if self.runtime.cancel.is_set() or self.runtime.closed:raise InterruptedError()
                current,data=self.store.read('models')
                if current!=version:raise ConfigurationConflict('启动期间模型配置已变化，请刷新配置后重新启动')
                deployed,_=self.runtime.local_target()
                data['source']='local'
                data['active']=dict(source='local',deployment_id=deployed['id'],model_name=deployed['model_name'])
                self.store.save('models',version,data)
        return self.runtime.start(on_ready=activate)

    def _qcc_candidate(self,payload):
        version,data=self.store.read('qcc')
        if version!=payload.version:raise ConfigurationConflict('企查查配置已更新，请刷新后重试')
        for field in ('api_key','secret_key'):
            data[field]=self.store.merge_secret(data,getattr(payload,field),field,getattr(payload,'clear_'+field))
        for field in ('enabled','timeout_seconds','max_pages','cache_ttl_days'):data[field]=getattr(payload,field)
        if data['enabled'] and not (data['api_key'] and data['secret_key']):raise ValueError('启用企查查需要完整的 API Key 与 Secret Key')
        return data

    def save_qcc(self,payload):
        with self.lock:
            data=self._qcc_candidate(payload);self.store.save('qcc',payload.version,data)
            return self.store.qcc()

    def _qcc_client(self,data,cache=True):
        key=self.store.vault.open(data['api_key']) if data['enabled'] else ''
        secret=self.store.vault.open(data['secret_key']) if data['enabled'] else ''
        return QccClient(key,secret,timeout=data['timeout_seconds'],
            cache=EnterpriseCacheStore(self.settings.enterprise_cache_db_path,data['cache_ttl_days']) if cache else None)

    def qcc_client(self):
        _,data=self.store.read('qcc');return self._qcc_client(data)

    def test_qcc(self,payload):
        with self.lock:data=self._qcc_candidate(payload)
        # An explicit test may exercise a disabled draft without enabling audit calls.
        data['enabled']=True
        started=time.monotonic()
        result=self._qcc_client(data,False).query(QccQuery(api_code=payload.api_code,search_key=payload.search_key,refresh=True))
        return dict(**result.model_dump(mode='json',exclude={'payload','data'}),elapsed_ms=round((time.monotonic()-started)*1000))

    def snapshot(self,fallback_llm=None,fallback_enterprise=None):
        with self.lock:
            version,config=self.store.read('models');qversion,qconfig=self.store.read('qcc')
            active=config.get('active');provider=DisabledLLMProvider()
            if active:
                if active['source']=='external':
                    c=active['external'];fingerprint=self._fingerprint(active)
                    provider=self.providers.get(fingerprint)
                    if provider is None:
                        provider=LimitedProvider(c['base_url'],self.store.vault.open(c['api_key']),c['model'],c['timeout_seconds'],
                            self.settings.llm_allow_raw_pii,gate=RequestGate(c['concurrency']))
                        self.providers[fingerprint]=provider
                else:
                    try:
                        deployed,gate=self.runtime.local_target()
                        if active['deployment_id']!=deployed['id']:raise ValueError('部署已更换，需重新启用')
                        provider=LimitedProvider(f"http://127.0.0.1:{deployed['port']}/v1",'',deployed['model_name'],60,
                            self.settings.llm_allow_raw_pii,gate=gate,trust_env=False)
                    except ValueError:
                        # Never silently send local data to the external configuration.
                        provider=DisabledLLMProvider()
            enterprise=EnterpriseRiskService(self._qcc_client(qconfig),self.profiles,qconfig['max_pages'])
            if version==0 and fallback_llm is not None:provider=fallback_llm
            if qversion==0 and fallback_enterprise is not None:enterprise=fallback_enterprise
            return ProviderSnapshot(provider,enterprise,dict(models=version,qcc=qversion,source=active['source'] if active else None))
