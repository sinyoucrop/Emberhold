"""原创程序化像素中世纪分层环境音乐（pygame.mixer），支持无窗口与无声降级。

设计要点：
- 所有旋律、和声与鼓点均由本模块用纯数学合成，不读取音频素材、不依赖随机数，
  同采样率与声道数下输出逐字节确定。
- 四个旋律情绪（calm / battle / win / loss）、五套鼓组（calm / battle / war / win / loss）
  与一层持续铺底和声共同构成八种场景的氛围；切换场景时各层增益按时间常数平滑过渡，
  鼓组在旧通道淡出的同时于新通道淡入。
- 缓冲区在后台线程生成，update() 只做常数规模的状态更新与混音通道音量写入，
  不会等待合成、不会阻塞游戏主循环。
- 只占用自己预留的混音通道；不修改已有 SoundBank，不调用 pygame.mixer.quit()。
"""

from __future__ import annotations

import array
import math
import sys
import threading

import pygame as pg

SCENES: tuple[str, ...] = (
    "title",
    "prep",
    "plan",
    "battle",
    "final",
    "danger",
    "win",
    "loss",
)

DEFAULT_SAMPLE_RATE = 22050
RESERVED_CHANNELS = 6
MIN_TOTAL_CHANNELS = 16

_TAU = 2.0 * math.pi
_SILENCE_EPS = 0.002

# 场景混音表：(铺底和声, 旋律情绪, 旋律增益, 鼓组, 鼓组增益)
_SCENE_MIX: dict[str, tuple[float, str, float, str, float]] = {
    "title": (0.50, "calm", 0.55, "calm", 0.30),
    "prep": (0.52, "calm", 0.38, "calm", 0.18),
    "plan": (0.50, "calm", 0.44, "calm", 0.12),
    "battle": (0.35, "battle", 0.58, "battle", 0.70),
    "final": (0.35, "battle", 0.68, "war", 0.85),
    "danger": (0.34, "battle", 0.42, "war", 0.92),
    "win": (0.42, "win", 0.78, "win", 0.62),
    "loss": (0.46, "loss", 0.60, "loss", 0.24),
}

_GROUP_TAU = {"pad": 0.90, "melody": 0.55, "drums": 0.38}
_GROUP_PAN = {"pad": 0.50, "melody": 0.42, "drums": 0.56}

# 柔和音色参数：分音（倍频, 权重）、起音/释音秒数、衰减强度、轻微颤音。
_TONE_VOICES: dict[str, dict[str, object]] = {
    "flute": {
        "partials": ((1.0, 1.0), (2.0, 0.26), (3.0, 0.08)),
        "attack": 0.035,
        "release": 0.07,
        "decay": 1.1,
        "tremolo": 0.07,
        "tremolo_rate": 5.0,
    },
    "lute": {
        "partials": ((1.0, 1.0), (2.0, 0.42), (3.0, 0.18), (4.0, 0.08)),
        "attack": 0.004,
        "release": 0.045,
        "decay": 3.0,
    },
    "bell": {
        "partials": ((1.0, 1.0), (2.01, 0.42), (3.02, 0.16)),
        "attack": 0.003,
        "release": 0.06,
        "decay": 2.4,
    },
    "pad": {
        "partials": ((1.0, 1.0), (1.5, 0.30), (2.0, 0.14)),
        "attack": 0.28,
        "release": 0.32,
        "decay": 0.25,
    },
}

