"""Desktop model port: onnxruntime for Python runs the same model files the Android app ships.

numpy is needed only here, to hand the bytes to onnxruntime; the shared pipeline does not use it.
"""

import numpy as np

from twbill.ppocr import model_bytes


class OnnxPort:
    def __init__(self):
        self._sessions = {}

    def _session(self, name):
        if name not in self._sessions:
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.log_severity_level = 3
            self._sessions[name] = ort.InferenceSession(
                model_bytes(f"{name}.ort"), options, providers=["CPUExecutionProvider"]
            )
        return self._sessions[name]

    def run(self, name, image, shape, size):
        pixels = np.frombuffer(image, np.uint8).reshape(shape)
        output = self._session(name).run(
            None, {"image": pixels, "size": np.array(size, np.int64)}
        )[0]
        return np.ascontiguousarray(output).tobytes(), list(output.shape)
