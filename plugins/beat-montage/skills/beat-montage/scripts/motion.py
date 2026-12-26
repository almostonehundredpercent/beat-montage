"""Frame-based animation and two-source reveal mattes. No changes to audio time."""
import cv2
import numpy as np

CURVES = ("linear", "in", "out", "in-out")
SHAPES = ("diagonal", "iris", "strip", "vertical", "luma", "polygon")


def ease(t, curve="in-out"):
    t = min(1., max(0., float(t)))
    if curve == "linear":
        return t
    if curve == "in":
        return t ** 3
    if curve == "out":
        return 1 - (1 - t) ** 3
    if curve == "in-out":
        return t * t * (3 - 2 * t)
    raise ValueError(f"Unknown easing {curve}")


def lead(shot):
    if shot.get("fx") == "M":
        return shot.get("mask", {}).get("frames", 10)
    return {"D": 10, "E": 21, "S": 5, "O": 5}.get(shot.get("fx"), 0)


def validate(shots):
    for i, shot in enumerate(shots):
        if not 0 <= shot.get("bounce",0) <= .12:
            raise ValueError("bounce must be 0 to 0.12")
        if shot.get("fx") != "M":
            continue
        mask = shot.get("mask", {})
        duration = lead(shot)
        if i == len(shots)-1 or type(duration) is not int or not 3 <= duration <= min(90, shot["frames"]):
            raise ValueError(f"Mask on shot {i} needs a following shot and 3–90 available frames")
        if i and shots[i-1]["fx"] == "B" and shot["frames"] - duration < 15:
            raise ValueError(f"Mask overlaps the preceding card on shot {i}")
        shape = mask.get("shape", "diagonal")
        if shape not in (*SHAPES, 'flash-cutout', 'cutout', 'dissolve', 'card') or not 0 <= mask.get('outline',3) <= 24 or not 0 <= mask.get("feather", 3) <= 80:
            raise ValueError(f"Invalid mask shape or feather on shot {i}")
        ease(0, mask.get("ease", "in-out"))
        if shape == "flash-cutout" and (not 0 <= mask.get("glow", 0.65) <= 2 or not 0 < mask.get("radius", 12) <= 60):
            raise ValueError("Check flash-cutout glow (0–2) and radius (0–60]")
        if shape in ("polygon","cutout","flash-cutout"):
            keys = mask.get("keys", [])
            times = [k["t"] for k in keys]
            pts = np.asarray([k["points"] for k in keys], dtype=np.float32)
            if (len(keys)<2 or times[0]!=0 or times[-1]!=1 or
                    not np.all(np.diff(times)>0) or pts.ndim!=3 or pts.shape[1]<3
                    or pts.shape[2]!=2 or not np.isfinite(pts).all()):
                raise ValueError("Polygon needs matching vertices at sorted times from 0 to 1")


def reveal(a, b, t, mask):
    if mask.get("shape") == "flash-cutout":
        # All handle frames, including both endpoints, are silhouettes.
        # The next clean frame comes from compose() at offset lead(shot).
        h,w = a.shape[:2]
        matte = {k:mask[k] for k in ("keys","feather") if k in mask}
        matte.update(shape="polygon",ease="linear")
        u = min(1-1e-8,max(1e-8,t))
        alpha = reveal(np.zeros_like(a),np.full_like(a,255),u,matte)[:,:,0].astype(np.float32)/255
        soft = cv2.GaussianBlur(alpha,(0,0),mask.get("radius",12)*w/540)
        weight = np.clip(alpha+soft*mask.get("glow",.65),0,1)
        return cv2.blendLinear(a,np.full_like(a,255),1-weight,weight)
    if t <= 0:
        return a.copy()
    if t >= 1:
        return b.copy()
    if "progress" in mask:
        keys=mask["progress"]
        t=float(np.interp(t,[x[0] for x in keys],[x[1] for x in keys]))
    p = ease(t, mask.get("ease", "in-out"))
    h, w = a.shape[:2]
    shape = mask.get("shape", "diagonal")
    feather = mask.get("feather", 3) * w / 540
    reverse = mask.get("reverse", False)
    if shape == "dissolve":
        return cv2.addWeighted(a,1-p,b,p,0)
    if shape == "card":
        out=a.copy()
        width,height=max(1,round(w*p)),max(1,round(h*p))
        x,y=(w-width)//2,(h-height)//2
        out[y:y+height,x:x+width]=cv2.resize(b,(width,height))
        return out
    if shape == "cutout":
        return cutout(a,b,t,mask)
    if shape == "polygon":
        keys = mask["keys"]
        for u, v in zip(keys, keys[1:]):
            if p <= v["t"]:
                q = (p-u["t"])/(v["t"]-u["t"])
                pts = (1-q)*np.array(u["points"]) + q*np.array(v["points"])
                break
        alpha = np.zeros((h,w), np.uint8)
        cv2.fillPoly(alpha, [np.rint(pts*[w,h]).astype(np.int32)], 255, cv2.LINE_AA)
        alpha = alpha.astype(np.float32)/255
        if feather:
            alpha = cv2.GaussianBlur(alpha, (0,0), feather/2)
        if reverse:
            alpha = 1-alpha
    else:
        y,x = np.ogrid[:h,:w]
        x = x.astype(np.float32)
        y = y.astype(np.float32)
        if shape == "luma":
            field = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.float32)
            field = (255-cv2.GaussianBlur(field,(0,0),2))*(w/255)
            span = w
        elif shape == "iris":
            field = np.hypot(x-w/2,y-h/2)
            span = np.hypot(w,h)/2
        elif shape == "strip":
            field, span = np.abs(y-h/2), h/2
        elif shape == "vertical":
            field, span = np.abs(x-w/2), w/2
        elif shape == "diagonal":
            field, span = x + .35*y, w + .35*h
        else:
            raise ValueError(shape)
        if reverse:
            field = span-field
        width = max(1., feather)
        alpha = np.clip((p*(span+width)-field)/width,0,1).astype(np.float32)
    weight = np.broadcast_to(alpha,(h,w)).copy()
    return cv2.blendLinear(a,b,1-weight,weight)


