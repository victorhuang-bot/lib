from concurrent.futures import ThreadPoolExecutor
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from test_branch_document_correction import BranchDocumentCorrectionTests, DocumentCorrectionCases
from app import main


class EmergencyDispatchCases:
    def dispatch(self, route, versions, token='admin', **changes):
        return self.post('/api/emergency-dispatch/'+str(route), {
            'mode':'selected','driver_id':2,'reason':'故障','versions':versions
        } | changes, token)

    def prepare_reservation(self):
        day=(date.fromisoformat(main.today())+timedelta(days=2)).isoformat()
        did,rid,_=self.prepare_stop(day)
        with self.connection() as c:
            c.execute("UPDATE branches SET active=1,stop_order=1 WHERE id=1")
            c.execute("UPDATE branches SET active=1,stop_order=2 WHERE id=2")
            c.execute("""UPDATE deliveries SET status='WAITING_DRIVER',outbound_original=NULL,
                outbound_final=NULL,inbound_final=NULL WHERE id=?""",(did,))
            second=c.execute("""INSERT INTO deliveries(service_date,daily_route_id,branch_id,status,document_final)
                VALUES(?,?,2,'WAITING_SECRETARY',10)""",(day,rid)).lastrowid
            c.execute("INSERT INTO drivers(id,name,active) VALUES(987,'預約競爭司機',1)")
            c.execute('INSERT INTO driver_sessions(token_hash,driver_id,expires_at) VALUES(?,?,?)',
                      (main.thash('driver-3'),987,main.future_iso(hours=1)))
        return day,rid,did,second

    def reserve(self,day,rid,ids,token='driver-2',scope='all'):
        return self.post('/api/driver/claim-stations',{'service_date':day,'daily_route_id':rid,
            'start_delivery_id':ids[0],'scope':scope,'expected_delivery_ids':ids},token)

    def reservations(self,token='driver-2'):
        return self.ok(self.client.get('/api/driver/claim-reservations',headers=self.auth(token)))['reservations']

    def cancel_reservation(self,rid,ids,token='driver-2'):
        return self.post(f'/api/driver/claim-reservations/{rid}/cancel',{'delivery_ids':ids},token)

    def test_advance_claim_cancel_and_date_isolation(self):
        day,rid,did,second=self.prepare_reservation()
        self.assertEqual(self.client.get('/api/driver/claim-options',headers=self.auth('branch-one')).status_code,401)
        for bad in ('bad',(date.fromisoformat(main.today())-timedelta(days=1)).isoformat(),
                    (date.fromisoformat(main.today())+timedelta(days=15)).isoformat()):
            self.assertEqual(self.client.get('/api/driver/claim-options',params={'service_date':bad},headers=self.auth('driver-2')).status_code,400)
            self.assertEqual(self.reserve(bad,rid,[did,second]).status_code,400)
        options=self.ok(self.client.get('/api/driver/claim-options',params={'service_date':day},headers=self.auth('driver-2')))
        self.assertEqual([row['delivery_id'] for row in options],[did,second])
        self.assertEqual(self.reserve(day,rid,[second]).status_code,409)
        result=self.ok(self.reserve(day,rid,[did,second]))
        self.assertTrue(result['reserved'])
        self.assertEqual(result['reassigned'],2)
        self.assertEqual(self.reserve(day,rid,[did,second],'driver-3').status_code,409)
        self.assertEqual(self.reservations('driver-3'),[])
        self.assertEqual(self.cancel_reservation(rid,[did,second],'driver-3').status_code,404)
        self.assertEqual(self.cancel_reservation(rid,[did]).status_code,409)
        reservation=self.reservations()[0]
        self.assertEqual(reservation['service_date'],day)
        self.assertTrue(reservation['can_cancel'])
        self.assertEqual({x['id'] for x in reservation['stops']},{did,second})
        self.assertNotIn(did,[r['id'] for r in self.ok(self.client.get('/api/driver/today',headers=self.auth('driver-2')))])
        with patch.object(main,'today',return_value=day):
            mine=self.ok(self.client.get('/api/driver/today',headers=self.auth('driver-2')))
            self.assertEqual({x['id'] for x in mine},{did,second})
            self.assertTrue(all(x['is_support'] and not x['historical'] for x in mine))
        self.ok(self.cancel_reservation(rid,[did,second]))
        self.assertEqual(self.reservations(),[])
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT driver_id FROM daily_routes WHERE id=?',(rid,)).fetchone()['driver_id'],1)
            self.assertFalse(c.execute('SELECT 1 FROM delivery_driver_assignments WHERE delivery_id IN (?,?)',(did,second)).fetchone())
            self.assertEqual(c.execute("SELECT COUNT(*) n FROM route_handoffs WHERE daily_route_id=? AND reason='DRIVER_ADVANCE_CANCEL'",(rid,)).fetchone()['n'],2)
        self.assertEqual(self.row(second)['document_final'],10)

    def test_advance_claim_conflict_and_started_cancel(self):
        day,rid,did,second=self.prepare_reservation()
        # The schedule lock serializes competing claims on an identical preview.
        with ThreadPoolExecutor(max_workers=2) as executor:
            responses=list(executor.map(lambda token:self.reserve(day,rid,[did,second],token).status_code,('driver-2','driver-3')))
        self.assertEqual(sorted(responses),[200,409])
        winner='driver-2' if responses[0]==200 else 'driver-3'
        self.assertEqual(self.reservations(winner)[0]['can_cancel'],True)
        with self.connection() as c:
            c.execute('UPDATE deliveries SET outbound_original=0,outbound_final=0 WHERE id=?',(did,))
        self.assertFalse(self.reservations(winner)[0]['can_cancel'])
        self.assertEqual(self.cancel_reservation(rid,[did,second],winner).status_code,409)
        self.assertEqual(len(self.reservations(winner)[0]['stops']),2)

    def test_today_self_claim_legacy_payload_remains_supported(self):
        day,rid,did,second=self.prepare_reservation()
        with patch.object(main,'today',return_value=day):
            response=self.ok(self.post('/api/driver/claim-stations',{'daily_route_id':rid,'start_delivery_id':did},'driver-2'))
            self.assertEqual(response['reassigned'],2)
            self.assertFalse(response['reserved'])
            self.assertEqual(self.reservations(),[])
            self.assertEqual({r['id'] for r in self.ok(self.client.get('/api/driver/today',headers=self.auth('driver-2')))},{did,second})
    def test_partial_advance_claim_then_full_route_conflict(self):
        day,rid,did,second=self.prepare_reservation()
        self.ok(self.reserve(day,rid,[second],scope='remaining'))
        self.assertEqual(self.reserve(day,rid,[did],'driver-3').status_code,409)
        with self.connection() as c:
            c.execute("INSERT INTO daily_reports(service_date,status) VALUES(?,'LOCKED')",(day,))
        self.assertEqual(self.cancel_reservation(rid,[second]).status_code,409)
        self.assertEqual(self.ok(self.client.get('/api/driver/claim-options',params={'service_date':day},headers=self.auth('driver-3'))),[])

    def test_started_handoff_segment_and_cross_day_correction(self):
        did, rid, signer = self.prepare_stop()
        before = self.row(did)
        versions = {str(did):before['row_version']}
        self.assertEqual(self.dispatch(rid, versions).status_code, 409)
        self.assertEqual(self.dispatch(rid, versions, 'branch-one', confirm_started=True).status_code, 401)
        self.ok(self.dispatch(rid, versions, 'SECRETARIAT', confirm_started=True))
        self.assertEqual(self.dispatch(rid, versions, confirm_started=True).status_code, 409)
        after = self.row(did)
        for key in ('status','daily_route_id','document_final','document_return_final','outbound_final','inbound_final'):
            self.assertEqual(after[key], before[key])
        self.assertEqual(self.client.patch(f'/api/driver/deliveries/{did}/outbound',
            headers=self.auth('driver-1'),json={'qty':1}).status_code,403)
        self.ok(self.post('/api/branch-session/sign',self.payload(did,signer,document=5)))
        self.assertEqual(self.confirm(did,None).status_code,403)
        self.ok(self.confirm(did,None,'driver-2'))
        self.assertEqual(self.dispatch(rid,{str(did):self.row(did)['row_version']},
                                      mode='revoke').status_code,409)
        self.ok(self.post(f'/api/driver/routes/{rid}/segment-sign',
                          {'signature':'data:image/png;base64,c2ln'},'driver-2'))
        with self.connection() as c:
            report=main.report_rows(c,main.today(),main.today())[0]
            driver_name=c.execute('SELECT name FROM drivers WHERE id=2').fetchone()['name']
            self.assertEqual((report['路線'],report['實際配送司機'],report['圖書送出']),('1',driver_name,33))
            self.assertEqual(main.route_driver_signatures(c,rid)['signatures'][0]['driver_id'],2)
        self.ok(self.post('/api/branch-session/correct-document',self.payload(did,signer,offset=5,inbound=9)))
        next_day=(date.fromisoformat(main.today())+timedelta(days=1)).isoformat()
        with patch.object(main,'today',return_value=next_day):
            rows=self.ok(self.client.get('/api/driver/today',headers=self.auth('driver-2')))
            stop=next(row for row in rows if row['id']==did)
            self.assertTrue(stop['is_support'])
            self.assertTrue(stop['historical'])
            self.ok(self.confirm(did,stop['document_correction']['id'],'driver-2'))
        self.assertEqual(self.row(did)['inbound_final'],9)

    def test_selected_and_multiroute_support_can_be_reassigned(self):
        did, rid, _ = self.prepare_stop()
        with self.connection() as c:
            c.execute("UPDATE deliveries SET status='WAITING_DRIVER',outbound_original=NULL WHERE id=?",(did,))
            c.execute("UPDATE daily_routes SET driver_id=1 WHERE id=?",(rid,))
            c.execute("INSERT INTO routes(code,name,active) VALUES('92','合成路線',1)")
            route_id=c.execute("SELECT id FROM routes WHERE code='92'").fetchone()['id']
            other=c.execute("INSERT INTO daily_routes(service_date,route_id,driver_id) VALUES(?,?,1)",
                            (main.today(),route_id)).lastrowid
            second=c.execute("""INSERT INTO deliveries(service_date,daily_route_id,branch_id,status,document_final)
                VALUES(?,?,2,'WAITING_DRIVER',10)""",(main.today(),other)).lastrowid
            c.execute("INSERT INTO drivers(id,name,active) VALUES(987,'第三位司機',1)")
            third=c.execute("SELECT id FROM drivers WHERE name='第三位司機'").fetchone()['id']
        first_payload={str(did):self.row(did)['row_version']}
        self.assertEqual(self.dispatch(other,first_payload).status_code,409)
        self.ok(self.dispatch(rid,first_payload))
        self.ok(self.dispatch(other,{str(second):self.row(second)['row_version']},mode='remaining'))
        rows=self.ok(self.client.get('/api/driver/today',headers=self.auth('driver-2')))
        self.assertEqual({r['route_code'] for r in rows if r['is_support']},{'1','92'})
        self.ok(self.dispatch(other,{str(second):self.row(second)['row_version']},driver_id=third))
        rows=self.ok(self.client.get('/api/driver/today',headers=self.auth('driver-2')))
        self.assertEqual([r['id'] for r in rows],[did])
        self.assertEqual(self.row(second)['daily_route_id'],other)
        self.assertEqual(self.row(second)['document_final'],10)

    def test_parallel_assignment_and_revocation_with_history(self):
        did, rid, _ = self.prepare_stop()
        with self.connection() as c:
            c.execute("UPDATE deliveries SET status='WAITING_DRIVER',outbound_original=NULL WHERE id=?",(did,))
        versions={str(did):self.row(did)['row_version']}
        with ThreadPoolExecutor(max_workers=2) as executor:
            results=list(executor.map(lambda _:self.dispatch(rid,versions,mode='remaining').status_code,range(2)))
        self.assertEqual(sorted(results),[200,409])
        self.ok(self.dispatch(rid,{str(did):self.row(did)['row_version']},'SECRETARY',mode='revoke'))
        with self.connection() as c:
            self.assertIsNone(c.execute('SELECT driver_id FROM delivery_driver_assignments WHERE delivery_id=?',(did,)).fetchone())
            history=c.execute('SELECT from_driver_id,to_driver_id FROM route_handoffs WHERE start_delivery_id=? ORDER BY id',(did,)).fetchall()
            self.assertEqual([(row['from_driver_id'],row['to_driver_id']) for row in history],[(1,2),(2,1)])
        self.assertEqual(self.client.get('/api/emergency-dispatch',headers=self.auth('branch-one')).status_code,401)


class SQLiteEmergencyDispatchTests(EmergencyDispatchCases, unittest.TestCase):
    setUp = BranchDocumentCorrectionTests.setUp
    connection = BranchDocumentCorrectionTests.connection
    auth = staticmethod(DocumentCorrectionCases.auth)
    prepare_stop = DocumentCorrectionCases.prepare_stop
    post = DocumentCorrectionCases.post
    row = DocumentCorrectionCases.row
    ok = DocumentCorrectionCases.ok
    payload = DocumentCorrectionCases.payload
    confirm = DocumentCorrectionCases.confirm

# Avoid discovery of the imported test case as a second copy of Issue #53.
del BranchDocumentCorrectionTests
