"""Classify a greenhouse region with MobileNetV2 and two reference classes."""

import argparse
import hashlib
from pathlib import Path
import shutil
from urllib.request import Request, urlopen

import cv2
import numpy as np
import onnxruntime as ort

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
SOURCE = DATA / "source.mp4"
PROTOTYPES = DATA / "plant-prototypes.npy"
MODELS = {
    "float32": ROOT / "ai/models/mobilenetv2-12.onnx",
    "int8": ROOT / "ai/models/mobilenetv2-12-int8.onnx",
}
MODEL_URL = (
    "https://media.githubusercontent.com/media/onnx/models/main/validated/vision/"
    "classification/mobilenet/model/mobilenetv2-12.onnx"
)
MODEL_SHA256 = "c0c3f76d93fa3fd6580652a45618618a220fced18babf65774ed169de0432ad5"
REGIONS = {
    "plants": (0.25, 0.27, 0.95, 0.87),
    "tray": (0.012, 0.79, 0.17, 0.96),
}
REFERENCES = {
    0: [(230, "tray"), (313, "tray"), (435, "tray"), (581, "tray"), (731, "tray"), (842, "tray")],
    1: [(75, "plants"), (284, "plants"), (502, "plants"), (810, "plants"),
        (1082, "plants"), (1500, "plants")],
}
EVAL = [
    *((i, "plants") for i in (41, 127, 233, 337, 449, 557, 663, 773, 889,
                              1007, 1139, 1271, 1423, 1583, 1727)),
    *((i, "tray") for i in (244, 269, 298, 329, 362, 401, 442, 469,
                            511, 552, 596, 628, 676, 753, 790)),
]
RGB_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
RGB_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def download_model():
    if MODELS["float32"].is_file():
        with MODELS["float32"].open("rb") as existing:
            if hashlib.file_digest(existing, "sha256").hexdigest() == MODEL_SHA256:
                return
    DATA.mkdir(exist_ok=True)
    temp = DATA / "mobilenetv2.download"
    request = Request(MODEL_URL, headers={"User-Agent": "Greenhouse coursework"})
    try:
        with urlopen(request, timeout=60) as response, temp.open("wb") as target:
            shutil.copyfileobj(response, target)
        with temp.open("rb") as target:
            digest = hashlib.file_digest(target, "sha256").hexdigest()
        if digest != MODEL_SHA256:
            raise ValueError(f"Unexpected MobileNetV2 SHA-256: {digest}")
        MODELS["float32"].parent.mkdir(parents=True, exist_ok=True)
        temp.replace(MODELS["float32"])
    finally:
        temp.unlink(missing_ok=True)


def crop(frame, region="plants"):
    x0, y0, x1, y1 = REGIONS[region]
    h, w = frame.shape[:2]
    return frame[round(y0*h):round(y1*h), round(x0*w):round(x1*w)]


def read_regions(requests, path=SOURCE):
    """Decode each required source frame once, returning crops in the input order."""
    requests = list(requests)
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"Cannot open {path}. Prepare the source as in Lab 2.")
    out = [None] * len(requests)
    by_index = {}
    for n, (index, region) in enumerate(requests):
        by_index.setdefault(index, []).append((n, region))
    previous = -1
    try:
        for index, entries in sorted(by_index.items()):
            for _ in range(previous + 1, index):
                if not cap.grab():
                    raise ValueError(f"Cannot reach frame {index} in {path}")
            ok, frame = cap.read()
            if not ok:
                raise ValueError(f"Cannot decode frame {index} in {path}")
            for n, region in entries:
                out[n] = crop(frame, region).copy()
            previous = index
    finally:
        cap.release()
    return out


def sample(count, shift=0.0, *, calibration=False, path=SOURCE):
    cap = cv2.VideoCapture(str(path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    if count < 1 or total < count or not 0 <= shift < 1:
        raise ValueError(f"Expected at least {count} frames and shift in [0, 1).")
    if not calibration:
        return read_regions(
            [(int((i + shift) * total / count), "plants") for i in range(count)], path,
        )
    reserved = {i for i, _ in EVAL} | {i for group in REFERENCES.values() for i, _ in group}
    available = [i for i in range(total) if i not in reserved]
    if len(available) < count:
        raise ValueError("Too few frames outside the evaluation and reference sets.")
    requests = []
    for n in range(count):
        index = available[int((n + shift) * len(available) / count)]
        region = "tray" if n % 2 and 230 <= index <= 842 else "plants"
        requests.append((index, region))
    return read_regions(requests, path)


def unit(vector):
    flat = np.asarray(vector, dtype=np.float32).reshape(-1)
    flat = flat - flat.mean()
    norm = np.linalg.norm(flat)
    return flat / max(float(norm), 1e-12)


class Detector:
    def __init__(self, variant="float32", threads=1, *, use_prototypes=True):
        self.variant = variant
        model = MODELS[variant]
        if not model.is_file():
            command = "python ai/detect.py --prepare" if variant == "float32" else "python ai/quantize.py"
            raise FileNotFoundError(f"Missing {model.name}. Run {command}.")
        settings = ort.SessionOptions()
        settings.intra_op_num_threads = threads
        settings.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(model), settings, providers=["CPUExecutionProvider"],
        )
        self.name = self.session.get_inputs()[0].name
        if use_prototypes:
            if not PROTOTYPES.is_file():
                raise FileNotFoundError("Run python ai/detect.py --prepare to build reference classes.")
            self.prototypes = np.load(PROTOTYPES, allow_pickle=False)

    def pre(self, frame):
        """Convert an already selected region from BGR to the ImageNet input."""
        h, w = frame.shape[:2]
        factor = 256 / min(h, w)
        small = cv2.resize(frame, (round(w * factor), round(h * factor)),
                           interpolation=cv2.INTER_AREA if factor < 1 else cv2.INTER_LINEAR)
        y, x = (small.shape[0] - 224) // 2, (small.shape[1] - 224) // 2
        rgb = cv2.cvtColor(small[y:y+224, x:x+224], cv2.COLOR_BGR2RGB)
        normalized = (rgb.astype(np.float32) / 255 - RGB_MEAN) / RGB_STD
        return np.ascontiguousarray(normalized.transpose(2, 0, 1)[None])

    def infer(self, image):
        return self.session.run(None, {self.name: image})[0]

    def post(self, output):
        scores = self.prototypes @ unit(output)
        return int(scores.argmax()), float(abs(scores[1] - scores[0]))

    def __call__(self, frame):
        return self.post(self.infer(self.pre(frame)))


def prepare():
    download_model()
    det = Detector("float32", use_prototypes=False)
    prototypes = []
    for group in REFERENCES.values():
        vectors = [unit(det.infer(det.pre(patch))) for patch in read_regions(group)]
        prototypes.append(unit(np.mean(vectors, axis=0)))
    np.save(PROTOTYPES, np.stack(prototypes), allow_pickle=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true", help="Download and build the local references.")
    parser.add_argument("--model", choices=MODELS, default="float32")
    args = parser.parse_args()
    if args.prepare:
        prepare()
    det = Detector(args.model)
    for tensor in det.session.get_inputs() + det.session.get_outputs():
        print(tensor.name, tensor.shape, tensor.type)
    print("Plants in 10 sampled regions:", [det(patch)[0] for patch in sample(10)])


if __name__ == "__main__":
    main()
