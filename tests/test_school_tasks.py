import unittest
import test_v194 as fixture
from app import main

class SchoolTaskCases:
    def test_independent_school_route_and_report(self):
        day=main.today()
        with self.connection() as c:
            c.execute("INSERT INTO routes(id,code,name,active) VALUES(99,'99','測試路線',1)")
            c.execute("INSERT INTO drivers(id,name,active) VALUES(99,'測試司機',1)")
            c.execute("INSERT INTO daily_routes(service_date,route_id,driver_id) VALUES(?,99,99)",(day,))
            c.execute("INSERT INTO driver_sessions(token_hash,driver_id,expires_at) VALUES(?,99,?)",(main.thash('school-driver'),main.future_iso(hours=1)))
            c.execute("INSERT INTO branch_sessions(token_hash,branch_id,delivery_id,expires_at) VALUES(?,1,NULL,?) ON CONFLICT(token_hash) DO NOTHING",(main.thash('branch-one'),main.future_iso(hours=1)))
            c.execute("INSERT INTO branch_sessions(token_hash,branch_id,delivery_id,expires_at) VALUES(?,2,NULL,?) ON CONFLICT(token_hash) DO NOTHING",(main.thash('branch-two'),main.future_iso(hours=1)))
            old_count=c.execute("SELECT COUNT(*) n FROM deliveries").fetchone()['n']
        branch={'Authorization':'Bearer branch-one'}
        other={'Authorization':'Bearer branch-two'}
        driver={'Authorization':'Bearer school-driver'}
        url='/api/branch-session/school-tasks'
        p={'school_name':'測試國小','request_key':'school_test_key_0001','entries':[{'direction':'SEND','quantity':3,'route_id':99},{'direction':'RECEIVE','quantity':5,'route_id':None}]}
        result=self.client.post(url,headers=branch,json=p)
        self.assertEqual(result.status_code,200,result.text)
        tasks=result.json()['tasks']; self.assertEqual(len(tasks),2)
        self.assertEqual(self.client.post(url,headers=branch,json=p).status_code,200)
        self.assertEqual(self.client.get(url,headers=other).json()['tasks'],[])
        self.assertEqual(self.client.post(url,headers=branch,json={**p,'branch_id':2}).status_code,400)
        self.assertEqual(self.client.get('/api/school-tasks',headers=branch).status_code,401)
        send=next(t for t in tasks if t['direction']=='SEND');receive=next(t for t in tasks if t['direction']=='RECEIVE')
        assigned=self.client.get('/api/driver/school-tasks/today',headers=driver).json()
        self.assertEqual([t['id'] for t in assigned],[send['id']])
        endpoint=f"/api/driver/school-tasks/{send['id']}/confirm"
        self.assertEqual(self.client.post(endpoint,headers=driver,json={'quantity':4,'row_version':1}).status_code,409)
        for _ in range(2):
            result=self.client.post(endpoint,headers=driver,json={'quantity':3,'row_version':1})
            self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(self.client.patch(f"/api/school-tasks/{send['id']}",headers=self.admin,json={'route_id':1,'row_version':2}).status_code,409)
        result=self.client.patch(f"/api/school-tasks/{receive['id']}",headers=self.admin,json={'route_id':99,'row_version':1})
        self.assertEqual(result.status_code,200,result.text)
        result=self.client.post(f"/api/driver/school-tasks/{receive['id']}/confirm",headers=driver,json={'quantity':5,'row_version':2})
        self.assertEqual(result.status_code,200,result.text)
        with self.connection() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) n FROM deliveries").fetchone()['n'],old_count)
            report=main.official_daily_payload(c,day)
            route=next(r for r in report['routes'] if r['code']=='99')
            self.assertEqual((route['totals']['outbound'],route['totals']['inbound']),(3,5))
            rows=[r for r in main.report_rows(c,day,day) if r['路線']=='99']
            self.assertEqual(len(rows),2)
            self.assertEqual(sum(r['圖書送出'] for r in rows),3)
        monthly=self.client.get('/api/reports/monthly-route-summary',headers=self.admin).json()
        self.assertGreaterEqual(monthly['grand_total']['outbound'],3)
        self.assertGreaterEqual(monthly['grand_total']['inbound'],5)

class SchoolTasksTests(SchoolTaskCases,unittest.TestCase):
    setUp=fixture.V194Tests.setUp
    connection=fixture.V194Tests.connection
