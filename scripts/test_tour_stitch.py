"""Synthetic textured sphere only. No fixtures or demo files in the release."""
import os
import json
from pathlib import Path
import tempfile
import time
from uuid import uuid4

import cv2 as cv
import numpy as np
from scipy.spatial.transform import Rotation
from ai_chat.core.tour_stitch import stitch, Retake


def fixture(folder, scan=False):
    rng = np.random.default_rng(12)
    texture = rng.integers(30,220,(500,1000,3),dtype='uint8')
    source = cv.resize(texture,(2048,1024),interpolation=cv.INTER_CUBIC)
    for i in range(1200):
        x,y = rng.integers([0,0],[2048,1024])
        cv.circle(source,(int(x),int(y)),int(rng.integers(4,20)),tuple(map(int,rng.integers(0,255,3))),-1)
    w,h = 480,720
    focal = w/2/np.tan(np.deg2rad(22 if scan else 28))
    y,x = np.mgrid[:h,:w].astype('f')
    rays = np.stack((x-w/2+.5,y-h/2+.5,np.full_like(x,focal)),axis=-1)
    rays /= np.linalg.norm(rays,axis=-1,keepdims=True)
    paths,meta=[],[]
    rows = [(0,13),(30,12),(60,7),(90,1),(-30,12),(-60,7),(-90,1)] if scan else [(0,10),(45,8),(90,1),(-45,8),(-90,1)]
    for pitch,n in rows:
        for i in range(n):
            yaw = i*360/n
            rot = Rotation.from_euler('YX',[yaw,pitch],degrees=True)
            a,b,c = (rays @ rot.as_matrix().astype('f').T).transpose(2,0,1)
            img = cv.remap(source,(np.arctan2(a,c)/np.pi+1)*1024,np.arcsin(b)/np.pi*1024+512,
                           cv.INTER_LINEAR,borderMode=cv.BORDER_WRAP)
            path = folder / f"{len(meta)}.jpg"
            cv.imwrite(str(path),img)
            paths.append(path)
            pose = rot * Rotation.from_rotvec(rng.normal(0,.005,3))
            meta.append(dict(id=str(uuid4()),yaw=yaw,pitch=pitch,roll=0,
                             quaternion=pose.as_quat().tolist(),timestamp=1700000000000+len(meta),
                             dimensions=[w,h],orientation=0,fov=55,quality=80))
    return paths,meta,source


def test_sphere():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        paths,meta,source = fixture(folder)
        start = time.monotonic()
        result = stitch(paths,meta,folder/'result.jpg',print)
        image = cv.imread(str(folder/'result.jpg'))
        print(result,round(time.monotonic()-start,1))
        assert image.shape[1]==2*image.shape[0] and result['median_error_deg']<.5
        assert np.mean(image.min(2)==0)<.01
        # Detect global inversion or swapped axes, allowing a small orientation offset.
        def blur(im):
            return cv.resize(im,(48,24),interpolation=cv.INTER_AREA).astype(float)
        similarity=np.corrcoef(blur(image).ravel(),blur(source).ravel())[0,1]
        print('correlation',similarity)
        assert similarity>.65
        try:
            stitch(paths[:10],meta[:10],folder/'bad.jpg',print)
        except Retake:
            assert not (folder/'bad.jpg').exists()
        else:
            raise AssertionError('missing polar caps accepted')


if __name__ == '__main__':
    test_sphere()
