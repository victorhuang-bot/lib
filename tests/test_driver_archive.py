"""Archived driver segments preserve delivery, signature, and report data."""
import unittest
from unittest.mock import patch
import test_v194 as fixture
from app import main


class DriverArchiveCases:
    @patch.object(main,'today',return_value='2026-12-28')
    def test_archive_batch_restore_scoped_and_nonmutating(self,_):
        with self.connection() as c:
            c.execute("INSERT INTO drivers(id,name,active) VALUES(99,'支援測試',1)")
            for driver in (1,99):
                c.execute('INSERT INTO driver_sessions(token_hash,driver_id,expires_at) VALUES(?,?,?)',
                          (main.thash(f'archive-{driver}'),driver,main.future_iso(hours=1)))
            ids={}
            for day in ('2026-12-10','2026-12-11','2026-12-28','2027-01-01'):
                c.execute('INSERT INTO daily_routes(service_date,route_id,driver_id) VALUES(?,1,1) ON CONFLICT(service_date,route_id) DO NOTHING',(day,))
                rid=c.execute('SELECT id FROM daily_routes WHERE service_date=? AND route_id=1',(day,)).fetchone()['id']
                c.execute('UPDATE daily_routes SET driver_id=1 WHERE id=?',(rid,))
                ids[day]=rid
                for bid in (1,2):
                    c.execute('DELETE FROM deliveries WHERE service_date=? AND branch_id=?',(day,bid))
                    did=c.execute("INSERT INTO deliveries(service_date,daily_route_id,branch_id,status,document_final,outbound_final) VALUES(?,?,?,?,0,3)",
                                  (day,rid,bid,'STOP_COMPLETED' if day=='2026-12-11' or bid==2 else 'WAITING_DRIVER')).lastrowid
                    if bid==2:
                        c.execute('INSERT INTO delivery_driver_assignments(delivery_id,driver_id,assigned_at) VALUES(?,?,?)',(did,99,main.now()))
            c.execute("INSERT INTO daily_reports(service_date,status) VALUES('2026-12-10','OPEN')")
        def snapshot():
            with self.connection() as c:
                return [[dict(r) for r in c.execute('SELECT * FROM '+name+' ORDER BY id')] for name in ('deliveries','daily_routes','daily_reports','route_segment_signatures')]
        before=snapshot()
        url='/api/history/driver-archives'
        def driver(did):return {'Authorization':f'Bearer archive-{did}'}
        def pending(did):
            r=self.client.get('/api/driver/routes/history-pending',headers=driver(did))
            self.assertEqual(r.status_code,200,r.text)
            return {x['id'] for x in r.json()['routes']}
        def seg(day,did=1):return {'daily_route_id':ids[day],'driver_id':did}
        def change(segs,action='archive',headers=None):
            return self.client.post(url,headers=headers or self.admin,json={'action':action,'segments':segs,'reason':'紙本核對後管理封存'})
        self.assertEqual(self.client.get(url,headers=driver(1)).status_code,401)
        self.assertGreaterEqual(change([seg('2026-12-10')],headers=driver(1)).status_code,400)
        self.assertIn(ids['2026-12-10'],pending(1))
        self.assertIn(ids['2026-12-10'],pending(99))
        listed=self.client.get(url,headers=self.admin).json()
        self.assertTrue(any(x['daily_route_id']==ids['2026-12-10'] and x['driver_id']==1 and x['completed']==0 for x in listed))
        self.assertGreaterEqual(change([seg('2026-12-10'),seg('2026-12-28')]).status_code,400)
        self.assertIn(ids['2026-12-10'],pending(1))
        self.assertGreaterEqual(change([seg('2027-01-01')]).status_code,400)
        r=change([seg('2026-12-10'),seg('2026-12-11')])
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['changed'],2)
        self.assertNotIn(ids['2026-12-10'],pending(1))
        self.assertNotIn(ids['2026-12-11'],pending(1))
        self.assertIn(ids['2026-12-10'],pending(99))
        archived=self.client.get(url,headers=self.admin).json()
        self.assertTrue(any(x['daily_route_id']==ids['2026-12-10'] and x['driver_id']==1 and x['archived']==1 for x in archived))
        self.assertEqual(snapshot(),before)
        history=self.client.get('/api/driver/history',headers=driver(1),params={'month':'2026-12'}).json()
        self.assertTrue(any(x['service_date']=='2026-12-10' for x in history['records']))
        sig='/api/driver/routes/'+str(ids['2026-12-11'])+'/segment-sign'
        self.assertEqual(self.client.post(sig,headers=driver(1),json={'signature':fixture.PNG}).status_code,409)
        self.assertEqual(change([seg('2026-12-10'),seg('2026-12-11')],'restore').status_code,200)
        self.assertIn(ids['2026-12-10'],pending(1))
        self.assertIn(ids['2026-12-11'],pending(1))
        self.assertEqual(snapshot(),before)
        with self.connection() as c:
            events=c.execute("SELECT action,reason FROM audit_logs WHERE action IN ('DRIVER_HISTORY_ARCHIVE','DRIVER_HISTORY_RESTORE') ORDER BY id").fetchall()
            self.assertEqual([x['action'] for x in events],['DRIVER_HISTORY_ARCHIVE']*2+['DRIVER_HISTORY_RESTORE']*2)
            self.assertTrue(all(x['reason'] for x in events))
        self.assertEqual(self.client.post(sig,headers=driver(1),json={'signature':fixture.PNG}).status_code,200)
        self.assertGreaterEqual(change([seg('2026-12-11')]).status_code,400)


class DriverArchiveTests(DriverArchiveCases,unittest.TestCase):
    setUp=fixture.V194Tests.setUp
    connection=fixture.V194Tests.connection
