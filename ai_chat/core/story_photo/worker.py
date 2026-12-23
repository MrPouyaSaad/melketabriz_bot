"""Isolated story worker. Requires numpy and opencv-python-headless."""
import sys
import io
from PIL import Image, ImageOps
from pathlib import Path
import numpy as np
import cv2 as cv

cv.setNumThreads(1)
def crop(img):
 h,w=img.shape[:2];return img[h//2-80:h//2+80,w//2-205:w//2+205]
def blur(x,s):return cv.GaussianBlur(x,(0,0),s)
def gray(x):return cv.cvtColor(x,cv.COLOR_BGR2GRAY)
def features(r,a,mask):
 y=gray(r)
 color=(r-y[:,:,None])/(1-blur(1-np.exp(-a),1.1)[:,:,None])
 Y=y*np.exp(a)
 # estimates from visible neighbors and the translucent mark
 candidates=[Y,cv.bilateralFilter(Y,7,13,2),cv.medianBlur(Y,3)]
 clear=(1-mask)
 for s in [1.1,2.4,5.5]:
  m=blur(clear,s)
  candidates.append((blur(y*clear,s)+.008*Y)/(m+.008))
  candidates.append(blur(Y,s))
 # smooth along rather than through local edges
 for dist in [2,5,10]:
  predictions=[];cost=[]
  for dx,dy in [(0,1),(1,0),(1,1),(1,-1)]:
   def shift(x,k):return np.roll(x,(dy*k,dx*k),(0,1))
   left,right=shift(Y,dist),shift(Y,-dist)
   predictions.append((left+right)*.5)
   cost.append(blur(abs(left-right),1.1)+.25*abs(Y-predictions[-1]))
  weights=1/(np.stack(cost)+2)**3
  candidates.append(np.sum(weights*np.stack(predictions),0)/weights.sum(0))
 f=[Y/160,a,blur(a,2),blur(mask,3),gray(r)/160]
 for p in candidates[1:]:
  delta=(p-Y)/18
  f.extend([delta,abs(delta),blur(abs(delta),1.6)])
 X=np.stack([x[mask>0] for x in f],axis=1).clip(-5,5)
 return X,Y,color
def predict(r,a,mask,net):
 X,Y,c=features(r,a,mask)
 w,b,v,d=net
 correction=(np.tanh(X@w+b)@v+d).ravel()*18
 Y[mask>0]+=np.clip(correction,-50,50)
 c=.3*c+.7*blur(c,1.35)
 return np.where(mask[:,:,None]>0,Y[:,:,None]+c,r).clip(0,255)
def finish(r,mask):
 # estimate high-frequency components, keep original texture off the lettering
 y=gray(r)
 base=blur(y,1.3)
 grad=np.maximum(abs(cv.Sobel(base,-1,1,0)),abs(cv.Sobel(base,-1,0,1)))/8
 edge=blur(np.minimum(grad,9),1.6)
 smooth=np.clip((2.3-edge)/1.9,0,1)
 clear=1-mask
 out=r.copy()
 for s in [5,2]:
  cnt=blur(clear,s)
  mean=blur(r*clear[:,:,None],s)/(cnt[:,:,None]+.00001)
  change=np.max(abs(mean-r),axis=2)
  conf=np.clip(cnt/.12,0,1)*np.clip((10-change)/6,0,1)*smooth*mask
  out=out+(mean-out)*conf[:,:,None]
 return out
def enhance(img):
    # Work in luminance, with a soft shoulder to retain bright window detail.
    ycc = cv.cvtColor(img, cv.COLOR_BGR2YCrCb)
    y = ycc[:, :, 0]
    median = np.median(y[::5, ::5])
    strength = float(np.clip((175 - median) / 112, .12, .68))
    t = np.arange(256, dtype=np.float32) / 255
    curve = t + strength * t * (1 - t) * (1.55 - 1.15 * t)
    toned = cv.LUT(y, np.rint(255 * curve).astype(np.uint8))
    clean = cv.bilateralFilter(toned, 5, 14, 2)
    base = cv.addWeighted(toned, .6, clean, .4, 0)
    local = cv.createCLAHE(clipLimit=1.8, tileGridSize=(10, 10)).apply(base)
    detail = cv.subtract(clean, blur(clean, 1.35), dtype=cv.CV_16S)
    detail[np.abs(detail) < 3] = 0
    np.clip(detail, -12, 12, out=detail)
    # Limit haloing near the ends of the tonal range.
    detail[(base < 15) | (base > 239)] = 0
    lighting = cv.resize(base, (96, 96), interpolation=cv.INTER_AREA)
    lighting = cv.resize(blur(lighting, 5), (base.shape[1], base.shape[0]))
    contrast = cv.addWeighted(base, 1.12, lighting, -.12, 0)
    result = cv.addWeighted(contrast, .72, local, .28, 0)
    ycc[:, :, 0] = cv.addWeighted(result, 1, detail, .8, 0, dtype=cv.CV_8U)
    for channel in (1, 2):
        ycc[:,:,channel] = cv.LUT(ycc[:,:,channel], np.clip(128 + (np.arange(256)-128)*1.07,0,255).round().astype(np.uint8))
    return cv.cvtColor(ycc, cv.COLOR_YCrCb2BGR)


def restore_patch(img,root):
 w=img.shape[1]
 if img.shape[:2] not in [(1080,810),(1000,750)]:raise ValueError('Unsupported dimensions')
 net=list(np.load(root/'model.npz').values())
 m=np.load(root/('m%d.npz'%w))
 a,mask=m['a'],m['mask']
 r=crop(img).astype('float32')
 y=gray(r)
 def score(lum):
  g=np.log(lum.clip(8))
  dx,dy=np.diff(a,axis=1),np.diff(a,axis=0)
  return -float((np.sum(dx*np.diff(g,axis=1))+np.sum(dy*np.diff(g,axis=0)))/(np.sum(dx*dx)+np.sum(dy*dy)))
 if not .68<score(y)<1.32:raise ValueError('Watermark mismatch; keep original')
 out=finish(predict(r,a,mask,net).round(),mask)
 # On textured photos the learned correction can suppress real edges.
 # Blend with the analytical inverse of the translucent overlay, then
 # recheck the residual using the same acceptance threshold.
 residual=score(gray(out))
 if residual>.14:
  inverse=np.minimum(255,r*np.exp(a[:,:,None]))
  inverse=np.where(mask[:,:,None]>0,inverse,r)
  inv_score=score(gray(inverse))
  if inv_score < residual:
   amount=np.clip((residual-.075)/(residual-inv_score),0,1)
   out=((1-amount)*out+amount*inverse).astype(np.float32)
 # Strong scene edges can dominate the ordinary gradient score. Bound
 # their influence and require independent evidence of the original mark.
 def bounded_score(lum):
  g=np.log(lum.clip(8))
  gradients=[np.diff(a,axis=k) for k in (0,1)]
  norm=sum((d*np.clip(d,-.4,.4)).sum() for d in gradients)
  return -sum((d*np.clip(np.diff(g,axis=k),-.4,.4)).sum()
              for k,d in enumerate(gradients))/norm
 if abs(score(gray(out)))>.14:
  if bounded_score(y)<.72 or abs(bounded_score(gray(out)))>.14:
   raise ValueError('Residual; keep original')
 return out.clip(0,255).round().astype('uint8'), mask


def process(img, root):
    h, w = img.shape[:2]
    result = img.copy()
    if (w, h) in {(810, 1080), (750, 1000)}:
        crop(result)[:] = restore_patch(img, root)[0]
        return result

    # Match the trained template in normalized coordinates. Only composite
    # the masked pixels back at source resolution, respecting pixel centers.
    # Search around the optical center without distorting non-portrait photos.
    for scale in dict.fromkeys((max(w,h)/1080, min(w,h)/810)):
        if scale < .5 or 410*scale > w or 160*scale > h:
            continue
        matrix = np.float32([[scale,0,(w-1)/2-404.5*scale],
                             [0,scale,(h-1)/2-539.5*scale]])
        if abs(4*w-3*h) <= 4 and h >= 1080:
            normalized = cv.resize(img, (810,1080), interpolation=cv.INTER_AREA)
        else:
            normalized = cv.warpAffine(img, matrix, (810,1080),
                                       flags=cv.INTER_LINEAR | cv.WARP_INVERSE_MAP)
        try:
            repaired, mask = restore_patch(normalized, root)
            break
        except ValueError:
            continue
    else:
        raise ValueError("No matching watermark")
    sx = sy = scale
    rx, ry = round(205 * sx), round(80 * sy)
    patch = result[h//2-ry:h//2+ry, w//2-rx:w//2+rx]
    transform = np.float32([[sx, 0, w/2-(w//2-rx)-204.5*sx-.5],
                            [0, sy, h/2-(h//2-ry)-79.5*sy-.5]])
    size = (2*rx, 2*ry)
    fixed = cv.warpAffine(repaired, transform, size, flags=cv.INTER_CUBIC)
    alpha = cv.warpAffine(blur(mask, .65), transform, size)[:, :, None]
    patch[:] = np.rint(patch*(1-alpha) + fixed*alpha).astype(np.uint8)
    return result


if __name__ == "__main__":
    raw = sys.stdin.buffer.read()
    with Image.open(io.BytesIO(raw)) as src:
        if src.width * src.height > 16_000_000:
            sys.exit(2)
        if src.width * src.height > 4_200_000:
            src.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            photo = cv.cvtColor(np.asarray(ImageOps.exif_transpose(src).convert("RGB")), cv.COLOR_RGB2BGR)
        else:
            photo = cv.imdecode(np.frombuffer(raw, np.uint8), cv.IMREAD_COLOR)
    if photo is None or photo.shape[0]*photo.shape[1] > 4200000:
        sys.exit(2)
    removed = False
    if sys.argv[1] == "1":
        try:
            photo = process(photo, Path(__file__).parent)
            removed = True
        except ValueError:
            pass
    if sys.argv[2] == "1":
        photo = enhance(photo)
    elif not removed:
        sys.exit(2)
    ok, data = cv.imencode(".png", photo, [cv.IMWRITE_PNG_COMPRESSION, 2])
    if not ok:
        sys.exit(2)
    sys.stdout.buffer.write(bytes([removed]) + data.tobytes())