# 原创旋律谱：每个事件为 (起始拍, MIDI 音高, 时长拍数, 振幅)，D 多利亚/小调色彩。
_MELODY_SPECS: dict[str, dict[str, object]] = {
    "calm": {
        "bpm": 96.0,
        "beats": 8,
        "events": (
            (
                "flute",
                (
                    (0.0, 69, 1.0, 0.46),
                    (1.0, 72, 0.45, 0.42),
                    (1.5, 74, 0.45, 0.46),
                    (2.0, 72, 0.9, 0.42),
                    (3.0, 69, 0.9, 0.40),
                    (4.0, 67, 0.9, 0.40),
                    (5.0, 69, 0.45, 0.40),
                    (5.5, 67, 0.45, 0.38),
                    (6.0, 65, 0.9, 0.40),
                    (7.0, 64, 0.85, 0.38),
                ),
            ),
            (
                "lute",
                (
                    (0.0, 50, 1.0, 0.26),
                    (0.5, 57, 0.5, 0.20),
                    (1.0, 62, 0.5, 0.19),
                    (1.5, 65, 0.5, 0.18),
                    (2.0, 50, 1.0, 0.24),
                    (2.5, 57, 0.5, 0.19),
                    (3.0, 62, 0.5, 0.18),
                    (3.5, 65, 0.5, 0.17),
                    (4.0, 48, 1.0, 0.24),
                    (4.5, 55, 0.5, 0.19),
                    (5.0, 60, 0.5, 0.18),
                    (5.5, 64, 0.5, 0.17),
                    (6.0, 53, 1.0, 0.23),
                    (6.5, 60, 0.5, 0.18),
                    (7.0, 65, 0.5, 0.18),
                    (7.5, 64, 0.45, 0.16),
                ),
            ),
        ),
    },
    "battle": {
        "bpm": 108.0,
        "beats": 8,
        "events": (
            (
                "flute",
                (
                    (0.0, 74, 0.72, 0.50),
                    (0.72, 72, 0.26, 0.44),
                    (1.0, 69, 0.88, 0.48),
                    (2.0, 69, 0.45, 0.44),
                    (2.5, 71, 0.45, 0.46),
                    (3.0, 72, 0.88, 0.48),
                    (4.0, 74, 0.45, 0.50),
                    (4.5, 76, 0.45, 0.52),
                    (5.0, 74, 0.88, 0.48),
                    (6.0, 72, 0.45, 0.46),
                    (6.5, 71, 0.45, 0.44),
                    (7.0, 69, 0.86, 0.46),
                ),
            ),
            (
                "lute",
                (
                    (0.0, 50, 0.95, 0.28),
                    (0.5, 57, 0.45, 0.18),
                    (1.0, 62, 0.45, 0.18),
                    (1.5, 57, 0.45, 0.16),
                    (2.0, 50, 0.95, 0.26),
                    (2.5, 57, 0.45, 0.18),
                    (3.0, 62, 0.45, 0.18),
                    (3.5, 57, 0.45, 0.16),
                    (4.0, 50, 0.95, 0.27),
                    (4.5, 57, 0.45, 0.18),
                    (5.0, 60, 0.45, 0.18),
                    (5.5, 57, 0.45, 0.16),
                    (6.0, 55, 0.95, 0.25),
                    (6.5, 60, 0.45, 0.18),
                    (7.0, 62, 0.45, 0.18),
                    (7.5, 57, 0.4, 0.15),
                ),
            ),
        ),
    },
    "win": {
        "bpm": 104.0,
        "beats": 4,
        "events": (
            (
                "flute",
                (
                    (0.0, 74, 0.45, 0.52),
                    (0.5, 78, 0.45, 0.54),
                    (1.0, 81, 0.85, 0.58),
                    (2.0, 83, 0.45, 0.54),
                    (2.5, 81, 0.45, 0.50),
                    (3.0, 78, 0.45, 0.48),
                    (3.5, 81, 0.4, 0.50),
                ),
            ),
            (
                "lute",
                (
                    (0.0, 50, 0.85, 0.28),
                    (1.0, 57, 0.85, 0.24),
                    (2.0, 55, 0.85, 0.24),
                    (3.0, 57, 0.85, 0.24),
                ),
            ),
            (
                "bell",
                (
                    (1.0, 86, 0.75, 0.20),
                    (2.0, 83, 0.7, 0.16),
                    (3.5, 86, 0.4, 0.14),
                ),
            ),
        ),
    },
    "loss": {
        "bpm": 72.0,
        "beats": 8,
        "events": (
            (
                "flute",
                (
                    (0.0, 69, 1.35, 0.40),
                    (1.5, 67, 0.45, 0.36),
                    (2.0, 65, 1.75, 0.38),
                    (4.0, 64, 1.35, 0.36),
                    (5.5, 62, 0.45, 0.34),
                    (6.0, 60, 1.8, 0.36),
                ),
            ),
            (
                "lute",
                (
                    (0.0, 50, 1.9, 0.24),
                    (2.0, 45, 1.9, 0.22),
                    (4.0, 53, 1.9, 0.22),
                    (6.0, 48, 1.85, 0.22),
                ),
            ),
            (
                "bell",
                (
                    (2.0, 77, 0.8, 0.10),
                    (6.0, 72, 0.8, 0.09),
                ),
            ),
        ),
    },
}

