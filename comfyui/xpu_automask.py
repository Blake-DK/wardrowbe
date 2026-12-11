# XPU test node: CatVTON's cloth-agnostic mask without detectron2.
# - Body parsing: SCHP (LIP + ATR) on the XPU, as in CatVTON.
# - DensePose stand-in: MediaPipe pose (CPU) finds the hands; they are drawn into a
#   DensePose-style map as "hands", so CatVTON's own rule (hands & arm skin) protects them.
# - arms="keep": bare arm skin is never repainted. Use it for sleeveless/strappy garments;
#   "repaint" lets sleeves be drawn over the arms.
import os
import cv2
import numpy as np
import torch
from PIL import Image
import folder_paths
from .catvton.cloth_masker import AutoMasker, LIP_MAPPING, ATR_MAPPING
from .catvton.SCHP import SCHP

_M = {}
DENSE_RIGHT_HAND, DENSE_LEFT_HAND = 3, 4
# MediaPipe pose ids: elbow, wrist, pinky, index, thumb
HANDS = {DENSE_LEFT_HAND: (13, 15, 17, 19, 21), DENSE_RIGHT_HAND: (14, 16, 18, 20, 22)}


def _models():
    if not _M:
        d = os.path.join(folder_paths.models_dir, "CatVTON")
        dev = "xpu" if hasattr(torch, "xpu") and torch.xpu.is_available() else "cpu"
        _M["lip"] = SCHP(os.path.join(d, "SCHP", "exp-schp-201908261155-lip.pth"), dev)
        _M["atr"] = SCHP(os.path.join(d, "SCHP", "exp-schp-201908301523-atr.pth"), dev)
        from mediapipe.tasks.python import vision, BaseOptions
        _M["pose"] = vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=os.path.join(d, "mediapipe", "pose_landmarker_heavy.task")),
            running_mode=vision.RunningMode.IMAGE))
    return _M


def hand_map(rgb):
    """DensePose-style uint8 map: 3/4 where the hands are, 0 elsewhere."""
    import mediapipe as mp
    h, w = rgb.shape[:2]
    out = np.zeros((h, w), np.uint8)
    res = _models()["pose"].detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
    if not res.pose_landmarks:
        return out
    lm = res.pose_landmarks[0]
    for label, (elbow, wrist, *fingers) in HANDS.items():
        if lm[wrist].visibility < 0.5:
            continue
        p = lambda i: np.array([lm[i].x * w, lm[i].y * h])
        forearm = p(wrist) - p(elbow)
        length = max(np.linalg.norm(forearm), 1.0)
        # landmarks stop at the knuckles: extend past them along the forearm to cover fingers
        tip = p(wrist) + forearm * 0.45
        pts = np.array([p(wrist), tip] + [p(f) for f in fingers]).astype(np.int32)
        one = np.zeros((h, w), np.uint8)
        cv2.fillConvexPoly(one, cv2.convexHull(pts), 1)
        r = int(0.12 * length) | 1
        out[cv2.dilate(one, np.ones((r, r), np.uint8)) > 0] = label
    return out


def part(mask_img, names, mapping):
    return np.isin(np.array(mask_img), [mapping[n] for n in names])


class CatVTONAutoMaskXPU:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"image": ("IMAGE",),
                             "cloth_type": (["upper", "lower", "overall"],),
                             "arms": (["repaint", "keep"],)}}

    RETURN_TYPES = ("MASK",)
    FUNCTION = "run"
    CATEGORY = "CatVTON XPU"

    def run(self, image, cloth_type, arms="repaint"):
        rgb = (image[0].cpu().numpy() * 255).astype(np.uint8)
        pil = Image.fromarray(rgb)
        m = _models()
        with torch.no_grad():
            lip_m, atr_m = m["lip"](pil), m["atr"](pil)
        dense = Image.fromarray(hand_map(rgb))
        mask = np.array(AutoMasker.cloth_agnostic_mask(dense, lip_m, atr_m, part=cloth_type)) > 0
        if arms == "keep":
            arm = part(lip_m, ["Left-arm", "Right-arm"], LIP_MAPPING) | part(atr_m, ["Left-arm", "Right-arm"], ATR_MAPPING)
            k = max(pil.width, pil.height) // 250 | 1
            arm = cv2.erode(arm.astype(np.uint8), np.ones((k, k), np.uint8)) > 0  # leave a thin seam repaintable
            mask &= ~arm
        return (torch.from_numpy(mask.astype(np.float32)).unsqueeze(0),)


NODE_CLASS_MAPPINGS = {"CatVTONAutoMaskXPU": CatVTONAutoMaskXPU}
NODE_DISPLAY_NAME_MAPPINGS = {"CatVTONAutoMaskXPU": "CatVTON AutoMask (SCHP + hands, XPU)"}
