"""Statically quantize MobileNetV2 with 100 video regions excluded from evaluation."""

import onnx
from onnxruntime.quantization import (
    CalibrationDataReader, QuantFormat, QuantType, quantize_static,
)
from onnxruntime.quantization.shape_inference import quant_pre_process

from detect import DATA, MODELS, Detector, sample


class Reader(CalibrationDataReader):
    def __init__(self, detector, frames):
        self.name = detector.name
        self.data = iter([detector.pre(frame) for frame in frames])

    def get_next(self):
        tensor = next(self.data, None)
        return None if tensor is None else {self.name: tensor}


def main():
    det = Detector("float32", use_prototypes=False)
    clean_model = DATA / "mobilenetv2-shapes.onnx"
    quant_pre_process(str(MODELS["float32"]), str(clean_model), skip_symbolic_shape=True)
    # QDQ needs opset 13 for per-channel scales.
    graph = onnx.version_converter.convert_version(onnx.load(clean_model), 13)
    onnx.save(graph, clean_model)
    quantize_static(
        str(clean_model), str(MODELS["int8"]),
        Reader(det, sample(100, shift=0.5, calibration=True)),
        quant_format=QuantFormat.QDQ,
        activation_type=QuantType.QInt8, weight_type=QuantType.QInt8,
        per_channel=True, op_types_to_quantize=["Conv"],
    )
    for name, path in MODELS.items():
        print(f"{name}: {path.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
