"""Driver history: calendar bounds, station ownership and read-only records."""
import unittest
from unittest.mock import patch
import test_v194 as fixture
from app import main


class DriverHistoryTests(unittest.TestCase):
    setUp=fixture.V194Tests.setUp
    connection=fixture.V194Tests.connection

    def test_driver_history_scope_and_month_bounds(self):
        # Freeze the Taiwan service date, but keep session expiry real.
        with self.connection() as c:
            c.execute("INSERT INTO drivers(id,name,active) VALUES(2,'測試司機乙',1) ON CONFLICT(id) DO UPDATE SET active=1")
            for driver in (1,2):
                c.execute('INSERT INTO driver_sessions(token_hash,driver_id,expires_at) VALUES(?,?,?)',
                          (main.thash(f'history-{driver}'),driver,main.future_iso(hours=1)))
            ids={}
            for label,day,branch,status,owner in [
                ('old','2025-12-31',1,'STOP_COMPLETED',None),
                ('earliest','2026-01-01',1,'STOP_COMPLETED',None),
                ('prior','2026-11-03',1,'STOP_COMPLETED',None),
                ('support','2026-12-17',1,'STOP_COMPLETED',2),
                ('own','2026-12-18',1,'STOP_COMPLETED',None),
                ('void','2026-12-18',2,'VOID',None),
                ('future','2026-12-19',1,'STOP_COMPLETED',None)]:
                c.execute('INSERT INTO daily_routes(service_date,route_id,driver_id) VALUES(?,1,1) ON CONFLICT(service_date,route_id) DO NOTHING',(day,))
                rid=c.execute('SELECT id FROM daily_routes WHERE service_date=? AND route_id=1',(day,)).fetchone()['id']
                c.execute('UPDATE daily_routes SET driver_id=1 WHERE id=?',(rid,))
                c.execute('DELETE FROM deliveries WHERE service_date=? AND branch_id=?',(day,branch))
                did=c.execute('''INSERT INTO deliveries(service_date,daily_route_id,branch_id,status,
                  document_final,document_return_final,outbound_final,inbound_final,branch_signature)
                  VALUES(?,?,?,?,0,NULL,12,8,'private-signature')''',(day,rid,branch,status)).lastrowid
                ids[label]=did
                if owner:
                    c.execute('INSERT INTO delivery_driver_assignments(delivery_id,driver_id,assigned_at) VALUES(?,?,?)',
                              (did,owner,main.now()))
            before=[tuple(r) for r in c.execute('SELECT * FROM deliveries ORDER BY id')]
        def fetch(month=None,driver=1):
            return self.client.get('/api/driver/history',params={} if month is None else {'month':month},
                headers={'Authorization':f'Bearer history-{driver}'})
        with patch.object(main,'today',return_value='2026-12-18'):
            self.assertEqual(self.client.get('/api/driver/history').status_code,401)
            self.assertEqual(self.client.get('/api/driver/history',headers=self.headers).status_code,401)
            for bad in ('2025-12','2027-01','2026-13','2026-1',''):
                self.assertEqual(fetch(bad).status_code,400)
            response=fetch()
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.headers['cache-control'],'no-store')
            data=response.json()
            self.assertEqual(len(data['months']),12)
            self.assertEqual(data['months'][-1],'2026-01')
            tracked={r['id']:r for r in data['records'] if r['id'] in ids.values()}
            self.assertEqual(set(tracked),{ids['own']})
            self.assertEqual(tracked[ids['own']]['document_final'],0)
            self.assertIsNone(tracked[ids['own']]['document_return_final'])
            self.assertNotIn('branch_signature',tracked[ids['own']])
            other={r['id']:r for r in fetch(driver=2).json()['records'] if r['id'] in ids.values()}
            self.assertEqual(set(other),{ids['support']})
            self.assertEqual(other[ids['support']]['is_support'],1)
            for month,label in [('2026-01','earliest'),('2026-11','prior')]:
                self.assertIn(ids[label],{r['id'] for r in fetch(month).json()['records']})
        with self.connection() as c:
            self.assertEqual(before,[tuple(r) for r in c.execute('SELECT * FROM deliveries ORDER BY id')])

    @patch.object(main,'today',return_value='2026-12-18')
    def test_historical_route_signing_and_blockers(self,_):
        with self.connection() as c:
            c.execute("INSERT INTO drivers(id,name,active) VALUES(2,'支援',1) ON CONFLICT(id) DO UPDATE SET active=1")
            for driver in (1,2):
                c.execute('INSERT INTO driver_sessions(token_hash,driver_id,expires_at) VALUES(?,?,?)',
                          (main.thash(f'pending-{driver}'),driver,main.future_iso(hours=1)))
            routes={}
            for label,day,status in [('own','2026-12-10','STOP_COMPLETED'),
                    ('unfinished','2026-12-11','WAITING_DRIVER'),('locked','2026-12-12','STOP_COMPLETED'),
                    ('old','2025-12-01','STOP_COMPLETED'),('future','2026-12-19','STOP_COMPLETED'),
                    ('legacy','2026-12-13','STOP_COMPLETED'),('support','2026-12-14','STOP_COMPLETED'),
                    ('deferred','2026-12-15','LATE_BRANCH_PENDING')]:
                c.execute('INSERT INTO daily_routes(service_date,route_id,driver_id) VALUES(?,1,1) ON CONFLICT(service_date,route_id) DO NOTHING',(day,))
                rid=c.execute('SELECT id FROM daily_routes WHERE service_date=? AND route_id=1',(day,)).fetchone()['id']
                c.execute('UPDATE daily_routes SET driver_id=1 WHERE id=?',(rid,))
                c.execute('DELETE FROM deliveries WHERE service_date=? AND branch_id=1',(day,))
                did=c.execute("INSERT INTO deliveries(service_date,daily_route_id,branch_id,status) VALUES(?,?,1,?)",(day,rid,status)).lastrowid
                routes[label]=rid
                if label=='locked':
                    c.execute("INSERT INTO daily_reports(service_date,status) VALUES(?,'LOCKED')",(day,))
                if label=='legacy':
                    c.execute("UPDATE daily_routes SET driver_signature='legacy' WHERE id=?",(rid,))
                if label=='support':
                    c.execute('INSERT INTO delivery_driver_assignments(delivery_id,driver_id,assigned_at) VALUES(?,2,?)',(did,main.now()))
        def headers(driver):return {'Authorization':f'Bearer pending-{driver}'}
        def fetch(driver=1):
            response=self.client.get('/api/driver/routes/history-pending',headers=headers(driver))
            self.assertEqual(response.status_code,200,response.text)
            return {r['id']:r for r in response.json()['routes']}
        def sign(label,driver=1):
            return self.client.post(f"/api/driver/routes/{routes[label]}/segment-sign",
                headers=headers(driver),json={'signature':fixture.PNG})
        self.assertEqual(self.client.get('/api/driver/routes/history-pending').status_code,401)
        pending=fetch()
        self.assertEqual(set(pending)&set(routes.values()),{routes[k] for k in ('own','unfinished','locked','deferred')})
        self.assertEqual(pending[routes['own']]['blocked_reason'],'')
        self.assertEqual(pending[routes['deferred']]['blocked_reason'],'')
        self.assertTrue(pending[routes['unfinished']]['blocked_reason'])
        self.assertTrue(pending[routes['locked']]['blocked_reason'])
        self.assertIn(routes['support'],fetch(2))
        for label in ('unfinished','locked','legacy','support','old','future'):
            self.assertGreaterEqual(sign(label).status_code,400,label)
        self.assertEqual(sign('own',2).status_code,409)
        self.assertEqual(sign('own').status_code,200)
        self.assertEqual(sign('own').status_code,409)
        self.assertNotIn(routes['own'],fetch())
        self.assertEqual(sign('deferred').status_code,200)
        self.assertEqual(sign('support',2).status_code,200)
        with self.connection() as c:
            row=c.execute('SELECT service_date,driver_id,signed_at FROM route_segment_signatures WHERE daily_route_id=?',(routes['own'],)).fetchone()
            self.assertEqual((row['service_date'],row['driver_id']),('2026-12-10',1))
            self.assertTrue(row['signed_at'])

    def test_reactivate_existing_signer_same_id(self):
        url='/api/branch-session/signers'
        created=self.client.post(url,headers=self.headers,json={'name':'恢復測試'}).json()
        sid=created['id']
        self.assertEqual(self.client.patch(f'{url}/{sid}',headers=self.headers,json={'active':False}).status_code,200)
        self.assertEqual(self.client.get(url,headers=self.headers).json(),[])
        self.assertEqual(self.client.patch(f'{url}/{sid}',headers=self.other,json={'active':True}).status_code,404)
        restored=self.client.patch(f'{url}/{sid}',headers=self.headers,json={'active':True})
        self.assertEqual(restored.status_code,200,restored.text)
        self.assertEqual(restored.json()['id'],sid)
        self.assertEqual(self.client.get(url,headers=self.headers).json()[0]['active'],1)
