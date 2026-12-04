import unittest

import test_v194 as fixture
from test_branch_document_correction import DocumentCorrectionCases, signature
from app import main


class DisabledReceiptCases:
    def test_disabled_unstarted_neither_rebuilt_nor_counted_for_signoff(self):
        did, rid, signer = self.prepare_stop()
        day=main.today()
        future=main.next_service_date()
        with self.connection() as c:
            c.execute('UPDATE branches SET active=0 WHERE id=2')
            c.execute("""INSERT INTO delivery_exceptions(service_date,branch_id,exception_type)
                         VALUES(?,2,'ADD') ON CONFLICT(service_date,branch_id) DO NOTHING""",(future,))
            main.rebuild_service_date(c,future)
            self.assertIsNone(c.execute('SELECT id FROM deliveries WHERE service_date=? AND branch_id=2',(future,)).fetchone())
            dormant=c.execute("""INSERT INTO deliveries(service_date,branch_id,daily_route_id,status)
                VALUES(?,2,?,'WAITING_BRANCH')""",(day,rid)).lastrowid
        rows=self.ok(self.client.get('/api/driver/today',headers=self.auth('driver-1')))
        self.assertEqual([r['id'] for r in rows],[did])
        for role in ('admin','SECRETARY','SECRETARIAT'):
            rows=self.ok(self.client.get('/api/dashboard/deliveries',headers=self.auth(role)))
            self.assertNotIn(dormant,[r['id'] for r in rows])
        dispatch=self.ok(self.client.get('/api/emergency-dispatch',headers=self.admin))
        self.assertNotIn(dormant,[stop['id'] for route in dispatch['routes'] for stop in route['stops']])
        self.ok(self.post('/api/branch-session/sign',self.payload(did,signer,document=5)))
        self.ok(self.confirm(did,None))
        self.ok(self.post(f'/api/driver/routes/{rid}/segment-sign',{'signature':signature(8)},'driver-1'))
        self.ok(self.post(f'/api/routes/{rid}/secretary-sign',{'signature':signature(9)},'SECRETARY'))
        self.assertEqual(self.row(dormant)['status'],'WAITING_BRANCH')
        with self.connection() as c:
            c.execute("UPDATE deliveries SET status='VOID' WHERE id=?",(dormant,))
        archived=self.ok(self.client.get('/api/dashboard/deliveries',headers=self.admin))
        self.assertNotIn(dormant,[r['id'] for r in archived])
        with self.connection() as c:
            c.execute("""UPDATE deliveries SET status='STOP_COMPLETED',branch_signature=?,
                branch_signed_at=?,inbound_final=7 WHERE id=?""",(signature(7),main.now(),dormant))
            self.assertEqual(sorted(row['圖書收回'] for row in main.report_rows(c,day,day)),[7,44])

    def test_pending_driver_request_four_field_review_preserves_zero_and_original(self):
        did, _, signer=self.prepare_stop()
        self.ok(self.post('/api/branch-session/sign',self.payload(did,signer,document=5)))
        self.ok(self.post(f'/api/driver/deliveries/{did}/request-correction',{'note':'核對四欄'},'driver-1'))
        before=self.row(did)
        with self.connection() as c:
            main.audit(c,'SYSTEM','fixture','MAINTENANCE','OFFICE_QUANTITY_CORRECTION_DRAFT',
                'DELIVERY',did,after={'row_version':before['row_version'],'quantities':{'document_return':0,'inbound':8}},
                reason='待分館確認')
        page=self.ok(self.client.get('/api/branch-session/today',headers=self.headers))
        self.assertEqual(page['office_quantity_draft']['quantities'],{'document_return':0,'inbound':8})
        self.assertEqual((page['document_return_final'],page['inbound_final']),(22,44))
        payload=self.payload(did,signer,document=5,offset=8,document_return=0,inbound=8)
        self.assertEqual(self.post('/api/branch-session/correct',payload|{'row_version':-1}).status_code,409)
        self.assertEqual(self.post('/api/branch-session/correct',payload|{'inbound':1.5}).status_code,400)
        self.ok(self.post('/api/branch-session/correct',payload))
        self.assertEqual(self.row(did)['document_return_final'],22)
        self.assertEqual(self.row(did)['inbound_final'],44)
        proposal=self.driver_proposal(did)
        self.ok(self.confirm(did,proposal['id']))
        final=self.row(did)
        self.assertEqual((final['document_return_final'],final['inbound_final']),(0,8))
        self.assertEqual(final['branch_signature'],before['branch_signature'])
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT status FROM corrections WHERE delivery_id=?',(did,)).fetchone()['status'],'RESOLVED')

    def test_unsigned_office_assistance_keeps_missing_quantities_and_checks_version(self):
        did, _, _=self.prepare_stop()
        with self.connection() as c:
            c.execute('UPDATE deliveries SET inbound_final=NULL WHERE id=?',(did,))
        endpoint=f'/api/deliveries/{did}/assist-correct'
        rev=self.row(did)['row_version']
        stale=self.client.patch(endpoint,headers=self.admin,json={'row_version':rev-1,'inbound':0})
        self.assertEqual(stale.status_code,409)
        self.ok(self.client.patch(endpoint,headers=self.admin,json={'row_version':rev,'document_return':0}))
        updated=self.row(did)
        self.assertIsNone(updated['inbound_final'])
        self.assertEqual(updated['document_return_final'],0)
        self.assertIsNone(updated['branch_signature'])


class SQLiteDisabledReceiptTests(DisabledReceiptCases, DocumentCorrectionCases, unittest.TestCase):
    setUp=fixture.V194Tests.setUp
    connection=fixture.V194Tests.connection
