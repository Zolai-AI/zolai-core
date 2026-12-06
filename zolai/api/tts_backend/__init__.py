"""TTS backends for zolai-core.

Provides real Piper ONNX voice synthesis using onnxruntime directly,
bypassing the piper-tts package (Python <3.13 only).
"""

from .piper_onnx import PiperOnnxVoice, synthesize_to_wav, discover_voices

__all__ = ["PiperOnnxVoice", "synthesize_to_wav", "discover_voices"]