# 铺底和声：Dm - C - Dm - Am，每拍 96 BPM、共 8 拍，首尾包络归零以便无缝循环。
_PAD_BPM = 96.0
_PAD_BEATS = 8
_PAD_CHORDS: tuple[tuple[float, float, tuple[int, ...]], ...] = (
    (0.0, 1.95, (50, 57, 62, 65)),
    (2.0, 1.95, (48, 55, 60, 64)),
    (4.0, 1.95, (50, 57, 62, 65)),
    (6.0, 1.95, (45, 52, 57, 60)),
)

# 鼓组谱：每个击点为 (拍位置, 鼓型, 振幅)。
_DRUM_SPECS: dict[str, dict[str, object]] = {
    "calm": {
        "bpm": 96.0,
        "beats": 4,
        "hits": (
            (0.0, "frame", 0.55),
            (1.5, "shaker", 0.13),
            (2.0, "frame", 0.40),
            (3.5, "shaker", 0.11),
        ),
    },
    "battle": {
        "bpm": 96.0,
        "beats": 4,
        "hits": (
            (0.0, "frame", 0.82),
            (0.5, "shaker", 0.13),
            (1.0, "tabor", 0.46),
            (1.5, "frame", 0.34),
            (1.5, "shaker", 0.13),
            (2.0, "frame", 0.70),
            (2.5, "shaker", 0.13),
            (3.0, "tabor", 0.50),
            (3.5, "frame", 0.36),
            (3.5, "shaker", 0.13),
        ),
    },
    "war": {
        "bpm": 96.0,
        "beats": 4,
        "hits": (
            (0.0, "frame", 0.90),
            (0.5, "tabor", 0.48),
            (0.5, "shaker", 0.16),
            (1.0, "frame", 0.48),
            (1.5, "tabor", 0.56),
            (1.5, "shaker", 0.16),
            (2.0, "frame", 0.82),
            (2.5, "tabor", 0.50),
            (2.5, "shaker", 0.16),
            (3.0, "frame", 0.52),
            (3.5, "tabor", 0.60),
            (3.5, "shaker", 0.16),
            (3.75, "frame", 0.34),
        ),
    },
    "win": {
        "bpm": 104.0,
        "beats": 4,
        "hits": (
            (0.0, "frame", 0.78),
            (0.5, "tabor", 0.30),
            (0.5, "shaker", 0.12),
            (1.0, "tabor", 0.54),
            (1.5, "tabor", 0.36),
            (1.5, "shaker", 0.12),
            (2.0, "frame", 0.68),
            (2.5, "tabor", 0.30),
            (2.5, "shaker", 0.12),
            (3.0, "tabor", 0.54),
            (3.5, "tabor", 0.42),
            (3.5, "shaker", 0.12),
        ),
    },
    "loss": {
        "bpm": 72.0,
        "beats": 8,
        "hits": (
            (0.0, "frame", 0.46),
            (4.0, "frame", 0.34),
        ),
    },
}

_SOUND_KEYS: tuple[str, ...] = (
    "pad",
    "melody_calm",
    "melody_battle",
    "melody_win",
    "melody_loss",
    "drums_calm",
    "drums_battle",
    "drums_war",
    "drums_win",
    "drums_loss",
)

_PCM_CACHE: dict[tuple[str, int, int], bytes] = {}
_CACHE_LOCK = threading.Lock()


def _hz(midi: int) -> float:
    """十二平均律：MIDI 音高换算为频率（A4 = 69 = 440Hz）。"""
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


