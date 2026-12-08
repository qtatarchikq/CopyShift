"""3-stage local ONNX Smart GOST / ICAO Auto-Framing engine for CopyShift ID Photo Studio.

Stage 1: OpenCV Zoo YuNet Dynamic ONNX (224 KB, MIT) — multi-face bbox + 5-point landmarks (~10 ms CPU).
Stage 2: MediaPipe 478-pt Face Landmarker + Iris ONNX (4.6 MB, Apache-2.0) — sub-pixel iris centers (#468, #473),
         exact chin tip (#152), forehead (#10), nose bridge (#168), cheek contour (#234, #454), and 3D yaw/roll.
Stage 3: Hair Crown Silhouette Fusion — extracts true top-of-hair crown using existing AI RGBA cutout or fast
         preinstalled u2netp.onnx (~40 ms CPU), immune to stray hairs and background clutter.
Stage 4: Multi-objective GOST / Приказ МВД РФ № 773 / ICAO 9303 / US Visa constraint solver computing exact
         WYSIWYG `(zoom, pan_x, pan_y, fine_angle)` + live diagnostic compliance checklist.
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

from app.converters.ai_bg import remove_background_to_rgba
from app.converters.ai_models import (
    DEFAULT_FACE_DET_MODEL,
    DEFAULT_FACE_MESH_MODEL,
    get_onnx_session,
)
from app.converters.images import flatten_to_rgb

# Verified MediaPipe 478-point Face Landmarker indices
_LM_FOREHEAD_TOP = 10
_LM_CHIN_TIP = 152
_LM_NOSE_TIP = 1
_LM_NOSE_BRIDGE = 168
_LM_CHEEK_LEFT = 234   # viewer's left cheek/ear edge
_LM_CHEEK_RIGHT = 454  # viewer's right cheek/ear edge
_LM_EYE_L_OUTER = 33
_LM_EYE_L_INNER = 133
_LM_EYE_R_INNER = 362
_LM_EYE_R_OUTER = 263
_LM_IRIS_LEFT = 468    # viewer's left iris center
_LM_IRIS_RIGHT = 473   # viewer's right iris center


@dataclass
class DetectedFace:
    x1: float
    y1: float
    x2: float
    y2: float
    score: float
    # 5 landmarks: [viewer_left_eye, viewer_right_eye, nose, viewer_left_mouth, viewer_right_mouth]
    kps: List[Tuple[float, float]]
    rank_score: float = 0.0

    @property
    def width(self) -> float:
        return max(1.0, self.x2 - self.x1)

    @property
    def height(self) -> float:
        return max(1.0, self.y2 - self.y1)


@dataclass
class FaceBiometrics:
    src_w: int
    src_h: int
    left_iris: Tuple[float, float]     # viewer's left pupil (smaller x)
    right_iris: Tuple[float, float]    # viewer's right pupil (larger x)
    chin: Tuple[float, float]          # exact menton tip (#152)
    forehead: Tuple[float, float]      # forehead oval top (#10)
    crown: Tuple[float, float]         # true hair crown top
    nose_tip: Tuple[float, float]      # nose tip (#1)
    nose_bridge: Tuple[float, float]   # nasion (#168)
    face_width_px: float
    roll_deg: float                    # positive = viewer-right eye lower than left
    yaw_deg: float                     # estimated horizontal head turn (+ = turned right)
    pitch_ratio: float                 # vertical nose balance (ideal ~0.50)
    mesh_score: float
    crown_source: str                  # "rgba_mask" | "u2netp_mask" | "anatomical"
    faces_count: int
    face_index: int
    used_mesh: bool = True


@dataclass
class GostCheckItem:
    label: str
    value: str
    status: str  # "ok" | "warn" | "bad"
    detail: str = ""


@dataclass
class GostAutoFitResult:
    zoom: float
    pan_x: float
    pan_y: float
    fine_angle: float
    head_height_mm: float
    top_margin_mm: float
    eye_from_bottom_mm: float
    roll_corrected_deg: float
    yaw_deg: float
    effective_dpi: int
    edge_gap_top_mm: float
    edge_gap_side_mm: float
    edge_gap_bottom_mm: float
    uniform_bg_safe: bool
    faces_count: int
    face_index: int
    checks: List[GostCheckItem] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    biometrics: Optional[FaceBiometrics] = None


def _nms_boxes(boxes: np.ndarray, scores: np.ndarray, iou_thresh: float = 0.30) -> List[int]:
    if len(boxes) == 0:
        return []
    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 2]
    y2 = boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = scores.argsort()[::-1]
    keep: List[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[i] + areas[order[1:]] - inter + 1e-6
        iou = inter / union
        inds = np.where(iou <= iou_thresh)[0]
        order = order[inds + 1]
    return keep


def detect_faces_yunet(
    rgb_img: Image.Image,
    score_thresh: float = 0.55,
    nms_thresh: float = 0.30,
    max_side: int = 640,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> List[DetectedFace]:
    """Run OpenCV Zoo dynamic YuNet ONNX to detect all faces + 5 keypoints in original image coordinates."""
    src_w, src_h = rgb_img.size
    if src_w < 24 or src_h < 24:
        return []

    scale = 1.0
    if max(src_w, src_h) > max_side:
        scale = max_side / float(max(src_w, src_h))
    det_w = max(32, int(round(src_w * scale)))
    det_h = max(32, int(round(src_h * scale)))
    pad_w = ((det_w - 1) // 32 + 1) * 32
    pad_h = ((det_h - 1) // 32 + 1) * 32

    work = flatten_to_rgb(rgb_img)
    resized = work.resize((det_w, det_h), Image.Resampling.BILINEAR) if (det_w, det_h) != (src_w, src_h) else work
    try:
        arr = np.asarray(resized, dtype=np.float32)  # RGB [0..255]
        # YuNet expects BGR NCHW unnormalized [0..255]
        canvas = np.zeros((pad_h, pad_w, 3), dtype=np.float32)
        canvas[:det_h, :det_w, :] = arr[:, :, ::-1]
        blob = np.transpose(canvas, (2, 0, 1))[None, :, :, :]
    finally:
        if resized is not work:
            resized.close()
        if work is not rgb_img:
            work.close()

    sess = get_onnx_session(DEFAULT_FACE_DET_MODEL, on_progress=on_progress, cancel_event=cancel_event)
    in_name = sess.get_inputs()[0].name
    out_names = [o.name for o in sess.get_outputs()]
    raw_outs = sess.run(out_names, {in_name: blob})
    out_map = dict(zip(out_names, raw_outs))

    all_boxes: List[np.ndarray] = []
    all_scores: List[np.ndarray] = []
    all_kps: List[np.ndarray] = []

    inv_x = src_w / float(det_w)
    inv_y = src_h / float(det_h)

    for stride in (8, 16, 32):
        cls_arr = out_map[f"cls_{stride}"][0, :, 0]
        obj_arr = out_map[f"obj_{stride}"][0, :, 0]
        bbox_arr = out_map[f"bbox_{stride}"][0]  # (A, 4)
        kps_arr = out_map[f"kps_{stride}"][0]    # (A, 10)

        scores = np.sqrt(np.clip(cls_arr, 0.0, 1.0) * np.clip(obj_arr, 0.0, 1.0))
        mask = scores >= score_thresh
        if not np.any(mask):
            continue

        cols = pad_w // stride
        idxs = np.nonzero(mask)[0]
        r = (idxs // cols).astype(np.float32)
        c = (idxs % cols).astype(np.float32)

        b = bbox_arr[idxs]
        k = kps_arr[idxs]
        sc = scores[idxs]

        cx = (c + b[:, 0]) * stride
        cy = (r + b[:, 1]) * stride
        bw = np.exp(np.clip(b[:, 2], -10.0, 10.0)) * stride
        bh = np.exp(np.clip(b[:, 3], -10.0, 10.0)) * stride

        x1 = (cx - bw * 0.5) * inv_x
        y1 = (cy - bh * 0.5) * inv_y
        x2 = (cx + bw * 0.5) * inv_x
        y2 = (cy + bh * 0.5) * inv_y

        boxes = np.stack([x1, y1, x2, y2], axis=1)
        kps = np.empty((len(idxs), 5, 2), dtype=np.float32)
        for ki in range(5):
            kps[:, ki, 0] = (c + k[:, 2 * ki]) * stride * inv_x
            kps[:, ki, 1] = (r + k[:, 2 * ki + 1]) * stride * inv_y

        all_boxes.append(boxes)
        all_scores.append(sc)
        all_kps.append(kps)

    if not all_boxes:
        return []

    boxes_cat = np.concatenate(all_boxes, axis=0)
    scores_cat = np.concatenate(all_scores, axis=0)
    kps_cat = np.concatenate(all_kps, axis=0)
    keep = _nms_boxes(boxes_cat, scores_cat, iou_thresh=nms_thresh)

    faces: List[DetectedFace] = []
    img_cx, img_cy = src_w / 2.0, src_h / 2.0
    diag = math.hypot(src_w, src_h) + 1e-6
    for idx in keep:
        x1, y1, x2, y2 = (float(v) for v in boxes_cat[idx])
        sc = float(scores_cat[idx])
        pts = [(float(kps_cat[idx, j, 0]), float(kps_cat[idx, j, 1])) for j in range(5)]
        # Guarantee pts[0] is viewer-left eye (smaller x) and pts[1] is viewer-right eye
        if pts[0][0] > pts[1][0]:
            pts[0], pts[1] = pts[1], pts[0]
        area = max(1.0, (x2 - x1) * (y2 - y1))
        fcx, fcy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        dist_norm = math.hypot(fcx - img_cx, fcy - img_cy) / diag
        # Prefer large, prominent, central portraits over tiny background bystanders
        rank = (area / max(1.0, src_w * src_h)) * (1.25 - 0.55 * dist_norm) * (0.6 + 0.4 * sc)
        faces.append(DetectedFace(x1=x1, y1=y1, x2=x2, y2=y2, score=sc, kps=pts, rank_score=rank))

    faces.sort(key=lambda f: f.rank_score, reverse=True)
    return faces


def _run_face_mesh_roi(
    rgb_img: Image.Image,
    cx: float,
    cy: float,
    side: float,
    angle_deg: float,
    sess: Any,
) -> Tuple[np.ndarray, float]:
    """Run MediaPipe 478-point Face Landmarker on a single roll-leveled square ROI (pure PIL + numpy)."""
    out_size = 256
    inv_scale = max(1.0, side) / float(out_size)
    theta = math.radians(angle_deg)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    half = out_size / 2.0

    # PIL AFFINE maps output pixel (u, v) -> source pixel (x, y):
    #   x = a*u + b*v + c,  y = d*u + e*v + f
    # When eye_right is lower than eye_left (angle_deg > 0), moving +u moves right & down (+cos, +sin),
    # which places both eyes onto the exact horizontal midline v = 128!
    a = inv_scale * cos_t
    b = -inv_scale * sin_t
    c = cx - a * half - b * half
    d = inv_scale * sin_t
    e = inv_scale * cos_t
    f = cy - d * half - e * half

    work = flatten_to_rgb(rgb_img)
    crop = work.transform(
        (out_size, out_size),
        Image.Transform.AFFINE,
        (a, b, c, d, e, f),
        resample=Image.Resampling.BILINEAR,
        fillcolor=(0, 0, 0),
    )
    try:
        arr = np.asarray(crop, dtype=np.float32) / 255.0  # RGB [0..1]
        blob = np.transpose(arr, (2, 0, 1))[None, :, :, :]
    finally:
        crop.close()
        if work is not rgb_img:
            work.close()

    in_name = sess.get_inputs()[0].name
    lm_raw, logits = sess.run(None, {in_name: blob})
    prob = float(1.0 / (1.0 + math.exp(-max(-40.0, min(40.0, float(logits.ravel()[0]))))))

    pts = lm_raw[0].astype(np.float64)  # (478, 3) in [0..256] crop pixels
    u = pts[:, 0]
    v = pts[:, 1]
    mapped = np.empty_like(pts)
    mapped[:, 0] = a * u + b * v + c
    mapped[:, 1] = d * u + e * v + f
    mapped[:, 2] = pts[:, 2] * inv_scale
    return mapped, prob


def detect_face_landmarks_478(
    rgb_img: Image.Image,
    face: DetectedFace,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[Optional[np.ndarray], float]:
    """2-pass sub-pixel 478-point Face Landmarker + Iris detection."""
    sess = get_onnx_session(DEFAULT_FACE_MESH_MODEL, on_progress=on_progress, cancel_event=cancel_event)

    cx = (face.x1 + face.x2) / 2.0
    cy = (face.y1 + face.y2) / 2.0
    side = 1.55 * max(face.width, face.height)
    e0, e1 = face.kps[0], face.kps[1]
    angle_deg = math.degrees(math.atan2(e1[1] - e0[1], max(1e-3, e1[0] - e0[0])))

    pts, prob = _run_face_mesh_roi(rgb_img, cx, cy, side, angle_deg, sess)
    if prob < 0.35 or pts.shape[0] < 468:
        return None, prob

    # Refinement pass 2 using exact Pass-1 oval bounds & iris roll for maximum accuracy on tilted/distant heads
    xs = pts[:468, 0]
    ys = pts[:468, 1]
    mx0, mx1 = float(xs.min()), float(xs.max())
    my0, my1 = float(ys.min()), float(ys.max())
    ncx, ncy = (mx0 + mx1) / 2.0, (my0 + my1) / 2.0
    nside = 1.48 * max(mx1 - mx0, my1 - my0)
    if pts.shape[0] >= 478:
        il, ir = pts[_LM_IRIS_LEFT, :2], pts[_LM_IRIS_RIGHT, :2]
        if il[0] > ir[0]:
            il, ir = ir, il
        nangle = math.degrees(math.atan2(float(ir[1] - il[1]), max(1e-3, float(ir[0] - il[0]))))
    else:
        nangle = angle_deg

    shift = math.hypot(ncx - cx, ncy - cy) / max(1.0, side)
    if shift > 0.04 or abs(nangle - angle_deg) > 2.0 or abs(nside - side) / max(1.0, side) > 0.12:
        pts2, prob2 = _run_face_mesh_roi(rgb_img, ncx, ncy, nside, nangle, sess)
        if prob2 >= max(0.45, prob - 0.15) and pts2.shape[0] >= 468:
            return pts2, prob2

    return pts, prob


def _estimate_crown_from_alpha(
    alpha_img: Image.Image,
    forehead: Tuple[float, float],
    chin: Tuple[float, float],
    eye_mid: Tuple[float, float],
    face_width_px: float,
    roll_deg: float,
) -> Optional[Tuple[float, float]]:
    """
    Scan foreground silhouette alpha mask upward from the forehead along the roll-leveled head axis
    to locate the true top of the hair / crown, ignoring stray single-pixel hairs & disconnected clutter.
    """
    src_w, src_h = alpha_img.size
    face_h = max(12.0, math.hypot(chin[0] - forehead[0], chin[1] - forehead[1]))

    # Build a small roll-leveled vertical strip centered at eye_mid.x spanning above forehead down to eye_mid
    strip_w_px = max(24, int(round(face_width_px * 0.56)))
    # Search up to 0.65 * face_h above the forehead landmark (#10)
    up_span = face_h * 0.65
    down_span = face_h * 0.25
    total_h = up_span + down_span

    out_w = 48
    out_h = max(48, min(160, int(round(total_h * (out_w / max(1.0, strip_w_px))))))

    # Strip center in source coords lies halfway between (forehead - up_span*up_vec) and (forehead + down_span*up_vec)
    theta = math.radians(roll_deg)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    # Unit "down" vector along face axis in source coords is (-sin_t, cos_t)
    # Unit "right" vector along eye line in source coords is (cos_t, sin_t)
    mid_offset = (down_span - up_span) / 2.0
    scx = forehead[0] + (-sin_t) * mid_offset
    scy = forehead[1] + cos_t * mid_offset

    sx_per_u = strip_w_px / float(out_w)
    sy_per_v = total_h / float(out_h)

    a = sx_per_u * cos_t
    b = -sy_per_v * sin_t
    c = scx - a * (out_w / 2.0) - b * (out_h / 2.0)
    d = sx_per_u * sin_t
    e = sy_per_v * cos_t
    f = scy - d * (out_w / 2.0) - e * (out_h / 2.0)

    strip = alpha_img.transform(
        (out_w, out_h),
        Image.Transform.AFFINE,
        (a, b, c, d, e, f),
        resample=Image.Resampling.BILINEAR,
        fillcolor=0,
    )
    try:
        arr = np.asarray(strip, dtype=np.uint8)
    finally:
        strip.close()

    # Forehead row index inside strip
    fh_v = int(round((up_span / max(1.0, total_h)) * out_h))
    fh_v = max(4, min(out_h - 2, fh_v))

    # Row coverage fraction where alpha >= 115 (solid hair/head foreground)
    cov = (arr >= 115).mean(axis=1)

    # Verify forehead itself is foreground; otherwise mask failed on this image
    check_lo = max(0, fh_v - 2)
    check_hi = min(out_h, fh_v + 6)
    if float(cov[check_lo:check_hi].mean()) < 0.35:
        return None

    # Walk UPWARD from forehead until foreground drops below 18% width for 2 consecutive rows
    # (connected-component walk automatically rejects disconnected lamps/frames above the head!)
    crown_v = fh_v
    empty_streak = 0
    for v in range(fh_v, -1, -1):
        if cov[v] >= 0.18:
            crown_v = v
            empty_streak = 0
        else:
            empty_streak += 1
            if empty_streak >= 2:
                break

    # If the hair touches the very top of the source image, keep exact image edge rather than over-shooting
    forehead_to_crown_px = (fh_v - crown_v) * sy_per_v
    # Anatomical sanity clamp: hair volume above landmark #10 is normally 5%..48% of forehead-to-chin height
    min_h = face_h * 0.04
    max_h = face_h * 0.50
    clamped_h = max(min_h, min(max_h, forehead_to_crown_px))

    # Map crown back along the leveled vertical axis above forehead
    crown_x = forehead[0] - (-sin_t) * clamped_h
    crown_y = forehead[1] - cos_t * clamped_h
    return (float(crown_x), float(crown_y))


def analyze_face_biometrics(
    rgb_img: Image.Image,
    rgba_img: Optional[Image.Image] = None,
    face_index: int = 0,
    use_silhouette_crown: bool = True,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> FaceBiometrics:
    """
    Run the full 3-stage offline biometric analyzer on an RGB portrait image.
    Raises ValueError with a friendly Russian message if no face is detected.
    """
    src_w, src_h = rgb_img.size
    faces = detect_faces_yunet(
        rgb_img,
        score_thresh=0.52,
        nms_thresh=0.30,
        on_progress=on_progress,
        cancel_event=cancel_event,
    )
    if not faces:
        # Retry once at slightly lower confidence for low-contrast / vintage portraits
        faces = detect_faces_yunet(
            rgb_img,
            score_thresh=0.35,
            nms_thresh=0.30,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )
    if not faces:
        raise ValueError("На фото не найдено лицо — проверьте поворот изображения или подгоните вручную.")

    sel_idx = face_index % len(faces)
    face = faces[sel_idx]

    pts, mesh_prob = detect_face_landmarks_478(
        rgb_img,
        face,
        on_progress=on_progress,
        cancel_event=cancel_event,
    )

    used_mesh = pts is not None and pts.shape[0] >= 468
    if used_mesh and pts is not None:
        if pts.shape[0] >= 478:
            il = (float(pts[_LM_IRIS_LEFT, 0]), float(pts[_LM_IRIS_LEFT, 1]))
            ir = (float(pts[_LM_IRIS_RIGHT, 0]), float(pts[_LM_IRIS_RIGHT, 1]))
        else:
            il = (
                float((pts[_LM_EYE_L_OUTER, 0] + pts[_LM_EYE_L_INNER, 0]) / 2.0),
                float((pts[_LM_EYE_L_OUTER, 1] + pts[_LM_EYE_L_INNER, 1]) / 2.0),
            )
            ir = (
                float((pts[_LM_EYE_R_INNER, 0] + pts[_LM_EYE_R_OUTER, 0]) / 2.0),
                float((pts[_LM_EYE_R_INNER, 1] + pts[_LM_EYE_R_OUTER, 1]) / 2.0),
            )
        if il[0] > ir[0]:
            il, ir = ir, il

        chin = (float(pts[_LM_CHIN_TIP, 0]), float(pts[_LM_CHIN_TIP, 1]))
        forehead = (float(pts[_LM_FOREHEAD_TOP, 0]), float(pts[_LM_FOREHEAD_TOP, 1]))
        nose_tip = (float(pts[_LM_NOSE_TIP, 0]), float(pts[_LM_NOSE_TIP, 1]))
        nose_bridge = (float(pts[_LM_NOSE_BRIDGE, 0]), float(pts[_LM_NOSE_BRIDGE, 1]))
        cheek_l = (float(pts[_LM_CHEEK_LEFT, 0]), float(pts[_LM_CHEEK_LEFT, 1]))
        cheek_r = (float(pts[_LM_CHEEK_RIGHT, 0]), float(pts[_LM_CHEEK_RIGHT, 1]))
        if cheek_l[0] > cheek_r[0]:
            cheek_l, cheek_r = cheek_r, cheek_l
        face_width_px = max(12.0, math.hypot(cheek_r[0] - cheek_l[0], cheek_r[1] - cheek_l[1]))

        # Head yaw estimate from horizontal symmetry of nose tip between left/right cheek contours
        roll_deg = math.degrees(math.atan2(ir[1] - il[1], max(1e-3, ir[0] - il[0])))
        th = math.radians(-roll_deg)
        c_t, s_t = math.cos(th), math.sin(th)
        def _rot_x(p: Tuple[float, float]) -> float:
            return p[0] * c_t - p[1] * s_t
        dl = max(1.0, _rot_x(nose_tip) - _rot_x(cheek_l))
        dr = max(1.0, _rot_x(cheek_r) - _rot_x(nose_tip))
        yaw_asym = (dl - dr) / (dl + dr)
        yaw_deg = float(max(-45.0, min(45.0, yaw_asym * 65.0)))

        # Vertical pitch balance
        def _rot_y(p: Tuple[float, float]) -> float:
            return p[0] * s_t + p[1] * c_t
        fy, ny, cy_ = _rot_y(forehead), _rot_y(nose_tip), _rot_y(chin)
        pitch_ratio = float((ny - fy) / max(1.0, cy_ - fy))
    else:
        # Clean fallback to YuNet 5-point landmarks if FaceMesh presence was low (e.g. heavy sunglasses)
        il, ir = face.kps[0], face.kps[1]
        nose_tip = face.kps[2]
        nose_bridge = ((il[0] + ir[0]) / 2.0, (il[1] + ir[1]) / 2.0)
        roll_deg = math.degrees(math.atan2(ir[1] - il[1], max(1e-3, ir[0] - il[0])))
        th = math.radians(roll_deg)
        down_x, down_y = -math.sin(th), math.cos(th)
        ipd = max(8.0, math.hypot(ir[0] - il[0], ir[1] - il[1]))
        eye_mid_fb = ((il[0] + ir[0]) / 2.0, (il[1] + ir[1]) / 2.0)
        chin = (eye_mid_fb[0] + down_x * (ipd * 1.48), eye_mid_fb[1] + down_y * (ipd * 1.48))
        forehead = (eye_mid_fb[0] - down_x * (ipd * 0.92), eye_mid_fb[1] - down_y * (ipd * 0.92))
        face_width_px = max(face.width, ipd * 2.15)
        yaw_deg = 0.0
        pitch_ratio = 0.50

    eye_mid = ((il[0] + ir[0]) / 2.0, (il[1] + ir[1]) / 2.0)
    crown: Optional[Tuple[float, float]] = None
    crown_source = "anatomical"

    if use_silhouette_crown:
        alpha_mask: Optional[Image.Image] = None
        owns_alpha = False
        try:
            if rgba_img is not None and rgba_img.mode == "RGBA":
                if rgba_img.size == (src_w, src_h):
                    alpha_mask = rgba_img.getchannel("A")
                else:
                    alpha_mask = rgba_img.getchannel("A").resize((src_w, src_h), Image.Resampling.BILINEAR)
                owns_alpha = True
                crown_source = "rgba_mask"
            else:
                # Run ultra-fast bundled u2netp (~40 ms on CPU, 4.4 MB) on a capped copy for crisp hair silhouette
                tmp_in = rgb_img
                scale_s = 1.0
                if max(src_w, src_h) > 640:
                    scale_s = 640.0 / float(max(src_w, src_h))
                    tmp_in = rgb_img.resize(
                        (max(32, int(round(src_w * scale_s))), max(32, int(round(src_h * scale_s)))),
                        Image.Resampling.BILINEAR,
                    )
                try:
                    cut = remove_background_to_rgba(
                        tmp_in,
                        model_id="u2netp",
                        on_progress=on_progress,
                        cancel_event=cancel_event,
                    )
                    try:
                        raw_a = cut.getchannel("A")
                        if raw_a.size != (src_w, src_h):
                            alpha_mask = raw_a.resize((src_w, src_h), Image.Resampling.BILINEAR)
                            raw_a.close()
                        else:
                            alpha_mask = raw_a
                        owns_alpha = True
                        crown_source = "u2netp_mask"
                    finally:
                        cut.close()
                finally:
                    if tmp_in is not rgb_img:
                        tmp_in.close()

            if alpha_mask is not None:
                crown = _estimate_crown_from_alpha(
                    alpha_mask,
                    forehead=forehead,
                    chin=chin,
                    eye_mid=eye_mid,
                    face_width_px=face_width_px,
                    roll_deg=roll_deg,
                )
        except InterruptedError:
            raise
        except Exception:
            crown = None
        finally:
            if owns_alpha and alpha_mask is not None:
                alpha_mask.close()

    if crown is None:
        # Reliable anatomical crown fallback above forehead landmark #10 (~18% of forehead-to-chin distance)
        crown_source = "anatomical"
        th = math.radians(roll_deg)
        up_x, up_y = math.sin(th), -math.cos(th)
        fh_to_chin = max(12.0, math.hypot(chin[0] - forehead[0], chin[1] - forehead[1]))
        crown = (forehead[0] + up_x * (fh_to_chin * 0.18), forehead[1] + up_y * (fh_to_chin * 0.18))

    return FaceBiometrics(
        src_w=src_w,
        src_h=src_h,
        left_iris=il,
        right_iris=ir,
        chin=chin,
        forehead=forehead,
        crown=crown,
        nose_tip=nose_tip,
        nose_bridge=nose_bridge,
        face_width_px=face_width_px,
        roll_deg=float(roll_deg),
        yaw_deg=float(yaw_deg),
        pitch_ratio=float(pitch_ratio),
        mesh_score=float(mesh_prob),
        crown_source=crown_source,
        faces_count=len(faces),
        face_index=sel_idx,
        used_mesh=used_mesh,
    )


def _is_top_border_uniform_light(rgb_img: Optional[Image.Image]) -> bool:
    """Check whether the top strip of the original image is already clean uniform white/light studio paper."""
    if rgb_img is None:
        return False
    w, h = rgb_img.size
    if w < 16 or h < 16:
        return False
    strip_h = max(4, min(14, h // 24))
    crop = rgb_img.crop((0, 0, w, strip_h))
    flat = None
    try:
        flat = flatten_to_rgb(crop)
        arr = np.asarray(flat, dtype=np.float32)
    finally:
        if flat is not None and flat is not crop:
            flat.close()
        crop.close()
    return bool(float(arr.mean()) >= 232.0 and float(arr.std()) <= 15.0)


def _forward_point_mm(
    pt: Tuple[float, float],
    src_w: int,
    src_h: int,
    out_w_mm: float,
    out_h_mm: float,
    zoom: float,
    pan_x: float,
    pan_y: float,
    fine_angle: float,
) -> Tuple[float, float]:
    """Project a source pixel coordinate `(sx, sy)` into output photo millimeters `(ox_mm, oy_mm)`."""
    base_scale = max(out_w_mm / max(1, src_w), out_h_mm / max(1, src_h))
    eff_scale = max(1e-5, base_scale * zoom)
    cx = out_w_mm * (0.5 + pan_x)
    cy = out_h_mm * (0.5 + pan_y)
    th = math.radians(fine_angle)
    cos_t, sin_t = math.cos(th), math.sin(th)
    dx = pt[0] - src_w / 2.0
    dy = pt[1] - src_h / 2.0
    rx = dx * cos_t - dy * sin_t
    ry = dx * sin_t + dy * cos_t
    return cx + eff_scale * rx, cy + eff_scale * ry


def _frame_edge_gaps_mm(
    src_w: int,
    src_h: int,
    out_w_mm: float,
    out_h_mm: float,
    zoom: float,
    pan_x: float,
    pan_y: float,
    fine_angle: float,
) -> Tuple[float, float, float]:
    """Compute how many millimeters the target crop extends outside source bounds (top, side, bottom)."""
    base_scale = max(out_w_mm / max(1, src_w), out_h_mm / max(1, src_h))
    eff_scale = max(1e-5, base_scale * zoom)
    cx = out_w_mm * (0.5 + pan_x)
    cy = out_h_mm * (0.5 + pan_y)
    th = math.radians(fine_angle)
    cos_t, sin_t = math.cos(th), math.sin(th)

    a = cos_t / eff_scale
    b = sin_t / eff_scale
    c = src_w / 2.0 - a * cx - b * cy
    d = -sin_t / eff_scale
    e = cos_t / eff_scale
    f = src_h / 2.0 - d * cx - e * cy

    top_gap = 0.0
    bot_gap = 0.0
    side_gap = 0.0
    for ox, oy in ((0.0, 0.0), (out_w_mm, 0.0), (0.0, out_h_mm), (out_w_mm, out_h_mm)):
        sx = a * ox + b * oy + c
        sy = d * ox + e * oy + f
        if sy < 0.0:
            top_gap = max(top_gap, (-sy) * eff_scale)
        if sy > src_h:
            bot_gap = max(bot_gap, (sy - src_h) * eff_scale)
        if sx < 0.0:
            side_gap = max(side_gap, (-sx) * eff_scale)
        if sx > src_w:
            side_gap = max(side_gap, (sx - src_w) * eff_scale)
    return top_gap, side_gap, bot_gap


def evaluate_gost_compliance(
    biometrics: FaceBiometrics,
    preset: Dict[str, Any],
    zoom: float,
    pan_x: float,
    pan_y: float,
    fine_angle: float,
    full_w: int,
    full_h: int,
    bg_replace: bool = False,
    uniform_bg_safe: bool = False,
) -> GostAutoFitResult:
    """
    Evaluate real-time GOST / ICAO compliance for ANY current framing `(zoom, pan_x, pan_y, fine_angle)`
    (works both right after auto-fit AND live as the operator drags/zooms manually!).
    """
    w_mm = float(preset["width_mm"])
    h_mm = float(preset["height_mm"])
    sw, sh = biometrics.src_w, biometrics.src_h

    crown_ox, crown_oy = _forward_point_mm(biometrics.crown, sw, sh, w_mm, h_mm, zoom, pan_x, pan_y, fine_angle)
    chin_ox, chin_oy = _forward_point_mm(biometrics.chin, sw, sh, w_mm, h_mm, zoom, pan_x, pan_y, fine_angle)
    il_ox, il_oy = _forward_point_mm(biometrics.left_iris, sw, sh, w_mm, h_mm, zoom, pan_x, pan_y, fine_angle)
    ir_ox, ir_oy = _forward_point_mm(biometrics.right_iris, sw, sh, w_mm, h_mm, zoom, pan_x, pan_y, fine_angle)

    head_h_mm = max(0.0, chin_oy - crown_oy)
    top_margin_mm = crown_oy
    eye_mid_oy = (il_oy + ir_oy) / 2.0
    eye_from_bottom_mm = h_mm - eye_mid_oy
    residual_roll = math.degrees(math.atan2(ir_oy - il_oy, max(1e-3, ir_ox - il_ox)))

    # Effective DPI from true full-resolution dimensions
    w_in = w_mm / 25.4
    h_in = h_mm / 25.4
    base_in = max(w_in / max(1, full_w), h_in / max(1, full_h))
    eff_dpi = int(round(1.0 / max(1e-6, base_in * max(0.5, zoom))))

    top_gap, side_gap, bot_gap = _frame_edge_gaps_mm(sw, sh, w_mm, h_mm, zoom, pan_x, pan_y, fine_angle)

    h_min = float(preset.get("head_min_mm", h_mm * 0.65))
    h_max = float(preset.get("head_max_mm", h_mm * 0.80))
    t_min = float(preset.get("top_min_mm", 3.0))
    t_max = float(preset.get("top_max_mm", 7.0))

    checks: List[GostCheckItem] = []
    warnings: List[str] = []

    # 1. Head height (+ МВД № 773 face width 18-25 mm) check
    base_scale_mm = max(w_mm / max(1, sw), h_mm / max(1, sh))
    face_w_mm = biometrics.face_width_px * base_scale_mm * max(0.05, zoom)
    fw_min = preset.get("face_width_min_mm")
    fw_max = preset.get("face_width_max_mm")
    fw_note = ""
    if fw_min is not None and fw_max is not None:
        fw_note = f"; ширина лица {face_w_mm:.1f} мм (норма {fw_min:g}–{fw_max:g} мм)"

    if h_min - 0.3 <= head_h_mm <= h_max + 0.3:
        h_st = "ok"
    elif h_min - 2.0 <= head_h_mm <= h_max + 2.0:
        h_st = "warn"
    else:
        h_st = "bad"
    if fw_max is not None and face_w_mm > float(fw_max) + 0.6 and h_st == "ok":
        h_st = "warn"
    checks.append(
        GostCheckItem(
            label="Голова",
            value=f"{head_h_mm:.1f} мм",
            status=h_st,
            detail=f"Норма ГОСТ/ICAO: высота {h_min:g}–{h_max:g} мм{fw_note}",
        )
    )

    # 2. Top margin check
    if t_min - 0.3 <= top_margin_mm <= t_max + 0.3:
        t_st = "ok"
    elif t_min - 1.5 <= top_margin_mm <= t_max + 1.5:
        t_st = "warn"
    else:
        t_st = "bad"
    checks.append(
        GostCheckItem(
            label="Сверху",
            value=f"{top_margin_mm:.1f} мм",
            status=t_st,
            detail=f"Свободное поле над макушкой: норма {t_min:g}–{t_max:g} мм",
        )
    )

    # 3. Eye-line roll check
    if abs(residual_roll) <= 1.5:
        r_st = "ok"
    elif abs(residual_roll) <= 3.5:
        r_st = "warn"
    else:
        r_st = "bad"
    checks.append(
        GostCheckItem(
            label="Глаза",
            value=f"{residual_roll:+.1f}°",
            status=r_st,
            detail=f"Горизонталь зрачков (высота от низа: {eye_from_bottom_mm:.1f} мм)",
        )
    )

    # 4. Frontal pose (Yaw) check
    abs_yaw = abs(biometrics.yaw_deg)
    if abs_yaw > 12.0:
        checks.append(GostCheckItem("Анфас", f"поворот ~{abs_yaw:.0f}°", "bad", "Голова заметно повёрнута в сторону — по ГОСТ требуется строго анфас"))
        warnings.append("Голова повёрнута в сторону (анфас нарушен)")
    elif abs_yaw > 7.5:
        checks.append(GostCheckItem("Анфас", f"чуть ~{abs_yaw:.0f}°", "warn", "Небольшой поворот головы — проверьте требования документа"))

    # 5. Edge gap / tight-selfie check
    max_gap = max(top_gap, side_gap, bot_gap)
    if max_gap > 0.6:
        if bot_gap > 0.8:
            warnings.append("Нижний край исходника обрезан выше рамки")
            checks.append(GostCheckItem("Край", "снизу пусто", "warn", "Плечи обрезаны — немного увеличьте масштаб или сдвиньте вниз"))
        elif not bg_replace and not uniform_bg_safe:
            warnings.append("Тесная обрезка исходника — включите «Вырезать фон (ИИ)» для идеального белого поля")
            checks.append(GostCheckItem("Фон", "нужен ИИ", "warn", "Сверху/по бокам не хватает исходника — нажмите «Вырезать и заменить фон (ИИ)»"))

    if biometrics.faces_count > 1:
        warnings.append(f"Найдено лиц: {biometrics.faces_count} (выбрано #{biometrics.face_index + 1})")

    if eff_dpi < 200:
        warnings.append(f"Низкое разрешение лица ({eff_dpi} DPI)")

    return GostAutoFitResult(
        zoom=zoom,
        pan_x=pan_x,
        pan_y=pan_y,
        fine_angle=fine_angle,
        head_height_mm=head_h_mm,
        top_margin_mm=top_margin_mm,
        eye_from_bottom_mm=eye_from_bottom_mm,
        roll_corrected_deg=round(-fine_angle, 2),
        yaw_deg=biometrics.yaw_deg,
        effective_dpi=eff_dpi,
        edge_gap_top_mm=top_gap,
        edge_gap_side_mm=side_gap,
        edge_gap_bottom_mm=bot_gap,
        uniform_bg_safe=uniform_bg_safe,
        faces_count=biometrics.faces_count,
        face_index=biometrics.face_index,
        checks=checks,
        warnings=warnings,
        biometrics=biometrics,
    )


def solve_gost_framing(
    biometrics: FaceBiometrics,
    preset: Dict[str, Any],
    full_w: int,
    full_h: int,
    bg_replace: bool = False,
    rgb_img: Optional[Image.Image] = None,
) -> GostAutoFitResult:
    """
    Solve exact WYSIWYG `(zoom, pan_x, pan_y, fine_angle)` satisfying official GOST / МВД № 773 /
    ICAO 9303 / US Visa proportions simultaneously (head height + top margin + eye line + centering).
    """
    w_mm = float(preset["width_mm"])
    h_mm = float(preset["height_mm"])
    sw, sh = biometrics.src_w, biometrics.src_h

    # 1. Eye-line roll leveling (snap tiny sub-0.35° noise to 0.0° to preserve crisp pixels)
    raw_angle = -biometrics.roll_deg
    fine_angle = 0.0 if abs(raw_angle) < 0.35 else max(-15.0, min(15.0, round(raw_angle, 2)))

    th = math.radians(fine_angle)
    cos_t, sin_t = math.cos(th), math.sin(th)

    def _to_leveled(pt: Tuple[float, float]) -> Tuple[float, float]:
        dx = pt[0] - sw / 2.0
        dy = pt[1] - sh / 2.0
        return (dx * cos_t - dy * sin_t, dx * sin_t + dy * cos_t)

    crown_rx, crown_ry = _to_leveled(biometrics.crown)
    chin_rx, chin_ry = _to_leveled(biometrics.chin)
    il_rx, il_ry = _to_leveled(biometrics.left_iris)
    ir_rx, ir_ry = _to_leveled(biometrics.right_iris)
    nb_rx, _ = _to_leveled(biometrics.nose_bridge)

    eye_rx = (il_rx + ir_rx) / 2.0
    eye_ry = (il_ry + ir_ry) / 2.0
    axis_rx = 0.65 * eye_rx + 0.35 * nb_rx
    head_h_px = max(12.0, chin_ry - crown_ry)

    # 2. Target GOST scale -> zoom
    base_scale_mm = max(w_mm / max(1, sw), h_mm / max(1, sh))
    target_head_mm = float(preset.get("head_target_mm", h_mm * 0.74))
    head_min_mm = float(preset.get("head_min_mm", target_head_mm - 2.0))
    head_max_mm = float(preset.get("head_max_mm", target_head_mm + 2.0))
    target_top_mm = float(preset.get("top_target_mm", h_mm * 0.11))
    top_min_mm = float(preset.get("top_min_mm", max(1.5, target_top_mm - 1.0)))
    top_max_mm = float(preset.get("top_max_mm", target_top_mm + 1.5))
    eye_min_bot = float(preset.get("eye_min_bottom_mm", h_mm * 0.54))
    eye_max_bot = float(preset.get("eye_max_bottom_mm", h_mm * 0.72))

    eff_scale_mm = target_head_mm / head_h_px
    # Respect МВД № 773 face width constraint (18-25 mm for 35×45) while keeping head >= head_min_mm!
    fw_max = preset.get("face_width_max_mm")
    if fw_max is not None and biometrics.face_width_px > 1.0:
        pred_fw = biometrics.face_width_px * eff_scale_mm
        if pred_fw > float(fw_max) - 0.3:
            max_scale_by_w = (float(fw_max) - 0.3) / biometrics.face_width_px
            min_scale_by_h = head_min_mm / head_h_px
            eff_scale_mm = max(min_scale_by_h, min(eff_scale_mm, max_scale_by_w))
    zoom = max(0.5, min(5.0, eff_scale_mm / max(1e-6, base_scale_mm)))
    eff_scale_mm = base_scale_mm * zoom

    # 3. Multi-objective vertical placement: satisfy top margin AND eye-from-bottom range simultaneously!
    if preset.get("id") == "5x5":
        # US Visa 2x2" prioritizes eye height 28-35 mm from bottom (target 31 mm) + crown >= 4 mm
        target_eye_y = h_mm - float(preset.get("eye_target_bottom_mm", 31.0))
        cy = target_eye_y - eff_scale_mm * eye_ry
        crown_y = cy + eff_scale_mm * crown_ry
        if crown_y < top_min_mm:
            cy += (top_min_mm - crown_y)
        elif crown_y > top_max_mm:
            cy -= (crown_y - top_max_mm)
    else:
        cy = target_top_mm - eff_scale_mm * crown_ry
        eye_bot = h_mm - (cy + eff_scale_mm * eye_ry)
        if eye_bot < eye_min_bot:
            # Nudge up (reducing top margin) strictly within legal [top_min_mm, top_max_mm]
            needed = eye_min_bot - eye_bot
            max_up = max(0.0, target_top_mm - top_min_mm)
            cy -= min(needed, max_up)
        elif eye_bot > eye_max_bot:
            needed = eye_bot - eye_max_bot
            max_down = max(0.0, top_max_mm - target_top_mm)
            cy += min(needed, max_down)

    # 4. Horizontal symmetry centering
    cx = w_mm / 2.0 - eff_scale_mm * axis_rx

    pan_x = max(-1.8, min(1.8, cx / w_mm - 0.5))
    pan_y = max(-1.8, min(1.8, cy / h_mm - 0.5))

    uniform_bg_safe = _is_top_border_uniform_light(rgb_img)

    # 5. Smart edge-gap closure (bottom cut-off OR rotated top/side corner sliver when bg_replace=False):
    #    If modestly increasing zoom within strict legal [head_min_mm, head_max_mm], [top_min_mm, top_max_mm],
    #    [eye_min_bot, eye_max_bot] & face_width_max_mm closes exposed borders without violating GOST, do so!
    t_gap, s_gap, b_gap = _frame_edge_gaps_mm(sw, sh, w_mm, h_mm, zoom, pan_x, pan_y, fine_angle)
    bg_is_safe = bool(bg_replace or uniform_bg_safe)
    need_cover = (b_gap > 0.4) or ((not bg_is_safe) and max(t_gap, s_gap) > 0.35)
    if need_cover and head_h_px * base_scale_mm * zoom < head_max_mm - 0.15:
        cur_head = head_h_px * base_scale_mm * zoom
        max_head_allowed = head_max_mm
        if fw_max is not None and biometrics.face_width_px > 1.0:
            max_scale_by_w = (float(fw_max) - 0.15) / biometrics.face_width_px
            max_head_allowed = min(max_head_allowed, max_scale_by_w * head_h_px)
        max_boost = max(1.0, max_head_allowed / max(1.0, cur_head))
        init_score = b_gap if bg_is_safe else max(t_gap, s_gap, b_gap)
        best_state = (init_score, zoom, pan_x, pan_y)
        top_candidates = (
            (target_top_mm, min(top_max_mm, target_top_mm + b_gap * 0.5), top_max_mm, top_min_mm)
            if bg_is_safe
            else (target_top_mm, max(top_min_mm, target_top_mm - t_gap * 0.5), top_min_mm, top_max_mm)
        )
        # Try 0..6 smooth steps up to legal head/face-width ceiling
        for step_i in range(0, 7):
            frac = step_i / 6.0
            cand_zoom = max(0.5, min(5.0, zoom * (1.0 + (max_boost - 1.0) * frac)))
            cand_eff = base_scale_mm * cand_zoom
            for cand_top in top_candidates:
                if cand_top < top_min_mm - 1e-6 or cand_top > top_max_mm + 1e-6:
                    continue
                cand_cy = cand_top - cand_eff * crown_ry
                cand_eye_bot = h_mm - (cand_cy + cand_eff * eye_ry)
                if cand_eye_bot < eye_min_bot - 0.05 or cand_eye_bot > eye_max_bot + 0.05:
                    continue
                cand_cx = w_mm / 2.0 - cand_eff * axis_rx
                cand_px = max(-1.8, min(1.8, cand_cx / w_mm - 0.5))
                cand_py = max(-1.8, min(1.8, cand_cy / h_mm - 0.5))
                ct, cs, cb = _frame_edge_gaps_mm(sw, sh, w_mm, h_mm, cand_zoom, cand_px, cand_py, fine_angle)
                cand_score = cb if bg_is_safe else max(ct, cs, cb)
                if cand_score < best_state[0] - 0.05:
                    best_state = (cand_score, cand_zoom, cand_px, cand_py)
                    if cand_score <= 0.15:
                        break
            if best_state[0] <= 0.15:
                break
        zoom, pan_x, pan_y = best_state[1], best_state[2], best_state[3]

    return evaluate_gost_compliance(
        biometrics=biometrics,
        preset=preset,
        zoom=round(zoom, 4),
        pan_x=round(pan_x, 5),
        pan_y=round(pan_y, 5),
        fine_angle=fine_angle,
        full_w=full_w,
        full_h=full_h,
        bg_replace=bg_replace,
        uniform_bg_safe=uniform_bg_safe,
    )
