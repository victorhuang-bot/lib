"""Isolated SQLite fixture served to the Issue #63 real-browser tests."""
import os
from pathlib import Path
import socket
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
os.environ.pop('DATABASE_URL',None)
os.environ.pop('RENDER',None)
os.environ.pop('RENDER_SERVICE_ID',None)
os.environ['APP_ENV']='test'
os.environ['APP_BASE_URL']=''
with tempfile.TemporaryDirectory(prefix='issue63-browser-') as directory:
    os.environ['DATA_DIR']=directory
    from app import main
    import uvicorn

    main.init_db()
    db=main.db()
    try:
        db.execute("INSERT INTO drivers(id,name,active,pin_hash) VALUES(1,'測試司機',1,?)",
                   (main.hash_secret('0421'),))
        db.execute("INSERT INTO driver_activation_tokens(driver_id,token_hash,created_at) VALUES(1,?,?)",
                   (main.thash('browser-fixture-old-qr'),main.now()))
        public_id=main.driver_public_id(db,1)
        db.commit()
    finally:
        db.close()
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0))
        listener.listen()
        print(f'FIXTURE http://127.0.0.1:{listener.getsockname()[1]}/driver/{public_id}',flush=True)
        uvicorn.Server(uvicorn.Config(main.app,log_level='warning')).run(sockets=[listener])