def _add_tone(
    buf: list[float],
    sample_rate: int,
    start_s: float,
    dur_s: float,
    midi: int,
    amp: float,
    voice: str,
) -> None:
    """向单声道浮点缓冲叠加一个带包络的合成音符。"""
    total = len(buf)
    start = int(round(start_s * sample_rate))
    n = min(total - start, max(1, int(dur_s * sample_rate)))
    if n <= 0 or start < 0:
        return
    spec = _TONE_VOICES[voice]
    partials = spec["partials"]
    attack = max(1, min(n, int(float(spec["attack"]) * sample_rate)))
    release = max(1, min(n, int(float(spec["release"]) * sample_rate)))
    decay = float(spec["decay"])
    tremolo = float(spec.get("tremolo", 0.0))
    tremolo_rate = float(spec.get("tremolo_rate", 5.0))
    base_phase = _TAU * _hz(midi)
    for i in range(n):
        if i < attack:
            env = i / attack
        elif i > n - release:
            env = (n - i) / release
        else:
            env = 1.0
        pos = i / n
        env *= math.exp(-decay * pos)
        if tremolo:
            env *= 1.0 + tremolo * math.sin(_TAU * tremolo_rate * i / sample_rate)
        phase = base_phase * i / sample_rate
        sample = 0.0
        for mult, weight in partials:
            sample += weight * math.sin(phase * mult)
        buf[start + i] += sample * env * amp


def _add_drum(buf: list[float], sample_rate: int, kind: str, start_s: float, amp: float) -> None:
    """向缓冲叠加确定性鼓点：框鼓、小鼓或沙锤（线性同余噪声，无随机状态）。"""
    start = int(round(start_s * sample_rate))
    total = len(buf)
    if start < 0 or start >= total:
        return
    state = (0x9E3779B9 ^ start) & 0xFFFFFFFF

    def next_white() -> float:
        nonlocal state
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        return state / 2147483647.5 - 1.0

    if kind == "shaker":
        n = min(total - start, max(1, int(0.09 * sample_rate)))
        attack = max(1, int(0.004 * sample_rate))
        previous = 0.0
        for i in range(n):
            white = next_white()
            high = white - previous
            previous = white
            t = i / sample_rate
            env = math.exp(-55.0 * t)
            if i < attack:
                env *= i / attack
            tail = min(1.0, (n - i) / max(1.0, 0.004 * sample_rate))
            buf[start + i] += high * env * tail * amp * 0.5
        return

    if kind == "frame":
        pitch_high, pitch_low, glide, decay, dur, noise_amp = 155.0, 62.0, 0.032, 11.5, 0.36, 0.16
    elif kind == "tabor":
        pitch_high, pitch_low, glide, decay, dur, noise_amp = 265.0, 118.0, 0.018, 19.0, 0.18, 0.22
    else:
        return
    n = min(total - start, max(1, int(dur * sample_rate)))
    attack = max(1, int(0.003 * sample_rate))
    phase = 0.0
    for i in range(n):
        t = i / sample_rate
        freq = pitch_low + (pitch_high - pitch_low) * math.exp(-t / glide)
        phase += _TAU * freq / sample_rate
        white = next_white()
        env = math.exp(-decay * t)
        if i < attack:
            env *= i / attack
        tail = min(1.0, (n - i) / max(1.0, 0.012 * sample_rate))
        sample = math.sin(phase) + noise_amp * white * math.exp(-t * 42.0)
        buf[start + i] += sample * env * tail * amp * 0.6


def _soft_limit(buf: list[float], limit: float) -> list[float]:
    """仅在峰值超过阈值时整体缩放，保持层内动态并避免削波。"""
    peak = max((abs(v) for v in buf), default=0.0)
    if peak > limit and peak > 0.0:
        scale = limit / peak
        return [v * scale for v in buf]
    return buf


def _render_pad(sample_rate: int) -> list[float]:
    beat = 60.0 / _PAD_BPM
    buf = [0.0] * int(round(beat * _PAD_BEATS * sample_rate))
    for start_beat, dur_beats, mids in _PAD_CHORDS:
        for index, midi in enumerate(mids):
            amp = 0.095 - 0.008 * index
            _add_tone(
                buf,
                sample_rate,
                start_beat * beat,
                dur_beats * beat,
                midi,
                amp,
                "pad",
            )
    return _soft_limit(buf, 0.86)


def _render_melody(name: str, sample_rate: int) -> list[float]:
    spec = _MELODY_SPECS[name]
    beat = 60.0 / float(spec["bpm"])
    buf = [0.0] * int(round(beat * int(spec["beats"]) * sample_rate))
    for voice, events in spec["events"]:
        for start_beat, midi, dur_beats, amp in events:
            _add_tone(buf, sample_rate, start_beat * beat, dur_beats * beat, midi, amp, voice)
    return _soft_limit(buf, 0.86)


