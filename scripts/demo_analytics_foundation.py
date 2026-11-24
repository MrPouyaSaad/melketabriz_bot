"""Executable mocked vertical slice. Always creates a NEW temporary database."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    if hasattr(sys.stdout,"reconfigure"): sys.stdout.reconfigure(encoding="utf-8")
    from intelligence.store import Store,Limits,encode
    from intelligence.queue import enqueue
    from intelligence.ingestion import snapshots
    from intelligence.worker import Worker
    from intelligence.diagnostics import health
    config={"source_id":"mock-demo","source_version":"1","api_base_url":"https://fixture.invalid/api"}
    with tempfile.TemporaryDirectory(prefix="advisor24-analytics-demo-") as directory:
        store=Store(f"sqlite:///{(Path(directory)/'analytics.db').as_posix()}",Limits(request_interval=.001))
        try:
            store.migrate()
            source={"code":"1001","title":"داده ساختگی آزمون","totalPrice":1000000,"space":155,
                    "city":{"name":"تبریز"},"area":{"name":"نمونه"},"inputs":{"floor":1}}
            worker=Worker(store,guard=lambda _:True,fixtures={"1001":{"raw":source}})
            counts=[]
            for price in (1000000,1000000,1100000):
                worker.fixtures["1001"]["raw"]={**source,"totalPrice":price}
                enqueue(store,1,"mock_bot",config,["1001"],uuid4().hex)
                worker.once(); counts.append(len(snapshots(store,1,"1001")))
            worker.fixtures["1002"]={"raw":{**source,"code":"1002","inputs":{"floor":4}}}
            enqueue(store,1,"mock_bot",config,["1002"],uuid4().hex); worker.once()
            a,b=snapshots(store,1,"1001")[0],snapshots(store,1,"1002")[0]
            assert counts==[1,1,2] and a["unit_id"]!=b["unit_id"]
            print(encode({"آزمون":"موفق","تعداد نسخه در مشاهده اول، تکرار و تغییر قیمت":counts,
                "واحدهای طبقه اول و چهارم مستقل‌اند":a["unit_id"]!=b["unit_id"],
                "قیمت و طبقه ساختگی‌اند":True,"تماس خارجی":False,"diagnostics":health(store)}))
        finally: store.close()


if __name__=="__main__":
    main()
