"""Office suggestions preserve signed receipts until branch and driver confirm."""
import json
import unittest
from datetime import date,timedelta

import test_v194 as fixture
from test_branch_document_correction import DocumentCorrectionCases,signature
from app import main


class OfficeQuantityDraftCases:
    def test_historical_draft_to_branch_and_driver_confirmation(self):
        day=(date.fromisoformat(main.today())-timedelta(days=1)).isoformat()
        did,rid,person=self.prepare_stop(day)
        self.ok(self.post('/api/branch-session/sign',self.payload(did,person,document=5,receipt_at=day+'T10:00:00+08:00',actual_received=True,quantity_review={'document':5,'document_return':22,'outbound':33,'inbound':44})))
        self.ok(self.confirm(did,None))
        with self.connection() as c:
            c.execute("UPDATE daily_routes SET status='DRIVER_SIGNED',driver_signature=?,driver_signed_at=? WHERE id=?",(signature(9),day+'T12:00:00+08:00',rid))
        before=self.row(did)
        ep=f'/api/deliveries/{did}/office-quantity-draft'
        request={'row_version':before['row_version'],'quantities':{'outbound':3},'reason':'司機輸入錯誤'}
        self.assertEqual(self.post(ep,request).status_code,401)
        self.assertEqual(self.post(ep,request,'driver-1').status_code,401)
        for payload in [request|{'reason':' '},request|{'quantities':{'outbound':-1}},
                        request|{'quantities':{'outbound':33}},request|{'quantities':{'signature':'bad'}},
                        request|{'quantities':{'outbound':True}}]:
            self.assertEqual(self.post(ep,payload,'SECRETARY').status_code,400)
        result=self.ok(self.post(ep,request,'SECRETARY'))
        self.assertEqual(self.row(did),before|{'row_version':result['row_version']})
        self.assertEqual(self.post(ep,request,'SECRETARY').status_code,409)
        self.assertEqual(self.ok(self.client.get('/api/branch-session/tasks',headers=self.headers))['office_corrections'][0]['id'],did)
        self.assertEqual(self.ok(self.client.get('/api/branch-session/tasks',headers=self.other))['office_corrections'],[])
        history=self.ok(self.client.get('/api/branch-session/history?month='+day[:7],headers=self.headers))
        self.assertTrue(next(x for x in history['records'] if x['id']==did)['office_quantity_draft'])
        office=self.ok(self.client.get(f'/api/history/receipts/{did}',headers=self.auth('SECRETARIAT')))['delivery']
        self.assertTrue(office['can_propose_office_quantity_draft'])
        self.assertEqual(office['office_quantity_draft']['quantities'],{'outbound':3})
        route=self.ok(self.client.get(f'/api/routes/{rid}/signed-summary',headers=self.admin))
        self.assertEqual(route['totals']['outbound'],33)
        self.assertTrue(route['stops'][0]['office_quantity_draft'])
        status=self.ok(self.client.get('/api/secretary/sign-status?service_date='+day,headers=self.admin))
        self.assertFalse(next(r for r in status['routes'] if r['id']==rid)['can_office_sign'])
        self.assertEqual(self.post(f'/api/routes/{rid}/secretary-sign',{'signature':signature(8)},'SECRETARY').status_code,409)
        page=self.ok(self.client.get('/api/branch-session/today',headers=self.headers))
        self.assertEqual(page['office_quantity_draft']['quantities'],{'outbound':3})
        self.assertEqual(page['outbound_final'],33)
        proposal=self.payload(did,person,document=5,offset=6,outbound=3)
        self.ok(self.post('/api/branch-session/correct-document',proposal))
        self.assertEqual(self.row(did)['outbound_final'],33)
        self.assertEqual(self.post(ep,request|{'row_version':self.row(did)['row_version']},'SECRETARY').status_code,409)
        self.assertEqual(self.ok(self.client.get('/api/branch-session/tasks',headers=self.headers))['office_corrections'],[])
        pending=self.driver_proposal(did)
        self.assertEqual(pending['outbound'],3)
        self.ok(self.confirm(did,pending['id']))
        updated=self.row(did)
        self.assertEqual(updated['outbound_final'],3)
        for field in ('branch_signature','branch_signed_at','receipt_at','outbound_original','document_final','document_return_final','inbound_final'):
            self.assertEqual(updated[field],before[field])
        self.assertEqual(updated['status'],'STOP_COMPLETED')
        with self.connection() as c:
            events=[dict(x) for x in c.execute("SELECT action,after_json FROM audit_logs WHERE entity_type='DELIVERY' AND entity_id=? ORDER BY id",(str(did),))]
        self.assertTrue(any(x['action']=='OFFICE_QUANTITY_CORRECTION_DRAFT' for x in events))
        audit=next(x for x in events if x['action']=='BRANCH_DOCUMENT_PROPOSED')
        self.assertEqual(json.loads(audit['after_json'])['office_quantity_draft']['quantities'],{'outbound':3})

    def test_replace_cancel_and_reject_unsigned(self):
        did,rid,person=self.prepare_stop()
        ep=f'/api/deliveries/{did}/office-quantity-draft'
        def submit(quantities,**extra):
            return self.post(ep,{'row_version':self.row(did)['row_version'],'quantities':quantities,'reason':'核對',**extra},'SECRETARIAT')
        self.assertEqual(submit({'outbound':3}).status_code,409)
        self.ok(self.post('/api/branch-session/sign',self.payload(did,person,document=5)))
        self.ok(submit({'outbound':3}))
        self.assertEqual(self.confirm(did,None).status_code,409)
        self.assertEqual(self.post(f'/api/driver/deliveries/{did}/request-correction',{'note':'核對'},'driver-1').status_code,409)
        self.ok(submit({},cancel=True))
        self.ok(self.confirm(did,None))
        self.ok(submit({'outbound':3}))
        old=self.row(did)
        self.ok(submit({'inbound':0}))
        self.assertEqual(self.row(did),old|{'row_version':old['row_version']+1})
        page=self.ok(self.client.get('/api/branch-session/today',headers=self.headers))
        self.assertEqual(page['office_quantity_draft']['quantities'],{'inbound':0})
        self.ok(submit({},cancel=True))
        self.assertIsNone(self.ok(self.client.get('/api/branch-session/today',headers=self.headers))['office_quantity_draft'])
        self.assertEqual(submit({},cancel=True).status_code,409)
        self.assertEqual(self.row(did)['inbound_final'],44)


class SQLiteOfficeQuantityDraftTests(OfficeQuantityDraftCases,DocumentCorrectionCases,unittest.TestCase):
    setUp=fixture.V194Tests.setUp
    connection=fixture.V194Tests.connection
