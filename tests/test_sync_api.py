from test_workflows import client_for


def test_sync_settings_api_defaults_validation_and_no_unrequested_start(tmp_path):
    with client_for(tmp_path) as client:
        response=client.get('/api/settings/data-sync')
        assert response.status_code==200
        assert response.json()['settings']['hot_interval_seconds']==60
        assert client.get('/api/data-sync/status').json()['runtime']['state']=='STOPPED'
        settings=response.json()['settings'];settings['hot_interval_seconds']=120
        assert client.put('/api/settings/data-sync',json=settings).status_code==200
        assert client.get('/api/settings/data-sync').json()['settings']['hot_interval_seconds']==120
        settings['hot_interval_seconds']=0
        assert client.put('/api/settings/data-sync',json=settings).status_code==422
        assert client.post('/api/data-sync/start').status_code==422
        assert client.get('/api/applications').json()['total']==3


def test_sync_control_is_idempotent_and_records_survive(tmp_path,monkeypatch):
    with client_for(tmp_path) as client:
        manager=client.app.state.sync_manager
        monkeypatch.setattr(manager,'_preflight',lambda:None)
        monkeypatch.setattr(manager,'_spawn',lambda epoch:None)
        settings=client.get('/api/settings/data-sync').json()['settings'];settings['start_date']='2026-09-01'
        client.put('/api/settings/data-sync',json=settings)
        first=client.post('/api/data-sync/start');assert first.status_code==202
        second=client.post('/api/data-sync/start');assert second.status_code==202
        assert first.json()['epoch']==second.json()['epoch']
        assert client.post('/api/data-sync/stop').status_code==200
        assert client.post('/api/data-sync/stop').status_code==200
        assert client.get('/api/applications').json()['total']==3
        assert client.get('/api/data-sync/runs').json()['total']==1
        assert client.get('/api/data-sync/logs').status_code==200
        assert client.get('/api/data-sync/changes').status_code==200
        assert client.post('/api/data-sync/start',headers={'Origin':'https://unrelated.example'}).status_code==403
