"""All edit markers use 30fps output frames. The end is the first clean frame."""
import cv2
import numpy as np


def measure(path, cuts):
    cap=cv2.VideoCapture(str(path))
    rate=cap.get(cv2.CAP_PROP_FPS)
    if not cap.isOpened() or not rate:
        raise ValueError("Reference video is unreadable")
    prev=None
    changes=[]
    while True:
        ok,im=cap.read()
        if not ok:
            break
        im=cv2.resize(im,(128,72),interpolation=cv2.INTER_AREA)
        changes.append(0 if prev is None else float(cv2.absdiff(prev,im).mean()))
        prev=im
    cap.release()
    if len(changes)<2:
        raise ValueError("Missing reference frames")
    values=np.array(changes)
    events=[]
    for sec in cuts:
        k=round(sec*rate)
        if not 0<k<len(values):
            continue
        radius=max(2,round(rate*.65))
        local=values[max(0,k-radius):k+radius]
        threshold=max(5,float(np.median(local))*1.6,values[k]*.11)
        left=right=k
        while left>1 and values[left-1]>=threshold and k-left<radius:
            left-=1
        while right+1<len(values) and values[right+1]>=threshold and right-k<radius:
            right+=1
        start,end=round(left*30/rate),round((right+1)*30/rate)
        if events and start<=events[-1]["end"]:
            events[-1]["end"]=max(events[-1]["end"],end)
        elif end>start:
            events.append(dict(start=start,end=end))
    return events


def boundaries(events,period,total):
    if period<1:
        raise ValueError("Invalid reference duration")
    result=[]
    last=0
    for base in range(0,total,period):
        for event in events:
            a,b=event["start"],event["end"]
            if not (isinstance(a,int) and isinstance(b,int) and 0<=a<b<=period):
                raise ValueError("Bad reference timing range")
            if base+b>=total:
                break
            if base+a<last:
                raise ValueError("Overlapping transitions: use separate overlay layers")
            result.append(dict(event,start=base+a,end=base+b))
            last=base+b
    return result


def settings(event,masks,stepped):
    n=event["end"]-event["start"]
    shape=event.get("shape","diagonal" if masks else "dissolve")
    if shape=="flash-cutout" and n<3:raise ValueError("Use at least three frames for a flash-cutout")
    if n<3 or shape=="cut":
        return dict(fx="",bounce=0)
    mask=dict(event.get("mask",{}),shape=shape,frames=n)
    return dict(fx="M",mask=mask,bounce=event.get("bounce",0 if stepped or shape=="flash-cutout" else .035),
                bounce_before=event.get("before",max(2,round(n*.4))),
                bounce_after=event.get("after",max(3,round(n*.65))))
