"""Discord text command mixins split from MusicBot by domain."""
from .admin import AdminCommandsMixin
from .dev import DevCommandsMixin
from .info import InfoCommandsMixin
from .playback import PlaybackCommandsMixin
from .queue import QueueCommandsMixin
from .voice import VoiceCommandsMixin

__all__ = [
    "AdminCommandsMixin",
    "DevCommandsMixin",
    "InfoCommandsMixin",
    "PlaybackCommandsMixin",
    "QueueCommandsMixin",
    "VoiceCommandsMixin",
]
