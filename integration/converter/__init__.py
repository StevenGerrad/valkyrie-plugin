"""提供媒体、语音和网页的转换接口及可引用位置。"""

from .audio import AudioConversionError, FFmpegConfig, extract_audio
from .seaco import SeacoTranscriber
from .subtitle import SubtitleSegment, render_srt
from .webpage import WebParagraph, convert_html_to_markdown, extract_web_text
from .whisper import TranscriptionError, WhisperConfig, WhisperTranscriber

__all__ = [
    "AudioConversionError",
    "FFmpegConfig",
    "SeacoTranscriber",
    "SubtitleSegment",
    "TranscriptionError",
    "WebParagraph",
    "WhisperConfig",
    "WhisperTranscriber",
    "convert_html_to_markdown",
    "extract_audio",
    "extract_web_text",
    "render_srt",
]
