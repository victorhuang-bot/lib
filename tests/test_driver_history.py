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
