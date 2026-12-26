"""Local type families and masked title animation for custom montage renderers."""
from pathlib import Path
import os

import cv2 as cv
import numpy as np


FAMILIES = {
 'condensed': 'impact HATTEN AGENCYB GILLUBCD FRADMCN ARIALNB',
 'display': 'ariblk BERNHC BRITANIC BAUHS93 BROADW COOPBL STENCIL',
 'geometric': 'GOTHICB GOTHICBI bahnschrift arialbd arialbi FRADM FRADMIT',
 'serif': 'BOD_CB BOD_B BOD_BI BOD_BLAR BELLB ELEPHNT ELEPHNTI CASTELAR',
 'slab': 'ROCKB ROCKEB ROCKBI LBRITED',
 'script': 'RAGE BRUSHSCI FREESCPT PRISTINA HARLOWSI VIVALDII FORTE FRSCRIPT'
}
def fonts(directory=None):
    folder=Path(directory or Path(os.getenv('WINDIR','C:/Windows'))/'Fonts')
    paths={p.stem.lower():p for p in folder.glob('*') if p.suffix.lower() in ('.ttf','.otf')}
    return {group:[paths[x.lower()] for x in names.split() if x.lower() in paths] for group,names in FAMILIES.items()}

def foreground(frame,clean,matte):
    alpha=np.ascontiguousarray(np.clip(matte,0,1),dtype=np.float32)
    return cv.blendLinear(clean,frame,alpha,1-alpha)

def polygon(shape,vertices,base=(320,180),softness=2):
    h,w=shape[:2]
    points=np.rint(np.asarray(vertices)*[w/base[0],h/base[1]]).astype(np.int32)
    m=np.zeros((h,w),np.uint8)
    cv.fillPoly(m,[points],255,cv.LINE_AA)
    return cv.GaussianBlur(m.astype(np.float32)/255,(0,0),softness) if softness else m.astype(np.float32)/255

def animate(art,age,duration,kind="rise"):
    # Return cropped sprite and anchor offsets. Leave a readable hold.
    if duration<4:return art,0,0
    h,w=art.shape[:2]
    f=min(8,max(2,int(duration*.43)))
    p=min(1,(age+.65)/f)
    if p>=1:return art,0,0
    e=1-(1-p)**3
    if kind in ("rise","slide","drift"):
        return art,round((1-e)*w*{"slide":-.28,"drift":.26}.get(kind,0)),round((1-e)*h*.49) if kind=="rise" else 0
    a=art.copy()
    if kind in ("write","lift"):
        coords=np.linspace(0,1,w) if kind=="write" else np.linspace(1,0,h)[:,None]
        a[:,:,3]=(a[:,:,3]*np.clip((.36+.76*(p*p*(3-2*p))-coords)*10,0,1)).astype(np.uint8)
    elif kind=="track":
        # Inverse map opens tracking left to right, without cutting glyphs.
        grid=np.linspace(0,1,w,dtype=np.float32)
        phase=np.clip((p*1.38-grid*.38),0,1)
        y=np.arange(h,dtype=np.float32)[:,None]-h*.33*(1-phase)**3
        x=np.broadcast_to((grid-.5)*w*(.90+.10*e)+w*.5,(h,w)).copy()
        a=cv.remap(a,x,y,cv.INTER_LINEAR)
    elif kind=="focus":
        a=cv.GaussianBlur(a,(0,0),max(.1,6*(1-e)))
    else:raise ValueError(kind)
    return a,0,0

def glass(frame,mask,tint=(255,234,145),finish="crystal"):
    # Refract only the background inside glyphs. Restore subjects after compositing.
    x,y,w,h=cv.boundingRect(mask)
    if not w or not h:return
    x1=max(0,x-16);y1=max(0,y-16)
    area=np.s_[y1:y+h+16,x1:x+w+16]
    a=frame[area];m=mask[area].astype(np.float32)/255
    soft=cv.GaussianBlur(m,(0,0),4)
    dx=cv.Sobel(soft,cv.CV_32F,1,0);dy=cv.Sobel(soft,cv.CV_32F,0,1)
    yy,xx=np.indices(m.shape,dtype=np.float32)
    frost,opacity,shift={"crystal":(2,.30,9),"frost":(8,.44,5),"outline":(1,.10,3),"prism":(3,.33,12)}[finish]
    base=cv.GaussianBlur(a,(0,0),frost)
    refr=cv.remap(base,xx+shift*dx+4,yy+shift*dy+3,cv.INTER_LINEAR,borderMode=cv.BORDER_REFLECT)
    if finish=="prism":
        refr[:,:,0]=np.roll(refr[:,:,0],4,axis=1)
    color=np.full_like(a,tint)
    inside=cv.addWeighted(refr,1-opacity,color,opacity,4)
    edge=cv.morphologyEx(m,cv.MORPH_GRADIENT,np.ones((5,5),np.uint8))
    shade=np.clip(cv.GaussianBlur(np.roll(m,(6,4),(0,1)),(0,0),5)-m,0,1)
    layer=cv.blendLinear(a,inside,1-m,m)
    highlight=np.clip(.72*dx+.96*dy,0,1)*m
    dark=np.clip(-.7*dx-.95*dy,0,1)*m
    weight=np.clip(.5*shade+.8*dark+.25*edge,0,1)
    layer=cv.blendLinear(layer,np.full_like(a,(42,22,27)),1-weight,weight)
    white=np.clip(highlight+.58*edge,0,1)
    a[:]=cv.blendLinear(layer,np.full_like(a,255),1-white,white)
