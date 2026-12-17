"""Past-date office signing without rewriting original receipts or driver signatures."""
from datetime import date, timedelta
from unittest.mock import patch
import unittest

import test_v194 as fixture
from app import main
from test_branch_document_correction import signature


class HistoricalOfficeSigningCases:
    def prepare(self, offset=-1, open_report=False):
        today = date.fromisoformat(main.today())
        day = (today + timedelta(days=offset)).isoformat()
        stamp = main.now()
        with self.connection() as c:
            for role, uid in [('SECRETARY', 990101), ('SECRETARIAT', 990102)]:
                c.execute('INSERT INTO users(id,username,role) VALUES(?,?,?)', (uid, 'historical-'+role, role))
                c.execute('INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)',
                          (main.thash('historical-'+role),uid,main.future_iso(hours=1)))
            c.execute("INSERT INTO daily_routes(id,service_date,route_id,driver_id,status,driver_signed_at) VALUES(990301,?,1,1,'DRIVER_SIGNED',?)", (day,stamp))
            c.execute("INSERT INTO deliveries(id,service_date,daily_route_id,branch_id,status,document_final,document_return_final,outbound_final,inbound_final,signer_name,branch_signature,branch_signed_at,driver_confirmed_at) VALUES(990301,?,990301,1,'STOP_COMPLETED',0,2,40,22,'合成分館',?,?,?)", (day,signature(1),stamp,stamp))
            c.execute("INSERT INTO route_segment_signatures(service_date,daily_route_id,driver_id,signature,signed_at) VALUES(?,990301,1,?,?)", (day,signature(2),stamp))
            if open_report:
                c.execute("INSERT INTO daily_reports(service_date,status) VALUES(?,'OPEN')", (day,))
        self.day=day
        self.secretary={'Authorization':'Bearer historical-SECRETARY'}
        self.secretariat={'Authorization':'Bearer historical-SECRETARIAT'}

    def status(self, suffix=''):
        response=self.client.get('/api/secretary/sign-status?service_date='+self.day+suffix,headers=self.secretariat)
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def sign_route(self, headers=None, rid=990301, ink=3):
        return self.client.post(f'/api/routes/{rid}/secretary-sign',headers=headers or self.secretary,json={'signature':signature(ink)})

    def sign_day(self, headers=None, ink=4):
        return self.client.post('/api/secretary/final-sign',headers=headers or self.secretary,json={'signature':signature(ink),'service_date':self.day})

    def originals(self):
        with self.connection() as c:
            return {table:[dict(row) for row in c.execute('SELECT * FROM '+table+' ORDER BY id').fetchall()]
                    for table in ('deliveries','route_segment_signatures')}

    def test_yesterday_first_route_and_daily_signature_preserve_originals(self):
        self.prepare()
        self.assertTrue(self.status()['routes'][0]['can_office_sign'])
        self.assertFalse(self.status()['can_final_sign'])
        before=self.originals()
        self.assertEqual(self.sign_day().status_code,409)
        result=self.sign_route(self.secretariat)
        self.assertEqual(result.status_code,200,result.text)
        self.assertTrue(self.status()['can_final_sign'])
        result=self.sign_day(self.secretariat)
        self.assertEqual(result.status_code,200,result.text)
        result=self.status()
        self.assertFalse(result['can_final_sign'])
        self.assertFalse(result['routes'][0]['can_office_sign'])
        self.assertEqual(result['report']['status'],'LOCKED')
        self.assertEqual(result['report']['secretary_signed_at'][:10],main.today())
        self.assertEqual(result['routes'][0]['secretary_signed_at'][:10],main.today())
        self.assertEqual(self.originals(),before)
        self.assertEqual(self.sign_route(ink=5).status_code,409)
        self.assertEqual(self.sign_day(ink=6).status_code,409)

    def test_last_month_open_report_can_be_signed(self):
        self.prepare(offset=-40,open_report=True)
        self.assertTrue(self.status()['routes'][0]['can_office_sign'])
        self.assertEqual(self.sign_route().status_code,200)
        self.assertEqual(self.sign_day().status_code,200)
        self.assertEqual(self.status()['report']['service_date'],self.day)

    def test_future_dates_cannot_be_signed(self):
        self.prepare(offset=1)
        self.assertFalse(self.status()['routes'][0]['can_office_sign'])
        self.assertEqual(self.sign_route().status_code,409)
        self.assertEqual(self.sign_day().status_code,409)

    def test_filtered_route_cannot_make_incomplete_day_eligible(self):
        self.prepare()
        with self.connection() as c:
            c.execute("INSERT INTO routes(id,code,name,active) VALUES(990302,'HIST_TEST','合成另一線',1)")
            c.execute("INSERT INTO daily_routes(id,service_date,route_id,driver_id,status) VALUES(990302,?,990302,1,'ACTIVE')",(self.day,))
            c.execute("INSERT INTO deliveries(id,service_date,daily_route_id,branch_id,status,document_final) VALUES(990302,?,990302,2,'STOP_COMPLETED',0)",(self.day,))
        self.assertEqual(self.sign_route().status_code,200)
        first=self.status()['routes']
        code=next(r['code'] for r in first if r['id']==990301)
        filtered=self.status('&route='+str(code))
        self.assertEqual(len(filtered['routes']),1)
        self.assertFalse(filtered['all_required_routes_office_signed'])
        self.assertFalse(filtered['can_final_sign'])
        self.assertEqual(self.sign_day().status_code,409)
        self.assertFalse(next(r for r in first if r['id']==990302)['can_office_sign'])

    def test_pending_correction_and_roles_remain_protected(self):
        self.prepare()
        self.assertEqual(self.sign_route(self.admin).status_code,403)
        with self.connection() as c:
            c.execute("UPDATE deliveries SET status='WAITING_DRIVER_RECONFIRM' WHERE id=990301")
            main.audit(c,'BRANCH',1,'BRANCH','BRANCH_DOCUMENT_PROPOSED','DELIVERY',990301,after={})
        self.assertFalse(self.status()['routes'][0]['can_office_sign'])
        self.assertEqual(self.sign_route().status_code,409)
        self.assertEqual(self.sign_day().status_code,409)


class HistoricalOfficeSigningTests(HistoricalOfficeSigningCases, unittest.TestCase):
    setUp=fixture.V194Tests.setUp
    connection=fixture.V194Tests.connection


if __name__=='__main__':
    unittest.main()
