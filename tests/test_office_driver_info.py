import unittest
from unittest.mock import patch

import test_v194 as fixture
from test_branch_document_correction import DocumentCorrectionCases, signature
from app import main


class OfficeDriverInfoCases:
    def exercise_route_three(self, day, historical):
        did, rid, signer = self.prepare_stop(day)
        with self.connection() as c:
            c.execute("UPDATE routes SET code='FIXTURE-3' WHERE code='3' AND id<>1")
            c.execute("UPDATE routes SET code='3' WHERE id=1")
            c.execute("UPDATE branches SET name='總館' WHERE id=1")
            c.execute("UPDATE branches SET name='視聽室' WHERE id=2")
            c.execute("""UPDATE deliveries SET status='WAITING_DRIVER',document_return_final=NULL,
                         inbound_final=NULL,outbound_final=?,outbound_original=? WHERE id=?""",
                      (39 if historical else None,39 if historical else None,did))
            second=c.execute("""INSERT INTO deliveries(service_date,daily_route_id,branch_id,status,document_final,
                   outbound_original,outbound_final) VALUES(?,?,2,'WAITING_DRIVER',0,?,?)""",
                   (day,rid,1 if historical else None,1 if historical else None)).lastrowid
            c.execute('UPDATE branch_sessions SET delivery_id=? WHERE branch_id=2',(second,))
        other_signer=self.ok(self.post('/api/branch-session/signers',{'name':'視聽室測試簽收人'},'branch-two'))['id']

        def save(stop, **changes):
            payload={'mode':'draft','service_date':day,'reason':'司機資訊核實代填',
                     'row_version':self.row(stop)['row_version']}
            return self.post(f'/api/office-driver-info/{stop}',payload|changes,'SECRETARIAT')

        self.assertEqual(self.post(f'/api/office-driver-info/{did}',{},'driver-1').status_code,401)
        self.assertEqual(save(did,signature=signature(3)).status_code,400)
        self.assertEqual(save(did,outbound=1.5).status_code,400)
        self.assertEqual(save(did,inbound=-1).status_code,400)
        draft=self.ok(save(did,outbound=39,document_return=0,note='核實數量'))
        self.assertEqual(self.row(did)['status'],'WAITING_DRIVER')
        self.assertIsNone(self.row(did)['document_return_final'])
        rows=self.ok(self.client.get('/api/office-driver-info?service_date='+day,headers=self.admin))['stops']
        self.assertEqual({row['branch_name'] for row in rows},{'總館','視聽室'})
        self.assertEqual(next(row for row in rows if row['id']==did)['draft']['quantities']['document_return'],0)
        self.assertEqual(save(did,row_version=draft['row_version']-1).status_code,409)
        with self.connection() as c:
            c.execute('INSERT INTO delivery_driver_assignments(delivery_id,driver_id) VALUES(?,2)',(second,))
        for stop, outbound in ((did,39),(second,1)):
            self.ok(save(stop,mode='submit',outbound=outbound,document_return=0,note='核實數量'))
            row=self.row(stop)
            self.assertEqual(row['status'],'LATE_BRANCH_PENDING' if historical else 'WAITING_BRANCH')
            self.assertIsNone(row['branch_signature'])
            self.assertIsNone(row['driver_confirmed_at'])
            self.assertEqual(row['document_return_final'],0)
            self.assertIsNone(row['inbound_final'])
        if historical:
            tasks=self.ok(self.client.get('/api/branch-session/tasks',headers=self.headers))
            self.assertEqual(tasks['historical'][0]['id'],did)
            self.assertEqual(self.post(f'/api/driver/routes/{rid}/segment-sign',
                                      {'signature':signature(6)},'driver-1').status_code,409)
        for stop, branch, person, driver in ((did,'branch-one',signer,'driver-1'),(second,'branch-two',other_signer,'driver-2')):
            self.ok(self.post('/api/branch-session/select-task',{'delivery_id':stop},branch))
            self.ok(self.post('/api/branch-session/sign',{'delivery_id':stop,'row_version':self.row(stop)['row_version'],
                'signer_id':person,'signature':signature(5),'inbound':7},branch))
            self.assertEqual(self.row(stop)['status'],'WAITING_DRIVER_CONFIRM')
            self.assertIsNone(self.row(stop)['driver_confirmed_at'])
            driver_stops=self.ok(self.client.get('/api/driver/today',headers=self.auth(driver)))
            self.assertIn(stop,[row['id'] for row in driver_stops])
            self.assertEqual(save(stop,mode='submit',outbound=91).status_code,409)
            self.ok(self.confirm(stop,None,driver))
            self.ok(self.post(f'/api/driver/routes/{rid}/segment-sign',{'signature':signature(6)},driver))
            self.assertEqual(self.post(f'/api/driver/routes/{rid}/segment-sign',{'signature':signature(7)},driver).status_code,409)
        self.ok(self.post(f'/api/routes/{rid}/secretary-sign',{'signature':signature(8)},'SECRETARY'))
        month=self.ok(self.client.get('/api/reports/monthly-route-summary?month=2026-12',headers=self.admin))
        self.assertEqual(month['totals']['3']['outbound'],40)
        expected=[('3',1,7),('3',39,7)]
        with self.connection() as c:
            report=main.report_rows(c,day,day)
            self.assertEqual(sorted((row['路線'],row['圖書送出'],row['圖書收回']) for row in report),expected)
            events=[dict(row) for row in c.execute("""SELECT role,reason FROM audit_logs
                WHERE action='OFFICE_DRIVER_INFO_SUBMITTED' ORDER BY id""").fetchall()]
            self.assertEqual(events,[{'role':'SECRETARIAT','reason':'司機資訊核實代填'}]*2)

    @patch.object(main,'today',return_value='2026-12-07')
    def test_december_4_route_three_historical(self,_):
        self.exercise_route_three('2026-12-04',True)

    @patch.object(main,'today',return_value='2026-12-07')
    def test_december_7_route_three_same_day(self,_):
        self.exercise_route_three('2026-12-07',False)


class SQLiteOfficeDriverInfoTests(OfficeDriverInfoCases, DocumentCorrectionCases, unittest.TestCase):
    setUp=fixture.V194Tests.setUp
    connection=fixture.V194Tests.connection
