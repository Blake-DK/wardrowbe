# Wardrowbe try-on nodes for ComfyUI_CatVTON_Wrapper: copy into its py/ folder beside
# xpu_automask.py. The workflow in backend/app/data/catvton_workflow.json uses them.
# - WardrowbePersonCrop: the person cut out of the photo at 3:4, so they fill CatVTON's frame.
# - WardrowbeAutoMask: CatVTON's mask with a DensePose stand-in drawn from MediaPipe pose
#   (torso, arms, thighs, legs, hands, feet), so trousers can replace shorts and sleeves can
#   cover bare arms. Without it the mask only covers the clothes already in the photo.
# - WardrowbeGarmentPrep: a shop photo of a model wearing the garment is cut down to the
#   garment on the app's photo backdrop; very dark garments are brightened.
# - WardrowbeColourMatch: a brightened garment's real colour put back after the render; its
#   second output is the rendered garment alone, for jackets pasted over a top.
# - WardrowbeOutfitBoard: top above bottom on one 3:4 board (not used by the app's workflow).
# - WardrowbePasteBack: only the masked area comes from the render; face, hands, hair and
#   background stay exactly as in the person photo (CatVTON redraws the whole frame).
import cv2
import numpy as np
import torch
from PIL import Image

from .catvton.cloth_masker import ATR_MAPPING, LIP_MAPPING, AutoMasker
from .xpu_automask import _models, part

# DensePose-style ids, as in cloth_masker.DENSE_INDEX_MAP.
TORSO, R_HAND, L_HAND, R_FOOT, L_FOOT = 1, 3, 4, 5, 6
R_THIGH, L_THIGH, R_LEG, L_LEG = 7, 8, 11, 12
L_BIG_ARM, R_BIG_ARM, L_FOREARM, R_FOREARM = 15, 16, 19, 20
# MediaPipe pose ids.
L_SH, R_SH, L_EL, R_EL, L_WR, R_WR = 11, 12, 13, 14, 15, 16
L_HIP, R_HIP, L_KN, R_KN, L_AN, R_AN = 23, 24, 25, 26, 27, 28
L_HEEL, R_HEEL, L_TOE, R_TOE = 29, 30, 31, 32
HAND_POINTS = {L_HAND: (L_EL, L_WR, 17, 19, 21), R_HAND: (R_EL, R_WR, 18, 20, 22)}


def _rgb(image):
    return (image[0].cpu().numpy() * 255).astype(np.uint8)


def _tensor(rgb):
    return torch.from_numpy(rgb.astype(np.float32) / 255.0).unsqueeze(0)


