"""Offline Japanese dialogue recognition with word timings for the live player."""

from types import SimpleNamespace

import numpy as np
from sherpa_onnx import OfflineRecognizer


class Parakeet:
    def __init__(self, folder):
        self.model = OfflineRecognizer.from_transducer(
            encoder=str(folder / "encoder.int8.onnx"),
            decoder=str(folder / "decoder.int8.onnx"),
            joiner=str(folder / "joiner.int8.onnx"),
            tokens=str(folder / "tokens.txt"),
            model_type="nemo_transducer", num_threads=4, sample_rate=16000,
        )

    def transcribe(self, pcm):
        stream = self.model.create_stream()
        stream.accept_waveform(16000, pcm)
        self.model.decode_stream(stream)
        result = stream.result
        words = [
            SimpleNamespace(word=token.replace("▁", " "), start=start, end=start+duration, probability=prob)
            for token, start, duration, prob in zip(
                result.tokens, result.timestamps, result.durations, np.exp(result.ys_log_probs), strict=True
            )
        ]
        return [SimpleNamespace(text=result.text, words=words)], "ja"
