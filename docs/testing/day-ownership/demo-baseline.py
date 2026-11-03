import asyncio,os,json
from httpx import AsyncClient
async def main():
 async with AsyncClient(base_url='http://api:8000',headers={'Origin':'http://api:8000'}) as c:
  r=await c.post('/api/v1/auth/login',json={'username':'admin','password':os.environ['REQUEST_DEMO_PASSWORD']});assert r.status_code==200,r.text
  c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  r=await c.post('/api/v1/attendance/calculate',json={'start_date':'2026-11-01','end_date':'2026-11-30'});assert r.status_code==200,r.text
  print('HTTP预备旧口径日报 PASS',r.text)
asyncio.run(main())