def pose_map(rgb):
    """A DensePose-like uint8 map from MediaPipe pose: limbs as thick segments, the torso as
    the shoulder-hip quad, hands and feet as small hulls. 0 where nothing was found."""
    import mediapipe as mp

    h, w = rgb.shape[:2]
    out = np.zeros((h, w), np.uint8)
    res = _models()["pose"].detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
    if not res.pose_landmarks:
        return out
    lm = res.pose_landmarks[0]
    p = lambda i: np.array([lm[i].x * w, lm[i].y * h])
    seen = lambda *ids: all(lm[i].visibility > 0.3 for i in ids)
    shoulder = np.linalg.norm(p(L_SH) - p(R_SH))
    hip = np.linalg.norm(p(L_HIP) - p(R_HIP))

    def limb(a, b, width, label):
        if seen(a, b):
            cv2.line(out, tuple(p(a).astype(int)), tuple(p(b).astype(int)), label, max(int(width), 3))

    if seen(L_SH, R_SH, L_HIP, R_HIP):
        cv2.fillConvexPoly(out, np.array([p(L_SH), p(R_SH), p(R_HIP), p(L_HIP)]).astype(np.int32), TORSO)
    # The legs as one block from the hips to the ankles, gap included: with the background
    # showing between the legs the model keeps their bare outline and draws shorts.
    if seen(L_HIP, R_HIP, L_AN, R_AN):
        span = np.array([p(L_HIP), p(R_HIP), p(R_KN), p(R_AN), p(L_AN), p(L_KN)])
        cv2.fillPoly(out, [cv2.convexHull(span.astype(np.int32))], L_LEG)
    limb(L_HIP, L_KN, hip * 0.75, L_THIGH)
    limb(R_HIP, R_KN, hip * 0.75, R_THIGH)
    limb(L_KN, L_AN, hip * 0.5, L_LEG)
    limb(R_KN, R_AN, hip * 0.5, R_LEG)
    limb(L_SH, L_EL, shoulder * 0.3, L_BIG_ARM)
    limb(R_SH, R_EL, shoulder * 0.3, R_BIG_ARM)
    limb(L_EL, L_WR, shoulder * 0.25, L_FOREARM)
    limb(R_EL, R_WR, shoulder * 0.25, R_FOREARM)
    for label, (elbow, wrist, *fingers) in HAND_POINTS.items():
        if not seen(wrist):
            continue
        forearm = p(wrist) - p(elbow)
        pts = np.array([p(wrist), p(wrist) + forearm * 0.45] + [p(f) for f in fingers]).astype(np.int32)
        one = np.zeros((h, w), np.uint8)
        cv2.fillConvexPoly(one, cv2.convexHull(pts), 1)
        r = int(0.12 * max(np.linalg.norm(forearm), 1.0)) | 1
        out[cv2.dilate(one, np.ones((r, r), np.uint8)) > 0] = label
    # Feet are kept as they are, from the ankle down and only just grown: a bigger area keeps
    # the shins bare, a smaller one leaves a strip of skin inside drawn shoes.
    for label, ids in ((L_FOOT, (L_AN, L_HEEL, L_TOE)), (R_FOOT, (R_AN, R_HEEL, R_TOE))):
        if seen(*ids):
            one = np.zeros((h, w), np.uint8)
            cv2.fillConvexPoly(one, cv2.convexHull(np.array([p(i) for i in ids]).astype(np.int32)), 1)
            r = int(hip * 0.06) | 1
            out[cv2.dilate(one, np.ones((r, r), np.uint8)) > 0] = label
    return out


class WardrowbeAutoMask:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"image": ("IMAGE",),
                             "cloth_type": (["upper", "lower", "overall"],),
                             "arms": (["repaint", "keep"],)}}

    RETURN_TYPES = ("MASK",)
    FUNCTION = "run"
    CATEGORY = "Wardrowbe"

    def run(self, image, cloth_type, arms="repaint"):
        rgb = _rgb(image)
        pil = Image.fromarray(rgb)
        m = _models()
        with torch.no_grad():
            lip_m, atr_m = m["lip"](pil), m["atr"](pil)
        dense = Image.fromarray(pose_map(rgb))
        mask = np.array(AutoMasker.cloth_agnostic_mask(dense, lip_m, atr_m, part=cloth_type)) > 0
        if cloth_type != "upper":
            # Close the gaps between and around the legs: bare skin showing through them tells
            # the model the legs are bare, and it draws shorts whatever the garment.
            u8 = mask.astype(np.uint8)
            k = max(pil.width, pil.height) // 25 | 1
            u8 = cv2.morphologyEx(u8, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
            cs, _ = cv2.findContours(u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            cv2.drawContours(u8, cs, -1, 1, cv2.FILLED)
            mask = u8 > 0
        if arms == "keep":
            arm = part(lip_m, ["Left-arm", "Right-arm"], LIP_MAPPING) | part(atr_m, ["Left-arm", "Right-arm"], ATR_MAPPING)
            k = max(pil.width, pil.height) // 250 | 1
            mask &= ~(cv2.erode(arm.astype(np.uint8), np.ones((k, k), np.uint8)) > 0)
        return (torch.from_numpy(mask.astype(np.float32)).unsqueeze(0),)


GARMENT_LABELS = {
    "upper": (["Upper-clothes", "Coat", "Dress", "Jumpsuits"], ["Upper-clothes", "Dress"]),
    "lower": (["Pants", "Skirt", "Dress", "Jumpsuits"], ["Pants", "Skirt", "Dress"]),
    "overall": (["Upper-clothes", "Coat", "Pants", "Skirt", "Dress", "Jumpsuits"],
                ["Upper-clothes", "Pants", "Skirt", "Dress"]),
}
PERSON_LABELS = (["Face", "Left-arm", "Right-arm", "Left-leg", "Right-leg"],
                 ["Face", "Left-arm", "Right-arm", "Left-leg", "Right-leg"])
WORN_MIN_SHARE = 0.01  # skin over 1% of the photo: someone is wearing it


BACKDROP = (229, 226, 221)  # the app's photo backdrop: CatVTON reads garments on it well
DARK_L = 70  # garments darker than this (Lab L, 0-255) lose their detail and get made up
BRIGHTEN = 0.6  # gamma for dark garments; the colour is matched back after the render


def _board(rgb, background=255, ratio=0.75):
    """Pad to 3:4, centred."""
    h, w = rgb.shape[:2]
    if w / h > ratio:
        H, W = int(round(w / ratio)), w
    else:
        H, W = h, int(round(h * ratio))
    out = np.full((H, W, 3), background, np.uint8)
    y, x = (H - h) // 2, (W - w) // 2
    out[y:y + h, x:x + w] = rgb
    return out


def garment_mask(rgb, cloth_type):
    """(mask of the garment, mask of an inner top to paint over or None). A worn photo is
    parsed for the garment's clothes labels; a product photo is everything that differs
    from the colour at its edges."""
    pil = Image.fromarray(rgb)
    m = _models()
    with torch.no_grad():
        lip_m, atr_m = m["lip"](pil), m["atr"](pil)
    person = part(lip_m, PERSON_LABELS[0], LIP_MAPPING) | part(atr_m, PERSON_LABELS[1], ATR_MAPPING)
    k = max(rgb.shape[:2]) // 200 | 1
    if person.mean() >= WORN_MIN_SHARE:
        coat = part(lip_m, ["Coat"], LIP_MAPPING)
        top = part(lip_m, ["Upper-clothes"], LIP_MAPPING)
        if cloth_type == "upper" and coat.sum() > top.sum():
            # A jacket worn open over a top: the top is painted over in the jacket's colour,
            # or the render mixes the two.
            both = cv2.morphologyEx((coat | top).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((k * 3, k * 3), np.uint8)) > 0
            return both, both & ~coat
        lip_names, atr_names = GARMENT_LABELS[cloth_type]
        keep = part(lip_m, lip_names, LIP_MAPPING) | part(atr_m, atr_names, ATR_MAPPING)
        if keep.mean() >= 0.02:
            return cv2.morphologyEx(keep.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((k * 3, k * 3), np.uint8)) > 0, None
    edge = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]]).astype(np.float32)
    far = np.linalg.norm(rgb.astype(np.float32) - np.median(edge, 0), axis=-1) > 30
    return cv2.morphologyEx(far.astype(np.uint8), cv2.MORPH_OPEN, np.ones((k, k), np.uint8)) > 0, None


