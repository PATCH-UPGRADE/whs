from httpx import ASGITransport, AsyncClient


def test_current_topology_networks(app, loop, model_store):
    model_store.settings.current_topology = 'Small Hospital'

    async def fetch():
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
            return await client.get('/api/v1/current_topology/networks')

    response = loop.run_until_complete(fetch())
    assert response.status_code == 200
    body = response.json()
    assert body['default_network'] == 'hospital_floor'
    assert 'servers' in body['networks']