def _render_drums(name: str, sample_rate: int) -> list[float]:
    spec = _DRUM_SPECS[name]
    beat = 60.0 / float(spec["bpm"])
    buf = [0.0] * int(round(beat * int(spec["beats"]) * sample_rate))
    for start_beat, kind, amp in spec["hits"]:
        _add_drum(buf, sample_rate, kind, start_beat * beat, amp)
    return _soft_limit(buf, 0.88)


def _synthesize_loop(key: str, sample_rate: int) -> list[float]:
    """生成指定层的单声道浮点循环缓冲；未知键抛出 ValueError。"""
    if key == "pad":
        return _render_pad(sample_rate)
    if key.startswith("melody_"):
        return _render_melody(key[len("melody_") :], sample_rate)
    if key.startswith("drums_"):
        return _render_drums(key[len("drums_") :], sample_rate)
    raise ValueError(f"未知音乐层: {key!r}")


def _pan_scales(pan: float) -> tuple[float, float]:
    """返回保持中置满幅的双声道平衡系数。"""
    if pan <= 0.5:
        return 1.0, max(0.0, 2.0 * pan)
    return max(0.0, 2.0 * (1.0 - pan)), 1.0


def _synthesize_pcm(key: str, sample_rate: int, channels: int) -> bytes:
    """把单声道循环缓冲转为与混音器匹配的 16 位有符号 PCM 字节流。"""
    mono = _synthesize_loop(key, sample_rate)
    group = key.split("_", 1)[0]
    left, right = _pan_scales(_GROUP_PAN.get(group, 0.5))
    out = array.array("h")
    append = out.append
    for sample in mono:
        clamped = 1.0 if sample > 1.0 else (-1.0 if sample < -1.0 else sample)
        value = int(clamped * 32767.0)
        if channels == 2:
            append(int(value * left))
            append(int(value * right))
        else:
            append(value)
    if sys.byteorder == "big":
        out.byteswap()
    return out.tobytes()


def _cached_pcm(key: str, sample_rate: int, channels: int) -> bytes:
    """按（层, 采样率, 声道数）缓存合成结果，多个 Score 实例共享且不重复计算。"""
    cache_key = (key, sample_rate, channels)
    with _CACHE_LOCK:
        raw = _PCM_CACHE.get(cache_key)
        if raw is None:
            raw = _synthesize_pcm(key, sample_rate, channels)
            _PCM_CACHE[cache_key] = raw
        return raw


class _Slot:
    """单个音乐层的播放状态：淡入淡出增益、声道与声像。"""

    __slots__ = (
        "key",
        "sound_key",
        "group",
        "tau",
        "left",
        "right",
        "channel",
        "channel_index",
        "gain",
        "applied",
    )

    def __init__(self, key: str, sound_key: str, group: str) -> None:
        self.key = key
        self.sound_key = sound_key
        self.group = group
        self.tau = _GROUP_TAU[group]
        self.left, self.right = _pan_scales(_GROUP_PAN[group])
        self.channel: pg.mixer.Channel | None = None
        self.channel_index = -1
        self.gain = 0.0
        self.applied = -1.0


