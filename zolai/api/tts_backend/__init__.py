"""TTS backends for zolai-core.

Provides real Piper ONNX voice synthesis using onnxruntime directly,
bypassing the piper-tts package (Python < 3.13 only).

Also provides MMS-TTS synthesis via transformers AutoModelForTextToSpectrogram
for models like facebook/mms-tts-ctd, facebook/mms-tts-eng, etc.

MMS-TTS needs the optional ``[ml]`` extra (torch, transformers). The base
install stays torch-free, so the mms_tts import is guarded: when torch is
missing, voice discovery simply reports no MMS voices and synthesis raises a
clear install hint instead of breaking app startup or test collection.
"""

from .piper_onnx import PiperOnnxVoice, discover_voices, synthesize_to_wav

try:
    from .mms_tts import MMSVoice, discover_mvoices, synthesize_mms
except ImportError:  # torch / transformers not installed ([ml] extra)

    class MMSVoice:  # noqa: D101 - placeholder, raises on construction
        def __init__(self, *args, **kwargs):
            # NOTE: no ``from <exc>`` chaining here: the except-block binding
            # is deleted when the block exits, so referencing it at call time
            # would raise NameError instead of the install hint below.
            raise ImportError(
                "MMS-TTS requires the [ml] extra (torch, transformers). "
                "Install with: pip install 'zolai[ml]'"
            )

    def discover_mvoices():
        """Return no MMS voices when the [ml] extra is not installed."""
        return []

    def synthesize_mms(*args, **kwargs):
        raise ImportError(
            "MMS-TTS requires the [ml] extra (torch, transformers). "
            "Install with: pip install 'zolai[ml]'"
        )

__all__ = ["PiperOnnxVoice", "synthesize_to_wav", "discover_voices",
           "MMSVoice", "synthesize_mms", "discover_mvoices"]