def animate_caption(data, index, length):
    """Transform glass and rim about their own centers, never across the seam."""
    if length < 4:
        return data
    enter = 1-ease(index/min(5,length//2),"out")
    leave = ease(1-(length-index-1)/min(4,length//2),"in")
    scale = 1-.13*enter-.08*leave
    matrix = cv2.getRotationMatrix2D((270,120),0,scale)
    matrix[1,2] += 12*enter-8*leave
    layers = np.frombuffer(data,np.uint8).reshape(2,240,540,4)
    return b"".join(cv2.warpAffine(layer,matrix,(540,240)).tobytes() for layer in layers)


def bounce_scale(frame, strength=.035):
    """Frame 0 is the first incoming frame. Cubic legs have zero end velocity."""
    knots = [(-6,0),(-3,.43),(-1,.18),(1,1),(5,0),(7,.18),(10,0)]
    for (a,x),(b,y) in zip(knots,knots[1:]):
        if a <= frame <= b:
            return 1 + strength*(x+(y-x)*ease((frame-a)/(b-a)))
    return 1.


def bounce(image, frame, strength=.035):
    z = bounce_scale(frame, strength)
    if z == 1:
        return image
    h,w = image.shape[:2]
    transform = cv2.getRotationMatrix2D(((w-1)/2,(h-1)/2),0,z)
    return cv2.warpAffine(image, transform, (w,h), borderMode=cv2.BORDER_REPLICATE)


def cutout(a,b,t,mask):
    """Introduce the incoming subject first, then reveal the moving plate beneath."""
    h,w = a.shape[:2]
    matte = dict(mask,shape="polygon",ease="linear",reverse=False)
    alpha = reveal(np.zeros_like(a),np.full_like(a,255),t,matte)[:,:,0].copy()
    arrive = ease(t/.42,"out")
    settle = ease((t-.42)/.34)
    z = .91 + .115*arrive - .025*settle
    transform = cv2.getRotationMatrix2D((w/2,h*.55),0,z)
    transform[1,2] += h*.085*(1-arrive)
    subject = cv2.warpAffine(b,transform,(w,h),borderMode=cv2.BORDER_REPLICATE)
    alpha = cv2.warpAffine(alpha,transform,(w,h))
    plate = reveal(a,b,(t-.46)/.5,dict(shape="diagonal",reverse=mask.get("reverse",False),feather=12))
    radius = round(mask.get("outline",3)*w/540)
    if radius:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(radius*2+1,)*2)
        edge = cv2.dilate(alpha,kernel).astype(np.float32)/255
        edge *= ease(t/.16,"out")*(1-ease((t-.48)/.28))
        plate = cv2.blendLinear(plate,np.full_like(plate,250),1-edge,edge)
    weight = alpha.astype(np.float32)*(ease(t/.16,"out")/255)
    return cv2.blendLinear(plate,subject,1-weight,weight)
