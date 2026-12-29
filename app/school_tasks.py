"""Independent school-book jobs; no mutation of normal delivery/signature rows."""
from datetime import date, timedelta
import re
from fastapi import HTTPException, Request


SELECT = '''SELECT t.*, b.name branch_name,b.code branch_code,r.code route_code,
    COALESCE(t.confirmed_driver_id,dr.driver_id) assigned_driver_id,
    d.name driver_name FROM school_delivery_tasks t
    JOIN branches b ON b.id=t.branch_id LEFT JOIN routes r ON r.id=t.route_id
    LEFT JOIN daily_routes dr ON dr.route_id=t.route_id AND dr.service_date=t.service_date
    LEFT JOIN drivers d ON d.id=COALESCE(t.confirmed_driver_id,dr.driver_id)'''


def confirmed_rows(c, start, end):
    return [dict(x) for x in c.execute(SELECT + ''' WHERE t.status='CONFIRMED'
        AND t.service_date BETWEEN ? AND ? ORDER BY t.service_date,r.code,t.id''',(start,end)).fetchall()]


def register_school_routes(app, m):
    def valid_day(value):
        try:
            if not isinstance(value,str) or date.fromisoformat(value).isoformat()!=value: raise ValueError()
            return value
        except (ValueError,TypeError): raise HTTPException(400,'日期格式錯誤')

    def active_branch(c,bid):
        row=c.execute('SELECT id,route_id FROM branches WHERE id=? AND active=1',(bid,)).fetchone()
        if not row: raise HTTPException(404,'找不到啟用的分館')
        return row

    def valid_route(c,rid):
        if rid is None: return None
        if type(rid) is not int or not c.execute('SELECT 1 FROM routes WHERE id=? AND active=1',(rid,)).fetchone():
            raise HTTPException(400,'請選擇有效路線或待指派')
        return rid

    def unlocked(c, day):
        if m.is_report_locked(c,day): raise HTTPException(409,'該日日報已鎖定，校園任務不可變更')

    def route_choices(c):
        return [dict(x) for x in c.execute('SELECT id,code,name FROM routes WHERE active=1 ORDER BY code').fetchall()]

    def get_rows(c,day,branch_id=None):
        where=' WHERE t.service_date=?'; args=[day]
        if branch_id is not None: where+=' AND t.branch_id=?';args.append(branch_id)
        return [dict(x) for x in c.execute(SELECT+where+' ORDER BY t.id',args).fetchall()]

    def response_data(c,day,branch_id=None):
        rows=get_rows(c,day,branch_id)
        return {'service_date':day,'locked':m.is_report_locked(c,day),'routes':route_choices(c),'tasks':rows,
                'confirmed_send':sum(t['quantity'] for t in rows if t['status']=='CONFIRMED' and t['direction']=='SEND'),
                'confirmed_receive':sum(t['quantity'] for t in rows if t['status']=='CONFIRMED' and t['direction']=='RECEIVE')}

    async def create(req, actor, bid, is_branch):
        p=await req.json()
        if not isinstance(p,dict): raise HTTPException(400,'校園任務資料格式錯誤')
        if is_branch and 'branch_id' in p: raise HTTPException(400,'分館不可指定其他分館')
        if not is_branch: bid=p.get('branch_id')
        if type(bid) is not int: raise HTTPException(400,'請選擇分館')
        day=valid_day(p.get('service_date') or m.today())
        if is_branch and day!=m.today(): raise HTTPException(400,'分館僅可新增今日校園任務，其他日期請聯絡總館')
        if abs((date.fromisoformat(day)-date.fromisoformat(m.today())).days)>365: raise HTTPException(400,'日期須在一年內')
        name=p.get('school_name')
        if not isinstance(name,str) or not name.strip() or len(name.strip())>150: raise HTTPException(400,'請填寫 1～150 字學校名稱／備註')
        name=name.strip(); key=p.get('request_key')
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',key): raise HTTPException(400,'缺少有效的任務識別碼，請重新操作')
        entries=p.get('entries')
        if not isinstance(entries,list) or not 1<=len(entries)<=2: raise HTTPException(400,'請至少填寫一項校園箱數')
        c=m.db()
        try:
            m.lock_schedule_writes(c);active_branch(c,bid)
            clean=[];seen=set()
            for item in entries:
                if not isinstance(item,dict): raise HTTPException(400,'校園任務格式錯誤')
                direction=item.get('direction');qty=item.get('quantity')
                if direction not in ('SEND','RECEIVE') or direction in seen or type(qty) is not int or not 1<=qty<=100000:
                    raise HTTPException(400,'請填寫有效正整數箱數及收送類型')
                seen.add(direction);clean.append((direction,qty,valid_route(c,item.get('route_id'))))
            owner=('BRANCH:' if is_branch else 'USER:')+str(actor)
            existing=[]
            for direction,qty,rid in clean:
                prior=c.execute('SELECT * FROM school_delivery_tasks WHERE request_key=?',(key+'_'+direction,)).fetchone()
                if prior:
                    if any(prior[k]!=v for k,v in {'branch_id':bid,'service_date':day,'school_name':name,'quantity':qty,'created_by':owner}.items()):
                        raise HTTPException(409,'此任務識別碼已使用，請重新新增')
                    existing.append(prior)
            if existing:
                if len(existing)!=len(clean): raise HTTPException(409,'任務識別碼已使用，請重新新增')
                return response_data(c,day,bid if is_branch else None)
            unlocked(c,day)
            for direction,qty,rid in clean:
                row=c.execute('''INSERT INTO school_delivery_tasks(service_date,branch_id,school_name,direction,quantity,route_id,created_at,created_by,request_key)
                    VALUES(?,?,?,?,?,?,?,?,?) RETURNING id''',(day,bid,name,direction,qty,rid,m.now(),owner,key+'_'+direction)).fetchone()
                m.audit(c,'BRANCH' if is_branch else 'USER',actor,'BRANCH' if is_branch else 'ADMIN','SCHOOL_TASK_CREATE','SCHOOL_TASK',row['id'],after={'service_date':day,'branch_id':bid,'direction':direction,'quantity':qty,'route_id':rid,'school_name':name})
            c.commit();return response_data(c,day,bid if is_branch else None)
        finally: c.close()

    @app.get('/api/branch-session/school-tasks')
    def branch_school(req:Request):
        s=m.branch_auth(req);c=m.db()
        try:
            b=active_branch(c,s['branch_id']);return response_data(c,m.today(),s['branch_id'])|{'default_route_id':b['route_id']}
        finally:c.close()

    @app.post('/api/branch-session/school-tasks')
    async def branch_create(req:Request):
        s=m.branch_auth(req);return await create(req,s['branch_id'],s['branch_id'],True)

    @app.get('/api/school-tasks')
    def admin_school(req:Request,service_date:str|None=None):
        m.require_user(req,['ADMIN']);day=valid_day(service_date or m.today());c=m.db()
        try:return response_data(c,day)|{'branches':[dict(x) for x in c.execute('SELECT id,name,code,route_id FROM branches WHERE active=1 ORDER BY name').fetchall()]}
        finally:c.close()

    @app.post('/api/school-tasks')
    async def admin_create(req:Request):
        u=m.require_user(req,['ADMIN']);return await create(req,u['id'],None,False)

    @app.patch('/api/school-tasks/{tid}')
    async def admin_change(tid:int,req:Request):
        u=m.require_user(req,['ADMIN']);p=await req.json()
        if not isinstance(p,dict):raise HTTPException(400,'任務資料格式錯誤')
        c=m.db()
        try:
            m.lock_schedule_writes(c)
            t=c.execute('SELECT * FROM school_delivery_tasks WHERE id=?',(tid,)).fetchone()
            if not t: raise HTTPException(404,'找不到校園任務')
            if t['status']!='PENDING' or p.get('row_version')!=t['row_version']:raise HTTPException(409,'任務已確認或資料已變更，請重新整理')
            unlocked(c,t['service_date'])
            if p.get('cancel') is True:
                reason=p.get('reason')
                if not isinstance(reason,str) or not reason.strip() or len(reason)>150:raise HTTPException(400,'請填寫取消原因')
                c.execute("UPDATE school_delivery_tasks SET status='CANCELLED',row_version=row_version+1 WHERE id=?",(tid,))
                after={'status':'CANCELLED'}
            elif 'route_id' in p:
                rid=valid_route(c,p['route_id']);c.execute('UPDATE school_delivery_tasks SET route_id=?,row_version=row_version+1 WHERE id=?',(rid,tid));after={'route_id':rid};reason=None
            else: raise HTTPException(400,'請選擇路線或取消任務')
            m.audit(c,'USER',u['id'],'ADMIN','SCHOOL_TASK_UPDATE','SCHOOL_TASK',tid,before=dict(t),after=after,reason=reason)
            c.commit();return response_data(c,t['service_date'])
        finally:c.close()

    @app.get('/api/driver/school-tasks/today')
    def driver_school(req:Request):
        s=m.driver_auth(req);c=m.db()
        try:
            rows=c.execute(SELECT+''' WHERE t.service_date=? AND ((t.status='PENDING' AND dr.driver_id=?) OR (t.status='CONFIRMED' AND t.confirmed_driver_id=?)) ORDER BY r.code,t.id''',(m.today(),s['driver_id'],s['driver_id'])).fetchall()
            return [dict(x) for x in rows]
        finally:c.close()

    @app.post('/api/driver/school-tasks/{tid}/confirm')
    async def driver_confirm(tid:int,req:Request):
        s=m.driver_auth(req);p=await req.json()
        if not isinstance(p,dict):raise HTTPException(400,'任務資料格式錯誤')
        c=m.db()
        try:
            m.lock_schedule_writes(c)
            t=c.execute(SELECT+' WHERE t.id=? AND t.service_date=?',(tid,m.today())).fetchone()
            if not t or t['assigned_driver_id']!=s['driver_id'] or t['status']=='CANCELLED':raise HTTPException(404,'找不到本人當日校園任務')
            if t['status']=='CONFIRMED':return {'ok':True,'already_confirmed':True}
            unlocked(c,t['service_date'])
            if p.get('row_version')!=t['row_version'] or p.get('quantity')!=t['quantity']:raise HTTPException(409,'任務資料已更新，請重新確認箱數')
            c.execute("UPDATE school_delivery_tasks SET status='CONFIRMED',confirmed_driver_id=?,confirmed_at=?,row_version=row_version+1 WHERE id=?",(s['driver_id'],m.now(),tid))
            m.audit(c,'DRIVER',s['driver_id'],'DRIVER','SCHOOL_TASK_CONFIRM','SCHOOL_TASK',tid,after={'quantity':t['quantity'],'route_id':t['route_id']})
            c.commit();return {'ok':True}
        finally:c.close()
