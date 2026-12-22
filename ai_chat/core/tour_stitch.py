"""CPU-only spherical stitcher. Rotations map camera (right, down, forward) to world."""
import math
import os
from pathlib import Path
import cv2 as cv
import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix
from scipy.spatial.transform import Rotation

cv.setNumThreads(1)
cv.ocl.setUseOpenCL(False)


class Retake(ValueError):
    pass


def fail(i, msg):
    raise Retake(f"تصویر {i+1} · {msg}")


def read(path):
    img = cv.imread(str(path), cv.IMREAD_COLOR | cv.IMREAD_IGNORE_ORIENTATION)
    if img is None:
        raise Retake("تصویر خوانده نشد")
    return img


def rays(xy, f, k):
    p = xy / f[:, None]
    # Invert shared first-order radial distortion.
    r = k * (p*p).sum(1, keepdims=True)
    u = p
    for _ in range(3):
        u = p / np.maximum(.6, 1 + k*(u*u).sum(1, keepdims=True))
    v = np.column_stack((u, np.ones(len(p))))
    return v / np.linalg.norm(v, axis=1)[:, None]


def solve(paths, meta, report):
    n = len(paths)
    rotations = Rotation.from_quat([m["quaternion"] for m in meta]).as_matrix()
    shapes, focals, pts, desc = [], [], [], []
    sift = cv.SIFT_create(nfeatures=1700, contrastThreshold=.022)
    for i, path in enumerate(paths):
        image = read(path)
        h, w = image.shape[:2]
        if [w,h] != meta[i]["dimensions"] or min(w,h)<200:
            fail(i, "ابعاد نامعتبر")
        shapes.append((w,h))
        focals.append(min(w,h)/2/math.tan(math.radians(meta[i]["fov"]/2)))
        scale = min(1, 960/max(w,h))
        small = cv.resize(image, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
        gray = cv.cvtColor(small, cv.COLOR_BGR2GRAY)
        if not 10 < gray.mean() < 246 or cv.Laplacian(gray,cv.CV_32F).var()<5:
            fail(i, "نور یا وضوح ناکافی است؛ دوباره ثبت کنید")
        keys, d = sift.detectAndCompute(gray, None)
        if len(keys)<10:
            fail(i, "بافت کافی نیست؛ جزئیات بیشتری در کادر بگیرید")
        pts.append(np.array([k.pt for k in keys])/scale - [(w-1)/2,(h-1)/2])
        desc.append(d)
    f = np.array(focals)
    report("matching")
    pairs, graph = [], [set() for _ in paths]
    matcher = cv.FlannBasedMatcher(dict(algorithm=1, trees=4),dict(checks=48))
    for i in range(n):
        matcher.clear()
        matcher.add([desc[i]])
        matcher.train()
        for j in range(i):
            if rotations[i,:,2] @ rotations[j,:,2] < .24:
                continue
            hits = [(a.trainIdx,a.queryIdx) for a,b in matcher.knnMatch(desc[j], k=2)
                    if a.distance < .75*b.distance]
            if len(hits)<9:
                continue
            ii,jj = np.array(hits).T
            x,y = pts[i][ii],pts[j][jj]
            _, mask = cv.findHomography(x,y,cv.RANSAC,max(3,f[j]*.005),maxIters=600)
            if mask is None:
                continue
            a = rays(x,np.full(len(x),f[i]),0) @ rotations[i].T
            b = rays(y,np.full(len(y),f[j]),0) @ rotations[j].T
            valid = mask.ravel().astype(bool) & ((a*b).sum(1)>.955)
            if valid.sum()<8 or np.ptp(x[valid],axis=0).max()<f[i]*.05:
                continue
            graph[i].add(j)
            graph[j].add(i)
            pairs.extend((i,j,p,q) for p,q in list(zip(x[valid],y[valid]))[:55])
    connected = {0}
    for _ in paths:
        connected.update(set().union(*(graph[i] for i in connected)))
    if len(connected)<n:
        fail(next(i for i in range(n) if i not in connected), "اتصال یافت نشد؛ با همپوشانی بیشتر ثبت کنید")
    left,right,x,y = map(np.array,zip(*pairs))
    # Sparse rotation-only bundle adjustment with shared focal multiplier and lens k1.
    def unpack(z):
        return Rotation.from_rotvec(z[:-2].reshape(-1,3)).as_matrix() @ rotations, f*z[-2], z[-1]

    def error(z):
        mats, lens, k = unpack(z)
        def world(indices, xy):
            return np.einsum('ijk,ik->ij',mats[indices],rays(xy,lens[indices],k))
        return np.r_[((world(left,x)-world(right,y))*500).ravel(),
                     z[:-2]*15,(z[-2]-1)*12,z[-1]*15]

    m = 3*len(pairs)
    size = 3*n+2
    sparse = lil_matrix((m+size,size), dtype=int)
    for r, idx in enumerate((left,right)):
        for t in range(3):
            sparse[np.arange(m), np.repeat(3*idx,3)+t]=1
    sparse[:m,-2:]=1
    sparse[m+np.arange(size),np.arange(size)]=1
    bounds = np.r_[np.full(size-2,.35), .45, .22]
    initial = np.r_[np.zeros(size-2),1.,0.]
    result = least_squares(error,initial,jac_sparsity=sparse.tocsr(),loss='soft_l1',
                           bounds=(initial-bounds,initial+bounds),max_nfev=32,ftol=1e-5)
    distances = np.linalg.norm(error(result.x)[:m].reshape(-1,3),axis=1)
    for i in range(n):
        if np.median(distances[(left==i)|(right==i)])>5:
            fail(i, "خطای اتصال زیاد است؛ بدون جابه‌جایی لنز بچرخید")
    return (*unpack(result.x),np.array(shapes),float(np.median(distances)))


def sphere(x,y,w,h,size):
    yaw = ((np.arange(x,x+w,dtype=np.float32)+.5)/size-.5)*2*np.pi
    lat = ((np.arange(y,y+h,dtype=np.float32)+.5)/size-.25)*2*np.pi
    return np.stack((np.outer(np.cos(lat),np.sin(yaw)),
                     np.broadcast_to(np.sin(lat)[:,None],(h,w)),
                     np.outer(np.cos(lat),np.cos(yaw))),axis=-1)


def project(world, mat, f, k, shape):
    cam = world @ mat.astype('f')
    z = cam[:,:,2]
    u,v = (cam[:,:,:2]/np.maximum(.3,z[:,:,None])).transpose(2,0,1)
    scale = np.float32(f)*(1+np.float32(k)*(u*u+v*v))
    x,y = u*scale,v*scale
    edge = 1-np.maximum(abs(x)/(shape[0]*.5-2),abs(y)/(shape[1]*.5-2))
    weight = np.where((z>.35)&(edge>0),edge*z,0)
    return (x+float(shape[0]-1)/2,y+float(shape[1]-1)/2,weight)


def hole(x,y,size):
    raise Retake(f"پوشش ناقص؛ جهت {round(360*x/size-180)}°، ارتفاع {round(90-360*y/size)}° را دوباره بگیرید")


def stitch(paths, meta, dest, report):
    report("quality")
    mats, fs, k, shapes, residual = solve(paths,meta,report)
    report("blending")
    # Estimate gains only from corresponding overlapping pixels.
    world = sphere(0,0,512,256,512)
    ref = np.zeros((256,512),np.float32)
    count = ref.copy()
    samples = []
    for path,mat,f,shape in zip(paths,mats,fs,shapes):
        x,y,w = project(world,mat,f,k,shape)
        lum = cv.remap(cv.cvtColor(read(path),cv.COLOR_BGR2GRAY),x,y,cv.INTER_LINEAR)
        valid = (w>0)&(lum>10)&(lum<248)
        ref[valid]+=lum[valid]
        count[valid]+=1
        samples.append((valid,lum))
    gains = []
    for valid,lum in samples:
        mask = valid & (count>1)
        gains.append(float(np.clip(np.median(ref[mask]/count[mask]/lum[mask]),.7,1.4)) if mask.any() else 1.)
    limit = min(int(os.getenv("TOUR_MAX_WIDTH","4096")),6144)
    size = max(512,min(limit,int(2*np.pi*np.median(fs)))//128*128)
    out = np.empty((size//2,size,3),np.uint8)
    pad, tile = 32,512
    # Longitude wraps through the padded border. Choose a weighted Voronoi seam
    # by distance to lens edge. Keep only the winning masks and one decoded image.
    for y0 in range(0,size//2,tile):
        for x0 in range(0,size,tile):
            w,h = min(tile,size-x0),min(tile,size//2-y0)
            W,H = w+2*pad,h+2*pad
            rays3 = sphere(x0-pad,y0-pad,W,H,size)
            best = np.zeros((H,W),np.float32)
            owner = np.full((H,W),-1,np.int16)
            for i,mat in enumerate(mats):
                if (rays3[::8,::8] @ mat[:,2].astype('f')).max()<.3:
                    continue
                weight = project(rays3,mat,fs[i],k,shapes[i])[2]
                owner[weight>best]=i
                np.maximum(best,weight,out=best)
            missing = np.argwhere(owner[pad:pad+h,pad:pad+w]<0)
            if len(missing):
                dy,dx = missing[len(missing)//2]
                hole(x0+dx,y0+dy,size)
            blender = cv.detail_MultiBandBlender(0,4)
            blender.prepare((0,0,W,H))
            for i in np.unique(owner):
                if i<0:
                    continue
                x,y,_ = project(rays3,mats[i],fs[i],k,shapes[i])
                image = cv.remap(read(paths[i]),x,y,cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)
                blender.feed(cv.convertScaleAbs(image,alpha=gains[i]).astype(np.int16),
                             (owner==i).astype(np.uint8)*255,(0,0))
            merged,mask = blender.blend(None,None)
            out[y0:y0+h,x0:x0+w] = merged[pad:pad+h,pad:pad+w].clip(0,255)
    if not cv.imwrite(str(dest),out,[cv.IMWRITE_JPEG_QUALITY,94]):
        raise IOError("JPEG")
    return dict(width=size,height=size//2,median_error_deg=residual*180/(500*np.pi),k1=float(k))