class Score:
    """分层环境音乐播放器：无参构造，每帧调用 update()，结束调用 close()。

    - scene 取 SCENES 八种之一；未知场景被忽略并保持当前场景。
    - volume 钳制到 [0.0, 1.0]；0.0 表示静音（暂停自有通道并等待恢复）。
    - dt 为秒数，非有限或负值按 0 处理；层增益按指数时间常数平滑趋近目标。
    - 音频设备不可用、格式不支持或合成失败时自动降级为无声模式，绝不抛出异常。
    """

    def __init__(self) -> None:
        self._scene = "title"
        self._volume = 0.8
        self._closed = False
        self._cancelled = threading.Event()
        self._done = threading.Event()
        self._state_lock = threading.Lock()
        self._ready = False
        self._error = ""
        self._sample_rate = 0
        self._channels = 0
        self._sounds: dict[str, pg.mixer.Sound] = {}
        self._slots: dict[str, _Slot] = {
            "pad": _Slot("pad", "pad", "pad"),
        }
        for variant in _MELODY_SPECS:
            self._slots[f"melody:{variant}"] = _Slot(
                f"melody:{variant}", f"melody_{variant}", "melody"
            )
        for variant in _DRUM_SPECS:
            self._slots[f"drums:{variant}"] = _Slot(f"drums:{variant}", f"drums_{variant}", "drums")
        self._free_channels: list[int] = []
        self._paused = False
        self._worker_thread = threading.Thread(
            target=self._prepare, name="emberhold-score", daemon=True
        )
        self._worker_thread.start()

    @property
    def scene(self) -> str:
        """当前场景名。"""
        return self._scene

    @property
    def volume(self) -> float:
        """当前主音量（0.0..1.0）。"""
        return self._volume

    @property
    def ready(self) -> bool:
        """音频缓冲与混音通道是否已就绪。"""
        return self._ready

    @property
    def silent(self) -> bool:
        """此刻是否处于无声状态（未就绪、已关闭或音量为 0）。"""
        return self._closed or not self._ready or self._volume <= 0.0

    @property
    def error(self) -> str:
        """降级为无声模式时的原因描述（正常时为空字符串）。"""
        return self._error

    def layer_levels(self) -> dict[str, float]:
        """返回各层当前淡入淡出增益（供调试与测试观测，不触发混音操作）。"""
        return {key: slot.gain for key, slot in self._slots.items()}

    def active_layers(self) -> tuple[str, ...]:
        """返回当前已占用混音通道的层键。"""
        return tuple(sorted(key for key, slot in self._slots.items() if slot.channel is not None))

    def _prepare(self) -> None:
        """后台线程：初始化混音器、合成或读取缓存、创建 Sound 并预留通道。"""
        try:
            if self._cancelled.is_set():
                return
            info = pg.mixer.get_init()
            if info is None:
                pg.mixer.init(frequency=DEFAULT_SAMPLE_RATE, size=-16, channels=2, buffer=512)
                info = pg.mixer.get_init()
            if info is None:
                raise pg.error("audio mixer unavailable")
            sample_rate, fmt, channels = int(info[0]), int(info[1]), int(info[2])
            if fmt != -16 or channels not in (1, 2) or sample_rate <= 0:
                raise ValueError(f"unsupported mixer format: {info!r}")
            sounds: dict[str, pg.mixer.Sound] = {}
            for sound_key in _SOUND_KEYS:
                if self._cancelled.is_set():
                    return
                raw = _cached_pcm(sound_key, sample_rate, channels)
                sounds[sound_key] = pg.mixer.Sound(buffer=raw)
            if self._cancelled.is_set():
                return
            total_channels = pg.mixer.get_num_channels()
            if total_channels < MIN_TOTAL_CHANNELS:
                pg.mixer.set_num_channels(MIN_TOTAL_CHANNELS)
                total_channels = pg.mixer.get_num_channels()
            # 使用混音器高位通道：SoundBank 的 Sound.play() 从低位空闲通道起选，
            # 因此不会抢占它正在播放的低位音效，也无需修改全局通道预留位。
            base = max(0, total_channels - RESERVED_CHANNELS)
            with self._state_lock:
                if self._cancelled.is_set():
                    return
                self._free_channels = list(range(base, base + RESERVED_CHANNELS))
                self._sample_rate = sample_rate
                self._channels = channels
                self._sounds = sounds
                self._ready = True
        except Exception as exc:  # 音频是可选能力，任何失败都必须静默降级。
            self._error = str(exc)
            self._ready = False
        finally:
            self._done.set()

    @staticmethod
    def _coerce_volume(volume: object) -> float | None:
        """把合法有限音量钳制到 [0.0, 1.0]；非法值返回 None 以保持原值。"""
        try:
            value = float(volume)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value):
            return None
        if value <= 0.0:
            return 0.0
        if value >= 1.0:
            return 1.0
        return value

    @staticmethod
    def _coerce_dt(dt: object) -> float:
        """把帧间隔规范为非负有限秒数；非法或负值按 0 处理。"""
        try:
            value = float(dt)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0.0
        if not math.isfinite(value) or value <= 0.0:
            return 0.0
        return value

    def update(self, scene: str, volume: float, dt: float) -> None:
        """每帧调用：切换场景、更新平滑增益与音量；不阻塞、不分配大对象。"""
        if self._closed:
            return
        if isinstance(scene, str) and scene in _SCENE_MIX:
            self._scene = scene
        coerced = self._coerce_volume(volume)
        if coerced is not None:
            self._volume = coerced
        step = self._coerce_dt(dt)
        if not self._ready:
            return
        try:
            self._advance(step)
        except pg.error:
            self._ready = False
            self._error = "mixer stopped"
            self._stop_all_channels()

    def _advance(self, step: float) -> None:
        pad_gain, melody_variant, melody_gain, drum_variant, drum_gain = _SCENE_MIX[self._scene]
        targets: dict[str, float] = {"pad": pad_gain}
        for variant in _MELODY_SPECS:
            targets[f"melody:{variant}"] = melody_gain if variant == melody_variant else 0.0
        for variant in _DRUM_SPECS:
            targets[f"drums:{variant}"] = drum_gain if variant == drum_variant else 0.0

        # 新层在增益为 0 时起播；同组若已有两条旧层仍在淡出，先停掉最弱的一条。
        for key, target in targets.items():
            if target <= 0.0:
                continue
            slot = self._slots[key]
            if slot.channel is not None:
                continue
            if slot.group != "pad":
                active = [
                    other
                    for other in self._slots.values()
                    if other.group == slot.group and other.channel is not None and other.key != key
                ]
                while len(active) >= 2:
                    weakest = min(active, key=lambda other: other.gain)
                    self._stop_slot(weakest)
                    active.remove(weakest)
            self._start_slot(slot)

        for key, slot in self._slots.items():
            target = targets[key]
            if slot.channel is None:
                continue
            alpha = 1.0 - math.exp(-step / slot.tau) if step > 0.0 else 0.0
            slot.gain += (target - slot.gain) * alpha
            if target <= 0.0 and slot.gain < _SILENCE_EPS:
                self._stop_slot(slot)
        self._apply_volumes()

    def _start_slot(self, slot: _Slot) -> bool:
        if not self._free_channels:
            return False
        sound = self._sounds.get(slot.sound_key)
        if sound is None:
            return False
        index = self._free_channels.pop(0)
        try:
            channel = pg.mixer.Channel(index)
            if self._channels == 2:
                channel.set_volume(0.0, 0.0)
            else:
                channel.set_volume(0.0)
            channel.play(sound, loops=-1)
        except pg.error:
            self._free_channels.append(index)
            self._free_channels.sort()
            return False
        slot.channel = channel
        slot.channel_index = index
        slot.gain = 0.0
        slot.applied = -1.0
        return True

    def _stop_slot(self, slot: _Slot) -> None:
        channel = slot.channel
        if channel is not None:
            try:
                channel.stop()
            except pg.error:
                pass
            self._free_channels.append(slot.channel_index)
            self._free_channels.sort()
        slot.channel = None
        slot.channel_index = -1
        slot.gain = 0.0
        slot.applied = -1.0

    def _stop_all_channels(self) -> None:
        for slot in self._slots.values():
            self._stop_slot(slot)
        self._sounds.clear()
        self._paused = False

    def _apply_volumes(self) -> None:
        for slot in self._slots.values():
            channel = slot.channel
            if channel is None:
                continue
            effective = self._volume * slot.gain
            if effective < 0.001:
                effective = 0.0
            if abs(effective - slot.applied) <= 0.0005:
                continue
            if self._channels == 2:
                channel.set_volume(effective * slot.left, effective * slot.right)
            else:
                channel.set_volume(effective)
            slot.applied = effective
        if self._volume <= 0.0:
            for slot in self._slots.values():
                if slot.channel is not None:
                    slot.channel.pause()
            self._paused = True
        elif self._paused:
            for slot in self._slots.values():
                if slot.channel is not None:
                    slot.channel.unpause()
            self._paused = False

    def close(self) -> None:
        """停止自有通道、释放引用并取消未完成的后台合成；可重复调用且不关闭全局混音器。"""
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
            self._ready = False
            self._cancelled.set()
            for slot in self._slots.values():
                self._stop_slot(slot)
            self._sounds.clear()
            self._paused = False
        thread = getattr(self, "_worker_thread", None)
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=0.15)

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
