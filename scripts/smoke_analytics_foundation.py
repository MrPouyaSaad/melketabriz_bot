"""Phase A tests: disposable main/analytics DBs, mocked API, real child processes."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest
from unittest.mock import patch
from uuid import uuid4

TEMP=tempfile.TemporaryDirectory(prefix="advisor24-phase-a-")
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.update(DATABASE_URL=f"sqlite:///{(Path(TEMP.name)/'main.db').as_posix()}",
    ANALYTICS_DATABASE_URL=f"sqlite:///{(Path(TEMP.name)/'api-analytics.db').as_posix()}",
    BOT_DATA_DIR=TEMP.name,BOT_CONFIG_PATH=str(Path(TEMP.name)/'config.json'),APP_SECRET_KEY="phase-a-test-only")

from sqlalchemy import inspect,select,func,update
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable
from intelligence.store import Store,Limits,digest
from intelligence.source import normalize,source_config,SourceError,codes_from
from intelligence import queue
from intelligence.models import *
from intelligence.ingestion import complete,snapshots
from intelligence.worker import Worker,run_child
from intelligence.diagnostics import health
from intelligence.registry import freeze_dataset,link_feedback,verified_training_outcomes

CONFIG={"source_id":"fixture","source_version":"1","api_base_url":"https://fixture.invalid/api","price_unit":"unknown"}


def claim_then_crash(url):
    store=Store(url)
    queue.claim(store,"intentional-process-crash")
    os._exit(23)


def raw(code="123",price=1000000,floor=1):
    return {"code":code,"title":"آپارتمان نمونه","totalPrice":price,"space":155,
        "city":{"name":"تبریز"},"area":{"name":"ولیعصر"},"isPublished":True,
        "images":[{"image":"https://fixture.invalid/property.jpg"}],"isRental":False,
        "inputs":{"floor":floor,"rooms":3,"year":1400,"totalFloors":5,"unitsPerFloor":2,"parking":True,"elevator":False}}


class Foundation(unittest.TestCase):
    def setUp(self):
        self.store=Store(f"sqlite:///{(Path(TEMP.name)/(uuid4().hex+'.db')).as_posix()}",Limits(request_interval=.001))
        self.store.migrate()
        self.addCleanup(self.store.close)

    def enqueue(self,codes=("123",),tenant=1,key=None):
        return queue.enqueue(self.store,tenant,f"bot_{tenant}",CONFIG,list(codes),key or uuid4().hex)

    def observe(self,data=None,code="123",tenant=1,status="observed"):
        task=self.enqueue([code],tenant)[0]; job=queue.claim(self.store,"test")
        self.assertEqual(job["id"],task["id"])
        data=raw(code) if data is None else data
        value=normalize(data,source_config(CONFIG)) if status=="observed" else None
        return complete(self.store,job,{"status":status,"observed_at":now().isoformat()},value)

    def test_01_initial_unchanged_price_change_and_return(self):
        first=self.observe(); repeated=self.observe()
        self.assertTrue(first["changed"]); self.assertFalse(repeated["changed"])
        self.assertEqual(first["snapshot_id"],repeated["snapshot_id"])
        changed=self.observe(raw(price=1200000))
        self.assertTrue(changed["changed"])
        self.assertIn({"field":"asking_price","type":"source_value_changed"},changed["changes"])
        self.observe(raw(price=1000000))
        self.assertEqual(len(snapshots(self.store,1,"123")),3)

    def test_02_missing_fields_and_zero_fabrication(self):
        data=raw(); del data["totalPrice"]; del data["inputs"]["floor"]
        self.observe(data)
        fields=snapshots(self.store,1,"123")[0]["fields"]
        self.assertIsNone(fields["asking_price"]["value"]); self.assertIsNone(fields["floor"]["value"])
        self.assertEqual(fields["asking_price"]["state"],"not_observed")
        self.assertEqual(fields["price_unit"]["value"],"unknown")

    def test_03_different_floors_never_merge(self):
        self.observe(raw("123",floor=1)); self.observe(raw("124",floor=4),code="124")
        a=snapshots(self.store,1,"123")[0]; b=snapshots(self.store,1,"124")[0]
        self.assertNotEqual(a["unit_id"],b["unit_id"])
        with self.store.session() as db:
            link=db.scalar(select(IdentityLink)); self.assertEqual(link.relationship,"different_units")
            self.assertEqual(db.scalar(select(func.count()).select_from(Unit)),2)

    def test_04_ambiguous_same_floor_is_only_possible(self):
        self.observe(raw("123")); self.observe(raw("124"),code="124")
        with self.store.session() as db:
            self.assertEqual(db.scalar(select(IdentityLink)).relationship,"possible_same_unit")
            self.assertEqual(db.scalar(select(func.count()).select_from(Unit)),2)

    def test_05_not_observed_is_not_sold(self):
        initial=self.observe(); self.observe(status="not_observed")
        records=snapshots(self.store,1,"123"); self.assertEqual(len(records),1)
        self.assertEqual(records[0]["fields"]["availability"]["value"],"published")
        data=raw(); data["isPublished"]=False
        result=self.observe(data)
        self.assertIn({"field":"availability","type":"explicitly_unpublished"},result["changes"])

    def test_06_partial_source_and_missing_vs_absent(self):
        self.observe(); data=raw(); data["totalPrice"]=None
        result=self.observe(data)
        self.assertIn({"field":"asking_price","type":"source_value_missing"},result["changes"])
        del data["totalPrice"]
        result=self.observe(data)
        self.assertIn({"field":"asking_price","type":"not_observed"},result["changes"])

    def test_07_provenance_raw_and_derived(self):
        data=raw(); data["totalPrice"]="۱٬۰۰۰٬۰۰۰"; data["realtor"]={"phone":"09121112222"}
        self.observe(data)
        row=snapshots(self.store,1,"123")[0]
        self.assertEqual(row["fields"]["price_per_sqm"]["kind"],"derived_numeric")
        self.assertEqual(row["fields"]["asking_price"]["path"],"totalPrice")
        with self.store.session() as db:
            content=db.scalar(select(Snapshot)).minimized_raw_json
            self.assertIn("۱٬۰۰۰٬۰۰۰",content); self.assertNotIn("09121112222",content)

    def test_08_asof_has_no_future_observations(self):
        self.observe(); cutoff=now(); self.observe(raw(price=2000000))
        rows=snapshots(self.store,1,"123",as_of=cutoff)
        self.assertEqual(len(rows),1); self.assertEqual(rows[0]["fields"]["asking_price"]["value"],"1000000")

    def test_09_idempotent_submission_and_conflicting_key(self):
        first=self.enqueue(key="idempotent01"); second=self.enqueue(key="idempotent01")
        self.assertEqual(first[0]["id"],second[0]["id"])
        with self.assertRaises(queue.QueueError): self.enqueue(["124"],key="idempotent01")
        self.assertEqual(health(self.store)["outstanding"],1)

    def test_10_backpressure_and_batch_bounds(self):
        with self.store.session() as db: db.get(Budget,1).capacity=2
        self.enqueue(["1","2"])
        with self.assertRaises(queue.QueueError): self.enqueue(["3"])
        with self.assertRaises(ValueError): self.enqueue([str(i) for i in range(101)])
        self.assertEqual(health(self.store)["outstanding"],2)

    def test_11_concurrent_workers_unique_claims_and_slots(self):
        self.enqueue(["1","2","3"])
        second=Store(str(self.store.engine.url),self.store.limits); self.addCleanup(second.close)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs=list(pool.map(lambda store:queue.claim(store,"concurrent"),[self.store,second]))
        # A SQLite CAS loser polls again; PostgreSQL uses SKIP LOCKED instead.
        jobs=[job or queue.claim(self.store,"cas-retry") for job in jobs]
        self.assertTrue(all(jobs)); self.assertNotEqual(jobs[0]["id"],jobs[1]["id"])
        self.assertIsNone(queue.claim(self.store,"third"))
        for job in jobs: complete(self.store,job,{"status":"not_observed","observed_at":now().isoformat()})
        self.assertIsNotNone(queue.claim(self.store,"fourth"))

    def test_12_expired_lease_recovery_and_stale_fencing(self):
        self.enqueue(); job=queue.claim(self.store,"crashed")
        with self.store.session() as db: db.get(Task,job["id"]).lease_until=now()-timedelta(seconds=1)
        self.assertEqual(queue.recover(self.store),1)
        with self.assertRaises(queue.QueueError): complete(self.store,job,{"status":"not_observed","observed_at":now().isoformat()})
        with self.store.session() as db:
            task=db.get(Task,job["id"]); task.available_at=now()-timedelta(seconds=1)
        recovered=queue.claim(self.store,"replacement")
        self.assertNotEqual(recovered["token"],job["token"])

    def test_13_retries_dead_letter_and_events(self):
        task=self.enqueue()[0]
        for attempt in range(3):
            job=queue.claim(self.store,"retry")
            queue.fail(self.store,job,"api_timeout")
            with self.store.session() as db:
                row=db.get(Task,task["id"]); row.available_at=now()-timedelta(seconds=1)
                self.assertEqual(row.status,"failed" if attempt==2 else "retry")
        self.assertEqual(health(self.store)["outstanding"],0)
        self.assertEqual(health(self.store)["errors_last_24h"]["api_timeout"],3)

    def test_14_global_source_rate_and_retry_after(self):
        self.enqueue(); self.enqueue(["124"],tenant=2)
        a=queue.claim(self.store,"a"); b=queue.claim(self.store,"b")
        self.assertEqual(queue.rate_wait(self.store,a),0)
        queue.fail(self.store,a,"rate_limited",retry_after=60)
        self.assertGreater(queue.rate_wait(self.store,b),50)

    def test_15_terminal_resource_limit_and_snapshot_limit(self):
        self.store.limits=replace(self.store.limits,max_snapshots_per_ad=1)
        self.observe()
        with self.assertRaises(queue.QueueError): self.observe(raw(price=22222))
        self.assertEqual(len(snapshots(self.store,1,"123")),1)

    def test_16_database_reconnect_and_repeatable_migration(self):
        self.observe(); before=set(inspect(self.store.engine).get_table_names())
        self.store.close(); self.store.migrate(); self.store.migrate()
        self.assertEqual(before,set(inspect(self.store.engine).get_table_names()))
        self.assertEqual(len(snapshots(self.store,1,"123")),1)
        for table in Base.metadata.sorted_tables:
            self.assertIn("CREATE TABLE",str(CreateTable(table).compile(dialect=postgresql.dialect())))

    def test_17_tenant_and_source_isolation(self):
        self.observe(); self.observe(raw(price=33333),tenant=2)
        self.assertEqual(snapshots(self.store,1,"123")[0]["fields"]["asking_price"]["value"],"1000000")
        self.assertEqual(snapshots(self.store,2,"123")[0]["fields"]["asking_price"]["value"],"33333")
        self.assertEqual(snapshots(self.store,3,"123"),[])
        self.assertEqual(snapshots(self.store,1,"123",scope_fingerprint="wrong"),[])

    def test_18_large_batch_has_bounded_memory(self):
        tracemalloc.start(); started=time.perf_counter()
        rows=self.enqueue([str(i) for i in range(100)])
        _,peak=tracemalloc.get_traced_memory(); tracemalloc.stop()
        self.assertEqual(len(rows),100); self.assertLess(peak,16*1024*1024)
        print(f"MEASURE batch=100 enqueue_ms={(time.perf_counter()-started)*1000:.2f} python_peak_bytes={peak}",flush=True)

    def test_19_temporal_dataset_and_no_prediction_labels(self):
        self.observe(); cutoff=now(); self.observe(raw(price=22222))
        with self.store.session() as db: scope=db.scalar(select(Scope))
        dataset=freeze_dataset(self.store,1,scope.id,"v1","features-v1",cutoff-timedelta(days=1),cutoff,cutoff)
        self.assertEqual(dataset["count"],1)
        self.assertEqual(verified_training_outcomes(self.store,1,scope.id,now()),[])
        with self.assertRaises(queue.QueueError): freeze_dataset(self.store,2,scope.id,"v2","v1",cutoff-timedelta(days=1),cutoff,cutoff)
        with self.store.session() as db:
            member=db.scalar(select(DatasetMember)); snapshot=db.get(Snapshot,member.snapshot_id)
            self.assertEqual(snapshot.asking_price,Decimal(1000000))

    def test_20_real_child_success_and_crash(self):
        task=self.enqueue()[0]
        worker=Worker(self.store,guard=lambda _:True,fixtures={"123":{"raw":raw()}})
        self.assertTrue(worker.once())
        self.assertEqual(len(snapshots(self.store,1,"123")),1)
        self.enqueue(["124"])
        worker.fixtures={"124":{"mode":"crash"}}
        worker.once()
        self.assertIn("child_crash",health(self.store)["errors_last_24h"])

    def test_21_real_child_deadline_memory_and_shutdown(self):
        self.store.limits=replace(self.store.limits,deadline_seconds=.2,lease_seconds=5)
        self.enqueue(); job=queue.claim(self.store,"deadline")
        started=time.perf_counter()
        with self.assertRaises(SourceError) as caught: run_child(self.store,job,threading.Event(),{"mode":"sleep","seconds":5,"raw":raw()})
        self.assertEqual(caught.exception.code,"task_deadline"); self.assertLess(time.perf_counter()-started,4)
        with patch("intelligence.worker.rss_bytes",return_value=999*1024*1024):
            with self.assertRaises(SourceError) as caught: run_child(self.store,job,threading.Event(),{"raw":raw()})
            self.assertEqual(caught.exception.code,"memory_limit")
        stop=threading.Event(); stop.set()
        with self.assertRaises(SourceError) as caught: run_child(self.store,job,stop,{"raw":raw()})
        self.assertEqual(caught.exception.code,"worker_shutdown")

    def test_22_stopped_worker_has_no_runtime_dependency(self):
        self.enqueue()
        self.assertFalse(health(self.store)["worker_online"])
        for file in ("worker.py","reporter_worker.py","core/runtime.py","core/publishing.py","bot/handler.py"):
            self.assertNotIn("intelligence",(ROOT/file).read_text(encoding="utf8"))

    def test_23_adapter_limits_errors_and_no_cache_writes(self):
        from bot import api_client as api
        class Response:
            status_code=200; headers={}
            def __enter__(self): return self
            def __exit__(self,*_): pass
            def iter_content(self,chunk_size): yield json.dumps({"status":True,"data":{"list":[raw()]}}).encode()
        with patch.object(api.requests,"get",return_value=Response()) as get,patch.object(api,"_db_cache_set") as write,patch.object(api,"_property_cache_set") as memory:
            result=api.fetch_analytics_observation("123",CONFIG)
            self.assertEqual(result["status"],"observed"); write.assert_not_called(); memory.assert_not_called()
            self.assertFalse(get.call_args.kwargs["allow_redirects"])
        response=Response(); response.status_code=429; response.headers={"Retry-After":"12"}
        with patch.object(api.requests,"get",return_value=response):
            with self.assertRaises(SourceError) as caught: api.fetch_analytics_observation("123",CONFIG)
            self.assertEqual(caught.exception.retry_after,12)
        with patch.object(api.requests,"get",side_effect=api.requests.Timeout()):
            with self.assertRaises(SourceError) as caught: api.fetch_analytics_observation("123",CONFIG)
            self.assertEqual(caught.exception.code,"api_timeout")

    def test_24_web_queue_only_permissions_and_failure_isolation(self):
        from core.db import init_db,session_scope,engine as runtime_engine
        from core.models import Owner,Tenant,TenantFeature
        from core.security import issue_session,issue_csrf
        from core.settings import SESSION_COOKIE,CSRF_COOKIE
        from apps.web import main as web
        from apps.web import analytics_routes
        from fastapi.testclient import TestClient
        init_db()
        with session_scope() as db:
            owner=Owner(username=uuid4().hex,password_hash="unused",role="owner")
            admin=Owner(username=uuid4().hex,password_hash="unused",role="superadmin")
            db.add_all([owner,admin]); db.flush()
            tenant=Tenant(bot_id="analytics_web",display_name="آزمون",owner_id=owner.id,config_json='{"environment":"test"}')
            other=Tenant(bot_id="analytics_other",display_name="دیگر",owner_id=admin.id)
            off=Tenant(bot_id="analytics_off",display_name="خاموش",owner_id=owner.id)
            db.add_all([tenant,other,off]); db.flush()
            db.add(TenantFeature(tenant_id=tenant.id,feature_key="golden_property_scoring",enabled=True))
            owner_id,admin_id=owner.id,admin.id
        before=set(inspect(runtime_engine).get_table_names())
        with patch.object(analytics_routes,"analytics_store",return_value=self.store),patch.object(analytics_routes,"read_source_config",return_value=CONFIG),patch("intelligence.source.MelketabrizAdapter.fetch",side_effect=AssertionError("API handler must not fetch")):
            with TestClient(web.app) as client:
                csrf=issue_csrf(); client.cookies.set(SESSION_COOKIE,issue_session(owner_id,"owner",600)); client.cookies.set(CSRF_COOKIE,csrf)
                base="/api/tenants/analytics_web/analytics"
                payload={"codes":["123"],"submission_key":"web-request-123","csrf_token":csrf}
                self.assertEqual(client.post(base+"/tasks",json={**payload,"csrf_token":"invalid"}).status_code,403)
                started=time.perf_counter(); response=client.post(base+"/tasks",json=payload)
                elapsed=(time.perf_counter()-started)*1000
                self.assertEqual(response.status_code,202,response.text)
                identifier=response.json()["tasks"][0]["id"]
                self.assertEqual(client.get(base+"/tasks/"+identifier).status_code,200)
                self.assertEqual(client.get("/api/admin/analytics/health").status_code,403)
                self.assertEqual(client.post("/api/tenants/analytics_other/analytics/tasks",json=payload).status_code,403)
                self.assertEqual(client.post("/api/tenants/analytics_off/analytics/tasks",json=payload).status_code,403)
                with patch.object(self.store,"session",side_effect=__import__('sqlalchemy').exc.OperationalError("fixture",{},Exception())):
                    self.assertEqual(client.get(base+"/tasks/"+identifier).status_code,503)
                    self.assertEqual(client.get('/health').status_code,200)
                    self.assertEqual(client.get('/panel/golden-radar').status_code,200)
                client.cookies.set(SESSION_COOKIE,issue_session(admin_id,"superadmin",600))
                self.assertEqual(client.get('/api/admin/analytics/health').status_code,200)
                print(f"MEASURE enqueue_api_ms={elapsed:.2f} stopped_worker=true external_calls=0",flush=True)
        self.assertEqual(before,set(inspect(runtime_engine).get_table_names()))
        self.assertFalse(any(t.startswith('ai_') for t in before))

    def test_25_actual_worker_process_crash_recovery(self):
        task=self.enqueue()[0]
        process=multiprocessing.get_context('spawn').Process(target=claim_then_crash,args=(str(self.store.engine.url),))
        started=time.perf_counter(); process.start(); process.join(timeout=10)
        if process.is_alive(): process.terminate(); process.join(); self.fail('crash fixture hung')
        self.assertEqual(process.exitcode,23); process.close()
        with self.store.session() as db:
            row=db.get(Task,task['id']); self.assertEqual(row.status,'running')
            row.lease_until=now()-timedelta(seconds=1)
        self.assertEqual(queue.recover(self.store),1)
        self.assertEqual(health(self.store)['errors_last_24h']['worker_crash'],1)
        print(f'MEASURE worker_process_crash_observed_ms={(time.perf_counter()-started)*1000:.2f}',flush=True)

    def test_26_concurrent_same_code_snapshot_dedup(self):
        self.enqueue(); self.enqueue()
        jobs=[queue.claim(self.store,'same-code') for _ in range(2)]
        second=Store(str(self.store.engine.url),self.store.limits); self.addCleanup(second.close)
        observation={'status':'observed','observed_at':now().isoformat()}
        normalized=normalize(raw(),source_config(CONFIG))
        def save(args):
            store,job=args
            return complete(store,job,observation,normalized)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(save,[(self.store,jobs[0]),(second,jobs[1])]))
        self.assertEqual(sum(r['changed'] for r in results),1)
        self.assertEqual(len(snapshots(self.store,1,'123')),1)

    def test_27_verified_feedback_and_prediction_label_rejection(self):
        self.observe()
        with self.store.session() as db:
            scope=db.scalar(select(Scope)); snap=db.scalar(select(Snapshot)); ad=db.scalar(select(Advertisement))
            scope_id,snapshot_id,ad_id=scope.id,snap.id,ad.id
        cutoff=now()
        dataset=freeze_dataset(self.store,1,scope_id,'feedback-dataset','features-v1',cutoff-timedelta(days=1),cutoff,cutoff)
        model_id,prediction_id,outcome_id=uuid4().hex,uuid4().hex,uuid4().hex
        with self.store.session() as db:
            db.add(ModelVersion(id=model_id,scope_id=scope_id,name='schema-fixture-not-trained',model_type='asking_price',version='test',
                dataset_id=dataset['id'],feature_schema='features-v1',training_start=cutoff-timedelta(days=1),training_end=cutoff,
                artifact_reference='fixture://not-a-real-model',artifact_hash='0'*64))
            db.flush()
            db.add(Prediction(id=prediction_id,model_id=model_id,snapshot_id=snapshot_id,prediction_type='asking_price',predicted_at=cutoff,
                horizon_days=30,value=1000000,unit='unknown'))
            db.add(Outcome(id=outcome_id,advertisement_id=ad_id,kind='sale',amount=1100000,unit='unknown',occurred_at=now(),
                origin_kind='human_evidence',source_reference='مدرک ساختگی تست؛ نه معامله واقعی',verification='reported'))
        with self.assertRaises(queue.QueueError): link_feedback(self.store,1,prediction_id,outcome_id,'آزمون')
        with self.store.session() as db:
            outcome=db.get(Outcome,outcome_id); outcome.verification='verified'; outcome.verified_by=1
        link_feedback(self.store,1,prediction_id,outcome_id,'ارجاع تست تأیید انسانی')
        self.assertEqual(len(verified_training_outcomes(self.store,1,scope_id,now())),1)
        with self.assertRaises(queue.QueueError): link_feedback(self.store,2,prediction_id,outcome_id,'آزمون جداسازی')
        from sqlalchemy.exc import IntegrityError
        with self.assertRaises(IntegrityError):
            with self.store.session() as db:
                db.add(Outcome(id=uuid4().hex,advertisement_id=ad_id,kind='sale',occurred_at=now(),origin_kind='model_prediction',
                    source_reference='fake model label',verification='verified',verified_by=1)); db.flush()

    def test_28_retention_and_scope_caps(self):
        self.store.limits=replace(self.store.limits,max_ads_per_scope=1,max_snapshots_per_scope=1)
        self.observe()
        with self.assertRaises(queue.QueueError): self.observe(code='124')
        with self.store.session() as db:
            done=db.scalar(select(Task).where(Task.status=='succeeded')); done.finished_at=now()-timedelta(days=31)
        self.assertEqual(queue.prune_tasks(self.store,days=30,limit=1),1)
        self.assertEqual(len(snapshots(self.store,1,'123')),1)

    def test_29_source_partial_payload_and_input_limits(self):
        from bot import api_client as api
        class Response:
            status_code=200; headers={}
            def __enter__(self): return self
            def __exit__(self,*_): pass
            def iter_content(self,chunk_size): yield b'{"status":true}'
        with patch.object(api.requests,'get',return_value=Response()):
            with self.assertRaises(SourceError) as caught: api.fetch_analytics_observation('123',CONFIG)
            self.assertEqual(caught.exception.code,'partial_response')
        class Huge(Response):
            def iter_content(self,chunk_size): yield b'x'*524289
        with patch.object(api.requests,'get',return_value=Huge()):
            with self.assertRaises(SourceError) as caught: api.fetch_analytics_observation('123',CONFIG)
            self.assertEqual(caught.exception.code,'payload_limit')

    def test_30_enqueue_while_worker_busy_does_not_block(self):
        self.enqueue()
        worker=Worker(self.store,guard=lambda _:True,fixtures={'123':{'mode':'sleep','seconds':1,'raw':raw()}})
        second=Store(str(self.store.engine.url),self.store.limits); self.addCleanup(second.close)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(worker.once)
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                with second.session() as db:
                    running=db.scalar(select(func.count()).select_from(Task).where(Task.status=='running'))
                if running: break
                time.sleep(.02)
            started=time.perf_counter()
            rows=queue.enqueue(second,1,'bot_1',CONFIG,['124'],uuid4().hex)
            elapsed=(time.perf_counter()-started)*1000
            self.assertEqual(len(rows),1); self.assertFalse(future.done())
            self.assertLess(elapsed,1000)
            from bot import api_client as api
            with patch.object(api,'_property_api_get',return_value={'status':True,'data':{'list':[raw('777')]}}),\
                 patch.object(api,'_db_cache_get',return_value=None),patch.object(api,'_db_cache_set'),\
                 patch.object(api,'_property_cache_get',return_value=None),patch.object(api,'_property_cache_set'),\
                 patch.object(api,'_record_metric'):
                lookup_started=time.perf_counter()
                property_row=api.fetch_property_by_code('777',source=CONFIG)
                lookup_ms=(time.perf_counter()-lookup_started)*1000
                self.assertEqual(property_row['code'],'777'); self.assertLess(lookup_ms,1000)
            future.result(timeout=10)
        print(f'MEASURE enqueue_while_worker_busy_ms={elapsed:.2f} mocked_bot_lookup_ms={lookup_ms:.2f}',flush=True)

    def test_31_expiry_and_relative_image_provenance(self):
        data=raw(); del data['isPublished']; data['isExpired']=True
        data['images']=[{'image':'/images/example.jpg?token=never-retain'}]
        fields=normalize(data,source_config(CONFIG))['fields']
        self.assertEqual(fields['availability']['value'],'expired')
        self.assertEqual(fields['availability']['state'],'present')
        self.assertEqual(fields['availability']['path'],'isExpired')
        self.assertEqual(fields['images']['value'],['/images/example.jpg'])
        self.assertEqual(fields['source_updated_at']['state'],'not_observed')


if __name__=="__main__":
    result=unittest.main(verbosity=2,exit=False).result
    from core.db import engine
    engine.dispose(); TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)