def _lightness(rgb, mask):
    return float(cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)[..., 0][mask].mean()) if mask.any() else 255.0


def prep_garment(rgb, cloth_type):
    """The garment alone on the backdrop, cropped to 3:4; brightened when it is very dark."""
    keep, inner = garment_mask(rgb, cloth_type)
    if keep.mean() < 0.02:
        return rgb  # nothing recognised as this garment: better the whole photo than nothing
    img = rgb.astype(np.float32)
    if inner is not None:
        img[inner] = np.median(rgb[keep & ~inner], axis=0)
    if _lightness(rgb, keep) < DARK_L:
        img = 255 * (img / 255) ** BRIGHTEN
    # A hard, slightly eroded edge: a soft one blends the garment with the light backdrop
    # into a pale rim, which the render draws as piping.
    k = max(rgb.shape[:2]) // 300 | 1
    a = cv2.erode(keep.astype(np.uint8), np.ones((k, k), np.uint8)).astype(np.float32)[..., None]
    out = (img * a + np.array(BACKDROP, np.float32) * (1 - a)).clip(0, 255).astype(np.uint8)
    ys, xs = np.where(keep)
    pad = max(rgb.shape[:2]) // 30
    y0, y1 = max(ys.min() - pad, 0), min(ys.max() + pad, rgb.shape[0])
    x0, x1 = max(xs.min() - pad, 0), min(xs.max() + pad, rgb.shape[1])
    return _board(out[y0:y1, x0:x1], background=BACKDROP)


RENDER_LABELS = {"upper": ["Coat", "Upper-clothes", "Dress"], "lower": ["Pants", "Skirt"],
                 "overall": ["Coat", "Upper-clothes", "Dress", "Pants", "Skirt"]}


