"""Isolated regressions: branch can sign without a driver opening the task."""
import unittest
from unittest.mock import patch
from datetime import date, timedelta

import test_v194 as fixture
from test_branch_document_correction import DocumentCorrectionCases, signature
from app import main


class IndependentReceiptCases:
    def independent_payload(self, did, signer, **changes):
        day=self.row(did)['service_date']
        return self.payload(did, signer, document=5, offset=7,
            receipt_at=day+'T10:30', note='合成點收',
            actual_received=True,
            quantity_review={'document':5,'document_return':22,'outbound':33,'inbound':44},
            **changes)

    def test_scheduled_branch_login_creates_day_without_driver_and_excludes_closed(self):
        day=main.today()
        with self.connection() as c:
            c.execute('DELETE FROM deliveries WHERE service_date=?',(day,))
            c.execute("UPDATE branches SET active=1,delivery_weekdays=?,pin_hash=?,access_token_hash=? WHERE id=1",
                      (str(date.fromisoformat(day).isoweekday()),main.hash_secret('2468'),main.thash('fixture-qr')))
            c.execute("UPDATE branches SET active=1,delivery_weekdays=? WHERE id=2",
                      (str(date.fromisoformat(day).isoweekday()),))
            c.execute("INSERT INTO delivery_exceptions(service_date,branch_id,exception_type) VALUES(?,2,'STOP')",(day,))
        def login():
            return self.ok(self.client.post('/api/branch-session/verify',json={'token':'fixture-qr','pin':'2468'}))
        first,second=login(),login()
        self.assertEqual(first['service_date'],day)
        for session in (first,second):
            view=self.ok(self.client.get('/api/branch-session/today',headers=self.auth(session['session'])))
            self.assertTrue(view['can_sign'])
            self.assertTrue(view['requires_actual_receipt'])
            self.assertEqual(view['status'],'WAITING_SECRETARY')
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) n FROM deliveries WHERE branch_id=1 AND service_date=?',(day,)).fetchone()['n'],1)
            self.assertEqual(c.execute('SELECT COUNT(*) n FROM deliveries WHERE branch_id=2 AND service_date=?',(day,)).fetchone()['n'],0)

    def test_driver_prefill_survives_rollover_and_stale_day_update_is_rejected(self):
        evening='2026-12-15'
        delivery_day='2026-12-16'
        did,_,_=self.prepare_stop(delivery_day)
        with self.connection() as c:
            c.execute("UPDATE deliveries SET outbound_original=NULL,outbound_final=NULL,status='WAITING_DRIVER' WHERE id=?",(did,))
        headers=self.auth('driver-1')
        prefill=f'/api/driver/deliveries/{did}/tomorrow-prefill'
        with patch.object(main,'today',return_value=evening):
            self.ok(self.client.patch(prefill,headers=headers,json={'qty':3}))
            rows=self.ok(self.client.get('/api/driver/tomorrow-prefill',headers=headers))['rows']
            self.assertEqual(next(row for row in rows if row['id']==did)['outbound_final'],3)
            self.assertEqual(self.row(did)['status'],'WAITING_DRIVER')
        with patch.object(main,'today',return_value=delivery_day):
            with self.connection() as c:
                main.rebuild_service_date(c,delivery_day)
            self.assertEqual(self.client.patch(prefill,headers=headers,json={'qty':4}).status_code,409)
            rows=self.ok(self.client.get('/api/driver/today',headers=headers))
            row=next(row for row in rows if row['id']==did)
            self.assertEqual(row['outbound_final'],3)
            self.assertEqual(row['status'],'WAITING_BRANCH')
            with self.connection() as c:
                main.activate_today_prefills(c)
                self.assertEqual(c.execute("SELECT COUNT(*) n FROM audit_logs WHERE entity_type='DELIVERY' AND entity_id=? AND action='DRIVER_PREFILL_READY'",(str(did),)).fetchone()['n'],1)
            endpoint=f'/api/driver/deliveries/{did}/outbound'
            self.ok(self.client.patch(endpoint,headers=headers,json={'qty':5,'row_version':row['row_version']}))
            stale=self.client.patch(endpoint,headers=headers,json={'qty':4,'row_version':row['row_version']})
            self.assertEqual(stale.status_code,409)
            self.assertEqual(self.row(did)['outbound_final'],5)

    def test_zero_prefill_is_ready_on_branch_open_without_driver_confirmation(self):
        evening='2026-12-15'
        delivery_day='2026-12-16'
        did,_,signer=self.prepare_stop(delivery_day)
        with self.connection() as c:
            c.execute("UPDATE deliveries SET outbound_original=NULL,outbound_final=NULL,status='WAITING_DRIVER' WHERE id=?",(did,))
        with patch.object(main,'today',return_value=evening):
            self.ok(self.client.patch(f'/api/driver/deliveries/{did}/tomorrow-prefill',
                headers=self.auth('driver-1'),json={'qty':0}))
            self.assertEqual(self.row(did)['status'],'WAITING_DRIVER')
        with patch.object(main,'today',return_value=delivery_day):
            saved=self.ok(self.client.get('/api/branch-session/today',headers=self.headers))
            self.assertEqual(saved['outbound_final'],0)
            self.assertEqual(saved['status'],'WAITING_BRANCH')
            self.assertTrue(saved['can_sign'])
            self.assertIsNone(self.row(did)['driver_confirmed_at'])

    def test_early_receipt_requires_actual_counts_and_driver_confirmation(self):
        did,rid,signer=self.prepare_stop()
        with self.connection() as c:
            c.execute("""UPDATE deliveries SET status='WAITING_SECRETARY',document_original=NULL,
              document_final=NULL,outbound_original=NULL,outbound_final=NULL,
              document_return_final=NULL,inbound_final=NULL WHERE id=?""",(did,))
        body=self.independent_payload(did,signer)
        sign='/api/branch-session/sign'
        self.assertEqual(self.post(sign,body|{'actual_received':False}).status_code,400)
        incomplete=body|{'outbound':None,'quantity_review':body['quantity_review']|{'outbound':None}}
        self.assertEqual(self.post(sign,incomplete).status_code,400)
        self.assertEqual(self.row(did)['status'],'WAITING_SECRETARY')
        result=self.ok(self.post(sign,body))
        self.assertEqual(result['receipt_at'],body['receipt_at'])
        row=self.row(did)
        self.assertEqual(row['status'],'WAITING_DRIVER_CONFIRM')
        self.assertIsNone(row['driver_confirmed_at'])
        self.assertIsNone(row['document_original'])
        self.assertIsNone(row['outbound_original'])
        saved=self.ok(self.client.get('/api/branch-session/today',headers=self.headers))
        self.assertEqual(saved['signed_quantities'],body['quantity_review'])
        self.assertEqual(saved['initial_receipt_quantities'],body['quantity_review'])
        self.assertEqual(saved['branch_signature'],body['signature'])
        self.assertTrue(self.ok(self.post(sign,body))['submission_match'])
        self.assertFalse(self.ok(self.post(sign,body|{'signature':signature(9)}))['submission_match'])
        proposal=self.driver_proposal(did)
        self.assertEqual({key:proposal[key] for key in main.DELIVERY_QUANTITY_FIELDS},body['quantity_review'])
        self.assertEqual(self.client.patch(f'/api/driver/deliveries/{did}/outbound',headers=self.auth('driver-1'),json={'qty':99}).status_code,409)
        review={'row_version':row['row_version'],'quantity_review':body['quantity_review'],'document_correction_id':proposal['id']}
        confirm=f'/api/driver/deliveries/{did}/confirm'
        self.assertEqual(self.post(confirm,review|{'row_version':row['row_version']-1},'driver-1').status_code,409)
        self.assertEqual(self.post(confirm,review|{'quantity_review':body['quantity_review']|{'outbound':99}},'driver-1').status_code,409)
        self.ok(self.post(confirm,review,'driver-1'))
        self.assertEqual(main.delivery_quantities(self.row(did)),body['quantity_review'])
        self.assertEqual(self.row(did)['status'],'STOP_COMPLETED')

    def test_historical_unsigned_without_driver_defer_can_be_selected_and_signed(self):
        day=(date.fromisoformat(main.today())-timedelta(days=2)).isoformat()
        did,rid,signer=self.prepare_stop(day)
        with self.connection() as c:
            c.execute("UPDATE deliveries SET status='WAITING_DRIVER' WHERE id=?",(did,))
        tasks=self.ok(self.client.get('/api/branch-session/tasks',headers=self.headers))
        self.assertIn(did,[r['id'] for r in tasks['historical']])
        history=self.ok(self.client.get('/api/branch-session/history?month='+day[:7]+'&pending_only=true',headers=self.headers))
        self.assertIn(did,[r['id'] for r in history['records']])
        self.assertEqual(self.post('/api/branch-session/select-task',{'delivery_id':did},'branch-two').status_code,403)
        self.ok(self.post('/api/branch-session/select-task',{'delivery_id':did}))
        body=self.independent_payload(did,signer)
        self.ok(self.post('/api/branch-session/sign',body))
        self.assertEqual(self.row(did)['status'],'WAITING_DRIVER_CONFIRM')
        rows=self.ok(self.client.get('/api/driver/today',headers=self.auth('driver-1')))
        self.assertIn(did,[r['id'] for r in rows])
        self.ok(self.post(f'/api/driver/deliveries/{did}/confirm',{'row_version':self.row(did)['row_version'],
                         'quantity_review':body['quantity_review']},'driver-1'))
        routes=self.ok(self.client.get('/api/driver/routes/today',headers=self.auth('driver-1')))
        self.assertIn(rid,[r['id'] for r in routes])
        self.ok(self.post(f'/api/driver/routes/{rid}/segment-sign',{'signature':signature(8)},'driver-1'))

    def test_future_locked_and_void_do_not_open_historical_receipts(self):
        day=(date.fromisoformat(main.today())-timedelta(days=2)).isoformat()
        did,rid,signer=self.prepare_stop(day)
        with self.connection() as c:
            c.execute("UPDATE deliveries SET status='WAITING_DRIVER' WHERE id=?",(did,))
            c.execute("INSERT INTO daily_reports(service_date,status) VALUES(?,'LOCKED')",(day,))
        self.assertNotIn(did,[r['id'] for r in self.ok(self.client.get('/api/branch-session/tasks',headers=self.headers))['historical']])
        self.assertEqual(self.post('/api/branch-session/sign',self.independent_payload(did,signer)).status_code,409)
        with self.connection() as c:
            c.execute("DELETE FROM daily_reports WHERE service_date=?",(day,))
            c.execute("UPDATE deliveries SET status='VOID' WHERE id=?",(did,))
        self.assertEqual(self.post('/api/branch-session/select-task',{'delivery_id':did}).status_code,403)
        tomorrow=(date.fromisoformat(main.today())+timedelta(days=1)).isoformat()
        with self.connection() as c:
            c.execute("INSERT INTO daily_routes(service_date,route_id,driver_id) VALUES(?,1,1)",(tomorrow,))
            route=c.execute("SELECT id FROM daily_routes WHERE service_date=? AND route_id=1",(tomorrow,)).fetchone()['id']
            future=c.execute("INSERT INTO deliveries(service_date,daily_route_id,branch_id,status) VALUES(?,?,1,'WAITING_DRIVER')",(tomorrow,route)).lastrowid
        self.assertEqual(self.post('/api/branch-session/select-task',{'delivery_id':future}).status_code,403)


class SQLiteIndependentReceiptTests(IndependentReceiptCases, DocumentCorrectionCases, unittest.TestCase):
    setUp=fixture.V194Tests.setUp
    connection=fixture.V194Tests.connection
