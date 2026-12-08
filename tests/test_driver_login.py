"""Issue #63 driver identity, session and shared throttling acceptance."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import test_v194 as fixture
from app import main


class DriverLoginCases:
    def prepare_login(self):
        with self.connection() as c:
            c.execute("UPDATE drivers SET active=1,pin_hash=? WHERE id=1", (main.hash_secret('0421'),))
            c.execute("INSERT INTO drivers(id,name,active,pin_hash) VALUES(2,'測試司機乙',1,?) "
                      "ON CONFLICT(id) DO UPDATE SET active=1,pin_hash=excluded.pin_hash", (main.hash_secret('0521'),))
            c.execute("INSERT INTO driver_activation_tokens(driver_id,token_hash,created_at) VALUES(1,?,?)",
                      (main.thash('synthetic-old-driver-qr'),main.now()))
            c.execute("INSERT INTO driver_devices(driver_id,device_key,activated_at) VALUES(1,'synthetic-retired-device',?)",
                      (main.now(),))
        return self.link(1),self.link(2)

    def link(self, driver):
        result=self.client.get(f'/api/drivers/{driver}/login-link',headers=self.admin)
        self.assertEqual(result.status_code,200,result.text)
        self.assertTrue(result.json()['png_data_url'].startswith('data:image/png;base64,'))
        return result.json()['url'].split('/driver/')[1]

    def browser(self, host='192.0.2.12'):
        browser=TestClient(main.app,base_url='https://testserver',client=(host,41000))
        self.addCleanup(browser.close)
        return browser

    def login(self, browser, public_id, pin):
        return browser.post('/api/driver/unlock',json={'login_id':public_id,'pin':pin})

    def test_fixed_qr_and_legacy_alias_always_require_pin(self):
        first,second=self.prepare_login()
        self.assertNotEqual(first,second)
        self.assertEqual(self.link(1),first)
        regenerated=self.client.post('/api/drivers/1/activation',headers=self.admin)
        self.assertTrue(regenerated.json()['url'].endswith(first))
        browser=self.browser()
        old=browser.get('/activate-driver/synthetic-old-driver-qr',follow_redirects=False)
        self.assertEqual((old.status_code,old.headers['location']),(303,'/driver/'+first))
        self.assertEqual(browser.get(old.headers['location']).status_code,200)
        self.assertEqual(browser.post('/api/driver-activation/synthetic-old-driver-qr',json={}).status_code,401)
        self.assertEqual(browser.post('/api/driver/unlock',json={'device_key':'synthetic-retired-device','pin':'0421'}).status_code,401)
        logged=browser.post('/api/driver-activation/synthetic-old-driver-qr',json={'pin':'0421'})
        self.assertEqual(set(logged.json()),{'ok','expires_at'})
        self.assertTrue(logged.json()['ok'])
        for attr in ('Secure','HttpOnly','SameSite=strict','Max-Age=43200'):
            self.assertIn(attr,logged.headers['set-cookie'])
        self.assertEqual(browser.get('/api/driver/session').json()['login_id'],first)
        another=self.browser('192.0.2.13')
        self.assertEqual(another.get('/api/driver/session').status_code,401)
        self.assertEqual(self.login(another,second,'0521').status_code,200)
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) AS n FROM driver_devices WHERE driver_id=1').fetchone()['n'],1)
            stored=c.execute('SELECT after_json FROM audit_logs WHERE action=?',('DRIVER_LOGIN_SUCCEEDED',)).fetchall()
            self.assertEqual(len(stored),2)
            self.assertNotIn(browser.cookies[main.DRIVER_COOKIE],str([dict(row) for row in stored]))
            self.assertNotIn('0421',str([dict(row) for row in stored]))

    def test_cross_ip_account_limit_and_source_limit(self):
        first,second=self.prepare_login()
        with ThreadPoolExecutor(max_workers=5) as pool:
            clients=[self.browser(f'192.0.2.{i}') for i in range(21,26)]
            results=list(pool.map(lambda client:self.login(client,first,'9999').status_code,clients))
        self.assertEqual(results,[401]*5)
        self.assertEqual(self.login(self.browser('192.0.2.30'),first,'0421').status_code,401)
        self.assertEqual(self.login(self.browser('192.0.2.31'),second,'0521').status_code,200)
        with self.connection() as c:
            c.execute("UPDATE driver_login_limits SET expires_at=0 WHERE scope_key='driver:1'")
        self.assertEqual(self.login(self.browser('192.0.2.32'),first,'0421').status_code,200)
        source=self.browser('192.0.2.61')
        with patch.object(main,'DRIVER_SOURCE_LIMIT',2):
            self.assertEqual(self.login(source,'unknown','0421').status_code,401)
            self.assertEqual(self.login(source,'unknown','0421').status_code,401)
            spoofed=source.post('/api/driver/unlock',json={'login_id':second,'pin':'0521'},
                               headers={'X-Forwarded-For':'192.0.2.62'})
            self.assertEqual(spoofed.status_code,429)

    def test_revocation_pin_reset_logout_and_expiry(self):
        first,second=self.prepare_login()
        a,b=self.browser(),self.browser()
        self.assertEqual(self.login(a,first,'0421').status_code,200)
        self.assertEqual(self.login(b,second,'0521').status_code,200)
        with self.connection() as c:
            original=c.execute('SELECT expires_at FROM driver_sessions WHERE driver_id=1').fetchone()['expires_at']
            self.assertAlmostEqual((datetime.fromisoformat(original)-datetime.fromisoformat(main.now())).total_seconds(),
                                   43200,delta=10)
        self.assertEqual(self.client.post('/api/drivers/1/sessions/revoke',headers=self.admin).json()['revoked'],1)
        self.assertEqual(a.get('/api/driver/session').status_code,401)
        self.assertEqual(b.get('/api/driver/session').status_code,200)
        self.assertEqual(self.login(a,first,'0421').status_code,200)
        self.assertEqual(self.client.patch('/api/drivers/1',headers=self.admin,json={'active':False}).status_code,200)
        self.assertEqual(a.get('/api/driver/session').status_code,401)
        self.assertEqual(self.login(a,first,'0421').status_code,401)
        self.assertEqual(self.client.patch('/api/drivers/1',headers=self.admin,json={'active':True}).status_code,200)
        self.assertEqual(a.get('/api/driver/session').status_code,401)
        self.assertEqual(self.login(a,first,'0421').status_code,200)
        reset=self.client.post('/api/drivers/1/pin',headers=self.admin,json={'pin':'210641'})
        self.assertEqual(reset.status_code,200,reset.text)
        self.assertEqual(a.get('/api/driver/session').status_code,401)
        self.assertEqual(self.login(a,first,'0421').status_code,401)
        self.assertEqual(self.login(a,first,'210641').status_code,200)
        self.assertEqual(self.link(1),first)
        with self.connection() as c:
            c.execute("UPDATE driver_sessions SET expires_at='2000-01-01' WHERE driver_id=1")
        self.assertEqual(a.get('/api/driver/session').status_code,401)
        self.assertEqual(b.post('/api/driver/logout').status_code,200)
        self.assertEqual(b.get('/api/driver/session').status_code,401)


    def test_admin_clears_cooldown_and_four_digit_reset_preserves_zero(self):
        first,_=self.prepare_login()
        source=self.browser()
        for attempt in range(main.DRIVER_ACCOUNT_LIMIT-1):
            self.assertEqual(self.login(source,first,'8888').status_code,401)
        with self.connection() as c:
            c.execute("UPDATE driver_login_limits SET expires_at=expires_at-600 WHERE scope_key='driver:1'")
            old=c.execute("SELECT expires_at FROM driver_login_limits WHERE scope_key='driver:1'").fetchone()['expires_at']
        self.assertEqual(self.login(self.browser('192.0.2.70'),first,'8888').status_code,401)
        with self.connection() as c:
            locked=c.execute("SELECT expires_at FROM driver_login_limits WHERE scope_key='driver:1'").fetchone()['expires_at']
            self.assertGreaterEqual(locked-old,600)
        endpoint='/api/drivers/1/login/unlock'
        self.assertIn(self.client.post(endpoint).status_code,(401,403))
        self.assertEqual(self.login(source,first,'0421').status_code,401)
        self.assertTrue(self.client.post(endpoint,headers=self.admin).json()['cleared'])
        self.assertEqual(self.login(source,first,'0421').status_code,200)
        for pin,weak in (('0000',True),('0739',False)):
            result=self.client.post('/api/drivers/1/pin',headers=self.admin,json={'pin':pin})
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.json()['weak_pin'],weak)
            self.assertEqual(source.get('/api/driver/session').status_code,401)
            self.assertEqual(self.login(source,first,pin).status_code,200)

    def test_revoked_qr_and_legacy_device_session_and_moving_cookie(self):
        first,_=self.prepare_login()
        old_bearer={'Authorization':'Bearer synthetic-legacy-session'}
        with self.connection() as c:
            device=c.execute("SELECT id FROM driver_devices WHERE driver_id=1").fetchone()['id']
            c.execute('INSERT INTO driver_sessions(token_hash,driver_id,device_id,expires_at) VALUES(?,1,?,?)',
                      (main.thash('synthetic-legacy-session'),device,main.future_iso(hours=1)))
        self.assertEqual(self.client.get('/api/driver/session',headers=old_bearer).status_code,200)
        response=self.client.post(f'/api/driver-devices/{device}/revoke',headers=self.admin)
        self.assertEqual(response.status_code,200)
        self.assertEqual(self.client.get('/api/driver/session',headers=old_bearer).status_code,401)
        with self.connection() as c:
            c.execute('UPDATE driver_activation_tokens SET revoked_at=? WHERE driver_id=1',(main.now(),))
        self.assertEqual(self.client.get('/activate-driver/synthetic-old-driver-qr').status_code,404)
        self.assertEqual(self.client.post('/api/driver-activation/synthetic-old-driver-qr',json={'pin':'0421'}).status_code,401)
        first_browser=self.browser('192.0.2.81')
        self.assertEqual(self.login(first_browser,first,'0421').status_code,200)
        second_browser=self.browser('192.0.2.82')
        second_browser.cookies.update(first_browser.cookies)
        self.assertEqual(second_browser.get('/api/driver/session',headers={'User-Agent':'Different browser'}).status_code,200)

    def test_render_defaults_to_conservative_bucket_for_both_hostnames(self):
        first,_=self.prepare_login()
        with patch.dict(os.environ,{'RENDER':'true','DRIVER_RENDER_TRUST_CF_IP':'0'}), \
                patch.object(main,'DRIVER_SHARED_SOURCE_LIMIT',2):
            for host in ('lib.moving-match.com','library-logistics-singapore.onrender.com'):
                response=self.client.post('https://'+host+'/api/driver/unlock',
                    json={'login_id':first,'pin':'9999'},headers={'CF-Connecting-IP':'192.0.2.100','X-Forwarded-For':'192.0.2.101'})
                self.assertEqual(response.status_code,401)
            blocked=self.client.post('https://lib.moving-match.com/api/driver/unlock',
                json={'login_id':first,'pin':'0421'},headers={'CF-Connecting-IP':'192.0.2.102','X-Forwarded-For':'192.0.2.103'})
            self.assertEqual(blocked.status_code,429)
        with self.connection() as c:
            keys=[row['scope_key'] for row in c.execute("SELECT scope_key FROM driver_login_limits WHERE scope_key LIKE ?",('source:%',)).fetchall()]
        self.assertEqual(keys,['source:shared-ingress'])

    def test_pin_sessions_preserve_cross_line_assignment_isolation(self):
        first,second=self.prepare_login()
        day=main.today()
        with self.connection() as c:
            c.execute("DELETE FROM deliveries WHERE service_date=?",(day,))
            c.execute("""INSERT INTO daily_routes(service_date,route_id,driver_id) VALUES(?,1,1)
                ON CONFLICT(service_date,route_id) DO UPDATE SET driver_id=1""",(day,))
            route=c.execute('SELECT id FROM daily_routes WHERE service_date=? AND route_id=1',(day,)).fetchone()['id']
            stop=c.execute("""INSERT INTO deliveries(service_date,daily_route_id,branch_id,status)
                VALUES(?,?,1,'WAITING_DRIVER')""",(day,route)).lastrowid
            c.execute('INSERT INTO delivery_driver_assignments(delivery_id,driver_id,assigned_at) VALUES(?,2,?)',
                      (stop,main.now()))
        a,b=self.browser(),self.browser()
        self.assertEqual(self.login(a,first,'0421').status_code,200)
        self.assertEqual(self.login(b,second,'0521').status_code,200)
        self.assertNotIn(stop,[row['id'] for row in a.get('/api/driver/today').json()])
        assigned=next(row for row in b.get('/api/driver/today').json() if row['id']==stop)
        self.assertEqual(assigned['is_support'],1)
        endpoint=f'/api/driver/deliveries/{stop}/outbound'
        self.assertEqual(a.patch(endpoint,json={'qty':7}).status_code,403)
        self.assertEqual(b.patch(endpoint,json={'qty':7},headers={'Origin':'https://other.example'}).status_code,403)
        self.assertEqual(b.patch(endpoint,json={'qty':7}).status_code,200)


class SQLiteDriverLoginTests(DriverLoginCases,unittest.TestCase):
    setUp=fixture.V194Tests.setUp
    connection=fixture.V194Tests.connection
