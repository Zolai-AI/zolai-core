"""TTS backends for zolai-core.

Provides real Piper ONNX voice synthesis using onnxruntime directly,
bypassing the piper-tts package (Python < 3.13 only).

Also provides MMS-TTS synthesis via transformers AutoModelForTextToSpectrogram
for models like facebook/mms-tts-ctd, facebook/mms-tts-eng, etc.
"""

from .piper_onnx import PiperOnnxVoice, synthesize_to_wav, discover_voices
from .mms_tts import MMSVoice, discover_mvoices, synthesize_mms

__all__ = ["PiperOnnxVoice", "synthesize_to_wav", "discover_voices",
           "MMSVoice", "synthesize_mms", "discover_mvoices"]