def rendered_garment(out, inside, cloth_type):
    """Pixels of the rendered garment: the biggest clothes label inside the mask, cut down to
    the pixels near its own colour (a top showing under an open jacket or a pale rim is not
    part of it)."""
    m = _models()
    with torch.no_grad():
        lip_m = m["lip"](Image.fromarray(out))
    regions = [part(lip_m, [n], LIP_MAPPING) & inside for n in RENDER_LABELS[cloth_type]]
    region = max(regions, key=lambda r: r.sum())
    lab = cv2.cvtColor(out, cv2.COLOR_RGB2LAB).astype(np.float32)
    if region.sum() < 500:
        return region, lab
    med = np.median(lab[region], 0)
    near = (np.abs(lab[..., 0] - med[0]) < 40) & (np.linalg.norm(lab[..., 1:] - med[1:], axis=-1) < 18)
    k = max(out.shape[:2]) // 150 | 1
    region = cv2.morphologyEx((region & near).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    region = cv2.morphologyEx(region, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)) > 0
    return region & inside, lab


class WardrowbeColourMatch:
    """The rendered garment, and its colour put back (Lab mean and spread) when it was
    brightened for the render. The mask out is the garment alone, for layers worn over
    something (a jacket): pasting back only the jacket keeps the top under it."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"render": ("IMAGE",), "garment": ("IMAGE",), "mask": ("MASK",),
                             "cloth_type": (["upper", "lower", "overall"],)}}

    RETURN_TYPES = ("IMAGE", "MASK")
    FUNCTION = "run"
    CATEGORY = "Wardrowbe"

    def run(self, render, garment, mask, cloth_type):
        src = _rgb(garment)
        keep, inner = garment_mask(src, cloth_type)
        if inner is not None:
            keep = keep & ~inner
        out = _rgb(render)
        inside = mask[0].cpu().numpy() > 0.5
        region, lab = rendered_garment(out, inside, cloth_type)
        if region.sum() < 500:
            return (render, mask)
        if _lightness(src, keep) < DARK_L:
            s_lab = cv2.cvtColor(src, cv2.COLOR_RGB2LAB).astype(np.float32)[keep]
            r_lab = lab[region]
            fixed = (lab - r_lab.mean(0)) / (r_lab.std(0) + 1e-3) * s_lab.std(0) + s_lab.mean(0)
            fixed = cv2.cvtColor(fixed.clip(0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB).astype(np.float32)
            a = cv2.GaussianBlur(region.astype(np.float32), (5, 5), 0)[..., None]
            out = (fixed * a + out.astype(np.float32) * (1 - a)).clip(0, 255).astype(np.uint8)
        return (_tensor(out), torch.from_numpy(region.astype(np.float32)).unsqueeze(0))


class WardrowbeGarmentPrep:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"garment": ("IMAGE",), "cloth_type": (["upper", "lower", "overall"],)}}

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "run"
    CATEGORY = "Wardrowbe"

    def run(self, garment, cloth_type):
        return (_tensor(prep_garment(_rgb(garment), cloth_type)),)


def _fit(rgb, w, h):
    s = min(w / rgb.shape[1], h / rgb.shape[0])
    return cv2.resize(rgb, (max(int(rgb.shape[1] * s), 1), max(int(rgb.shape[0] * s), 1)), interpolation=cv2.INTER_AREA)


class WardrowbeOutfitBoard:
    """Top over bottom on one 768x1024 white board, as a whole outfit is shown in shop photos."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"top": ("IMAGE",), "bottom": ("IMAGE",)}}

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "run"
    CATEGORY = "Wardrowbe"

    def run(self, top, bottom):
        W, H = 768, 1024
        board = np.full((H, W, 3), 255, np.uint8)
        t = _fit(_rgb(top), W, int(H * 0.45))
        b = _fit(_rgb(bottom), W, int(H * 0.55))
        board[0:t.shape[0], (W - t.shape[1]) // 2:(W - t.shape[1]) // 2 + t.shape[1]] = t
        y = H - b.shape[0]
        board[y:y + b.shape[0], (W - b.shape[1]) // 2:(W - b.shape[1]) // 2 + b.shape[1]] = b
        return (_tensor(board),)


def person_box(rgb, margin=0.08):
    """x0,y0,x1,y1 around the person (pose landmarks), grown by `margin` and widened or
    heightened to 3:4 inside the photo; the whole photo when nobody is found."""
    import mediapipe as mp

    h, w = rgb.shape[:2]
    res = _models()["pose"].detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
    if not res.pose_landmarks:
        return 0, 0, w, h
    pts = np.array([(l.x * w, l.y * h) for l in res.pose_landmarks[0] if l.visibility > 0.3])
    x0, y0 = pts.min(0)
    x1, y1 = pts.max(0)
    bh = y1 - y0
    # Landmarks stop at the eyes and the toes: leave room for the head and the feet.
    y0, y1 = y0 - bh * 0.12 - bh * margin, y1 + bh * margin
    x0, x1 = x0 - bh * margin, x1 + bh * margin
    cx, cy, bh, bw = (x0 + x1) / 2, (y0 + y1) / 2, y1 - y0, x1 - x0
    if bw / bh > 0.75:
        bh = bw / 0.75
    else:
        bw = bh * 0.75
    bw, bh = min(bw, w), min(bh, h)
    # A 3:4 size in steps of 24x32, which the mask's quarter-size steps divide evenly.
    step = max(int(min(bw / 24, bh / 32)), 1)
    bw, bh = step * 24, step * 32
    x0 = int(np.clip(cx - bw / 2, 0, w - bw))
    y0 = int(np.clip(cy - bh / 2, 0, h - bh))
    return x0, y0, int(x0 + bw), int(y0 + bh)


class WardrowbePersonCrop:
    """The person cut out of a wide photo at 3:4, so they fill CatVTON's 768x1024 frame."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"image": ("IMAGE",)}}

    RETURN_TYPES = ("IMAGE", "STRING")
    FUNCTION = "run"
    CATEGORY = "Wardrowbe"

    def run(self, image):
        rgb = _rgb(image)
        x0, y0, x1, y1 = person_box(rgb)
        return (_tensor(rgb[y0:y1, x0:x1]), f"{x0},{y0},{x1},{y1}")


class WardrowbePasteBack:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"original": ("IMAGE",), "render": ("IMAGE",), "mask": ("MASK",),
                             "grow": ("INT", {"default": 12, "min": 0, "max": 64}),
                             "feather": ("INT", {"default": 15, "min": 1, "max": 101})},
                "optional": {"box": ("STRING", {"default": ""})}}

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "run"
    CATEGORY = "Wardrowbe"

    def run(self, original, render, mask, grow=12, feather=15, box=""):
        full = original[0].cpu().numpy()
        x0, y0, x1, y1 = (int(v) for v in box.split(",")) if box else (0, 0, full.shape[1], full.shape[0])
        o = full[y0:y1, x0:x1]
        r = render[0].cpu().numpy()
        if r.shape[:2] != o.shape[:2]:
            r = cv2.resize(r, (o.shape[1], o.shape[0]), interpolation=cv2.INTER_CUBIC)
        m = mask[0].cpu().numpy().astype(np.float32)
        if m.shape != o.shape[:2]:
            m = cv2.resize(m, (o.shape[1], o.shape[0]), interpolation=cv2.INTER_NEAREST)
        if grow:
            m = cv2.dilate(m, np.ones((grow | 1, grow | 1), np.uint8))
        f = feather | 1
        m = cv2.GaussianBlur(m, (f, f), 0)[..., None]
        out = full.copy()
        out[y0:y1, x0:x1] = o * (1 - m) + r * m
        return (torch.from_numpy(out.astype(np.float32)).unsqueeze(0),)


NODE_CLASS_MAPPINGS = {
    "WardrowbeAutoMask": WardrowbeAutoMask,
    "WardrowbeGarmentPrep": WardrowbeGarmentPrep,
    "WardrowbeOutfitBoard": WardrowbeOutfitBoard,
    "WardrowbePasteBack": WardrowbePasteBack,
    "WardrowbePersonCrop": WardrowbePersonCrop,
    "WardrowbeColourMatch": WardrowbeColourMatch,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "WardrowbeAutoMask": "Wardrowbe AutoMask (SCHP + pose)",
    "WardrowbeGarmentPrep": "Wardrowbe garment prep",
    "WardrowbeOutfitBoard": "Wardrowbe outfit board",
    "WardrowbePasteBack": "Wardrowbe paste back",
    "WardrowbePersonCrop": "Wardrowbe person crop",
    "WardrowbeColourMatch": "Wardrowbe colour match",
}
