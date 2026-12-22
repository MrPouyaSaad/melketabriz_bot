"""One private job per scan. Single API scheduler, resource-bounded subprocesses."""
import hashlib
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from uuid import UUID, uuid4

from pydantic import Field
from PIL import Image
from .ai_chat_crm_tours import AuthError, Draft, ImageKey, Input, Name

pool = ThreadPoolExecutor(max_workers=int(os.getenv("TOUR_CONCURRENCY", "1")))
lock = Lock()
active = set()


class Frame(Input):
    id: UUID
    key: ImageKey
    yaw: float
    pitch: float = Field(ge=-90,le=90)
    roll: float
    quaternion: tuple[float,float,float,float]
    timestamp: int
    dimensions: tuple[int,int]
    orientation: float
    fov: float = Field(ge=25,le=105)
    quality: float


class Scan(Input):
    station: UUID
    name: Name
    frames: list[Frame] = Field(min_length=6,max_length=120)


def write(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data),encoding='utf8')
    tmp.replace(path)


def status(tours, tid, job):
    tour = tours.get(tid)
    path = tours.root / str(tid) / str(job) / 'status.json'
    if tour['publication_status'] != 'PRIVATE' or not path.is_file():
        raise AuthError(404,'job unavailable')
    with lock:
        state = json.loads(path.read_text('utf8'))
        if path not in active and state['stage'] not in ('ready','failed'):
            return dict(stage='failed',error='پردازش قطع شد؛ دوباره تلاش کنید')
        return state


def submit(tours, tid, data):
    tour = tours.get(tid)
    if tour['tour_type']!='PANORAMA_360' or tour['publication_status']!='PRIVATE':
        raise AuthError(409,'invalid tour')
    keys = [frame.key for frame in data.frames]
    if len(set(keys))!=len(keys) or len({f.id for f in data.frames})!=len(keys):
        raise AuthError(422,'duplicate frame')
    for frame in data.frames:
        path = tours.path(tid,frame.key)
        if not path.is_file() or path.suffix!='.jpg' or path.stat().st_size>10000000:
            raise AuthError(422,'invalid frame')
        with Image.open(path) as im:
            if im.size!=frame.dimensions or im.width*im.height>9000000:
                raise AuthError(422,'invalid dimensions')
        if not .98<sum(x*x for x in frame.quaternion)<1.02:
            raise AuthError(422,'invalid orientation')
    payload = data.model_dump(mode='json')
    job = str(UUID(bytes=hashlib.sha256(data.model_dump_json().encode()).digest()[:16]))
    folder = tours.root / str(tid) / job
    state = folder / 'status.json'
    with lock:
        if state in active or (state.exists() and json.loads(state.read_text())['stage']=='ready'):
            return {'job':job}
        if len(active)>=4 or any(p.parent.parent==folder.parent for p in active):
            raise AuthError(409,'busy')
        stations = [{k:v for k,v in s.items() if k!='status'} for s in tour['stations']]
        station = dict(id=str(data.station),name=data.name,raw_frames=keys)
        if any(s['id']==station['id'] and s.get('panorama_key') for s in stations):
            raise AuthError(409,'already processed')
        stations = [s for s in stations if s['id']!=station['id']] + [station]
        saved = tours.change(tid,'draft',Draft(revision=tour['revision'],stations=stations))
        folder.mkdir(exist_ok=True,mode=0o700)
        write(folder/'input.json',payload)
        write(state,dict(stage='queued'))
        active.add(state)
        pool.submit(run,tours,tid,stations,saved['revision'],state)
    return {'job':job}


def run(tours,tid,stations,revision,state):
    folder = state.parent
    try:
        env = dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
        subprocess.run([sys.executable,'-m','ai_chat.core.tour_jobs',str(folder)],
                       timeout=900,check=True,env=env)
        result = json.loads(state.read_text())
        if result['stage']=='failed':
            return
        if result['stage']!='rendered':
            raise RuntimeError()
        output = folder/'sphere.jpg'
        key = hashlib.sha256(output.read_bytes()).hexdigest()+'.jpg'
        output.replace(tours.path(tid,key))
        stations[-1]['panorama_key']=key
        tours.change(tid,'draft',Draft(revision=revision,stations=stations))
        write(state,dict(result,stage='ready',key=key))
    except Exception:
        write(state,dict(stage='failed',error='پردازش متوقف شد؛ دوباره تلاش کنید'))
    finally:
        with lock:
            active.discard(state)


def worker(folder):
    from .tour_stitch import stitch,Retake
    frames = json.loads((folder/'input.json').read_text())['frames']
    paths = [folder.parent/frame['key'] for frame in frames]
    start = time.monotonic()
    def report(stage):
        write(folder/'status.json',dict(stage=stage))
    try:
        stats = stitch(paths,frames,folder/'sphere.jpg',report)
        write(folder/'status.json',dict(stage='rendered',seconds=round(time.monotonic()-start,2),**stats))
    except Retake as exc:
        write(folder/'status.json',dict(stage='failed',error=str(exc)))


if __name__=='__main__':
    worker(Path(sys.argv[1]))
