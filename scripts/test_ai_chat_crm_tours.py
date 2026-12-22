"""Tour Studio 01: isolated CRM sessions, synthetic media and SQLite only."""
import io
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, text

from ai_chat.core.ai_chat_crm_accounts import AccountRepository
from ai_chat.core.ai_chat_crm_auth import AuthRepository, ROLE_ADVISOR, ROLE_MANAGER
from ai_chat.web.ai_chat_crm_auth_app import create_app
from ai_chat.web import ai_chat_tour_routes
from deploy.migrate import validate_file

API = "/api/advisor/tours"
MIGRATION = Path(__file__).resolve().parents[1] / "deploy/migrations/20261219_0001_ai_chat_crm_tours.sql"


def uid():
    return str(uuid4())


def migrate(engine):
    validate_file(MIGRATION)
    with engine.begin() as db:
        for stmt in MIGRATION.read_text(encoding="utf-8").split(";"):
            if stmt.strip():
                db.exec_driver_sql(stmt)


class TourTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.media = root / "private_media/tours"
        self.enterContext(patch.object(ai_chat_tour_routes, "PRIVATE_ROOT", self.media))
        self.engine = create_engine("sqlite:///" + str(root / "test.sqlite"))
        self.addCleanup(self.engine.dispose)
        self.repo = AuthRepository(self.engine)
        self.accounts = AccountRepository(self.engine, self.repo)
        self.now = int(time.time())
        self.teams = [self.accounts.create(username="manager"+str(i), password_hash="unused",
                     role=ROLE_MANAGER, now=self.now)["subject"] for i in range(2)]
        migrate(self.engine)
        self.env = {"BOT_ENVIRONMENT":"test", "AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY":Fernet.generate_key().decode()}
        self.app = create_app("advisor", repository=self.repo, accounts=self.accounts, env=self.env)
        self.client = self.login("advisor1", self.teams[0])

    def login(self, username, team):
        self.accounts.create_with_password(username=username, password="OnlyForTests123!",
                                           role=ROLE_ADVISOR, manager_subject=team, now=self.now)
        client = self.enterContext(TestClient(self.app, base_url="https://orbit-c9.advisor24.ir"))
        login = client.post("/api/auth/login", json={"username":username, "password":"OnlyForTests123!"})
        self.assertEqual(login.status_code, 200, login.text[:100])
        client.headers["X-CSRF-Token"] = client.cookies["aiccrm_advisor_csrf"]
        return client

    def post(self, url, data):
        res = self.client.post(url, json=data)
        self.assertEqual(res.status_code, 200, res.text[:250])
        return res.json()

    def create(self, kind="PANORAMA_360"):
        data = {"request_id":uid(), "tour_type":kind}
        tour = self.post(API, data)
        self.assertEqual(self.post(API, data), tour)
        self.assertFalse(tour["attached"])
        self.assertIsNone(tour["listing_id"])
        return API + "/" + tour["id"]

    def upload(self, url, video=False):
        if video:
            content, mime = b"\x00\x00\x00\x18ftypisom" + bytes(12), "video/mp4"
        else:
            buf = io.BytesIO()
            Image.new("RGB", (32,16)).save(buf, "PNG")
            content, mime = buf.getvalue(), "image/png"
        def send():
            return self.client.post(url + "/media", files={"file":("ignore-me", content, mime)})
        res = send()
        self.assertEqual(res.status_code, 200, res.text[:200])
        self.assertEqual(send().json(), res.json())
        return res.json()["key"]

    def test_scoped_http_and_private_files(self):
        url = self.create()
        key = self.upload(url)
        self.post(url+"/draft", {"revision":1, "cover_key":key})
        self.assertEqual(self.client.get(url+"/cover").status_code, 200)
        for visitor in [self.login("peer1", self.teams[0]), self.login("outside1", self.teams[1])]:
            self.assertEqual(visitor.get(API).json()["items"], [])
            for suffix in ["", "/cover", "/media/"+key]:
                self.assertEqual(visitor.get(url+suffix).status_code, 404)
            for suffix in ["/draft", "/disable"]:
                self.assertEqual(visitor.post(url+suffix, json={"revision":2}).status_code, 404)
            self.assertEqual(visitor.post(url+"/media", files={"file":("x", b"x")}).status_code, 404)
        other = self.create()
        self.assertEqual(self.client.post(other+"/draft",json={"revision":1,"cover_key":key}).status_code,422)
        account = self.accounts.get_by_username("advisor1")
        self.accounts.update_profile(account["id"], {"manager_subject":self.teams[1]}, self.now)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(url+"/cover").status_code, 404)

    def test_auth_csrf_and_type(self):
        with TestClient(self.app) as guest:
            self.assertEqual(guest.get(API).status_code, 401)
        self.assertEqual(self.login("orphan1","").get(API).status_code,403)
        for panel in ("manager","superadmin"):
            app = create_app(panel, repository=self.repo, accounts=self.accounts, env=self.env)
            self.assertFalse(any(r.path.startswith(API) for r in app.routes))
        data = {"request_id":uid(),"tour_type":"VIDEO_TOUR"}
        for k in ("organization_id","owner_subject","publication_status","listing_id"):
            self.assertEqual(self.client.post(API,json={**data,k:"x"}).status_code,422)
        self.client.headers.pop("X-CSRF-Token")
        self.assertEqual(self.client.post(API,json=data).status_code,403)

    def test_panorama_old_data_and_order(self):
        url = self.create()
        key = self.upload(url)
        a,b = uid(),uid()
        draft = {"revision":1,"stations":[{"id":a,"name":"ورودی","raw_frames":[key]},
                                          {"id":b,"name":"اتاق","panorama_key":key}],
                 "links":[{"source":a,"target":b,"yaw":45,"pitch":-20}]}
        first = self.post(url+"/draft",draft)
        self.assertEqual(first,self.post(url+"/draft",draft))
        self.assertEqual(first["processing_status"], "PENDING")
        self.assertEqual(self.client.post(url+"/confirm",json={"revision":2,"confirmed":True}).status_code,409)
        for target,pitch in ((uid(),0),(a,0),(b,91)):
            invalid = {"revision":2,"links":[{"source":a,"target":target,"yaw":0,"pitch":pitch}]}
            self.assertEqual(self.client.post(url+"/draft",json=invalid).status_code,422)
        self.post(url+"/order",{"revision":2,"station_ids":[b,a]})
        self.assertEqual(self.client.post(url+"/draft",json={"revision":2,"title":"stale"}).status_code,409)
        updated = self.post(url+"/draft",{"revision":3,"title":"نمونه"})
        self.assertEqual(updated["stations"][1]["raw_frames"],[key])
        self.assertEqual(updated["links"],draft["links"])
        # Rehearse a legacy linked row without changing its id, media or CRM accounts.
        with self.engine.begin() as db:
            db.execute(text("UPDATE ai_chat_crm_tours SET listing_id='old-7',listing_source='legacy'"))
        original = self.client.get(url).json()
        migrate(self.engine)
        self.assertEqual(original,self.client.get(url).json())
        self.assertTrue(original["attached"])
        self.assertEqual(self.client.get(url+"/media/"+key).status_code,200)
        self.assertEqual(len(self.client.get(API).json()["items"]),1)

    def test_video_trim_confirm_disable(self):
        url = self.create("VIDEO_TOUR")
        key = self.upload(url,True)
        station = {"id":uid(),"name":"حیاط","duration_ms":9000,"trim_start_ms":100,"trim_end_ms":8800,"video_key":key}
        for change in ({"trim_end_ms":9200},{"trim_start_ms":8800},{"panorama_key":"0"*64+".png"}):
            self.assertEqual(self.client.post(url+"/draft",json={"revision":1,"stations":[{**station,**change}]}).status_code,422)
        draft = self.post(url+"/draft",{"revision":1,"stations":[station]})
        self.assertEqual(draft["processing_status"],"READY")
        self.assertEqual(self.client.post(url+"/confirm",json={"revision":2,"confirmed":False}).status_code,422)
        confirmed = self.post(url+"/confirm",{"revision":2,"confirmed":True})
        self.assertIsNotNone(confirmed["confirmed_at"])
        self.assertEqual(confirmed["publication_status"],"PRIVATE")
        self.assertFalse(confirmed["attached"])
        off = self.post(url+"/disable",{"revision":3})
        self.assertEqual(off,self.post(url+"/disable",{"revision":3}))
        self.assertEqual(off["publication_status"],"DISABLED")
        self.assertEqual(self.client.get(url+"/media/"+key).status_code,404)
        self.assertTrue((self.media / off["id"] / key).exists())

    def test_ready_panorama_confirmation(self):
        url = self.create()
        key = self.upload(url)
        station = {"id": uid(), "name": "Hall", "panorama_key": key,
                   "raw_frames": [key], "cover_key": key}
        self.post(url + "/draft", {"revision": 1, "cover_key": key, "stations": [station]})
        future = {"revision": 3, "confirmed": True}
        self.assertEqual(self.client.post(url + "/confirm", json=future).status_code, 409)
        request = {"revision": 2, "confirmed": True}
        result = self.post(url + "/confirm", request)
        self.assertIsNotNone(result["confirmed_at"])
        self.assertEqual(result, self.post(url + "/confirm", request))
        self.assertFalse(result["attached"])
