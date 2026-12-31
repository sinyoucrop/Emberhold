"""轻量程序化合成音效模块。零第三方额外依赖，在无声或无头环境下自动静默降级。"""

import array
import math
import os
import time

import pygame as pg

DEFAULT_SAMPLE_RATE = 22050
MAX_SHOTS_PER_TICK = 2
SHOT_COOLDOWN_SEC = 0.045
IMPACT_COOLDOWN_SEC = 0.06
SHOT_EVENTS = frozenset({"shot_mg", "shot_sniper", "shot_mortar"})
IMPACT_EVENTS = frozenset({"kill", "kill_shadow", "kill_multi", "armor_hit", "pierce_hit"})
FIELD_EVENTS = (
    "wind",
    "crow",
    "lava",
    "steam",
    "spinup",
    "casing",
    "charge",
    "falling",
    "stomp",
    "medal",
    "cheer",
)
SOUND_EVENTS = FIELD_EVENTS + (
    "build",
    "sell",
    "shot_mg",
    "shot_sniper",
    "shot_mortar",
    "leak",
    "victory",
    "defeat",
    "click",
    "error",
    "undo",
    "wave_start",
    "select",
    "kill",
    "kill_shadow",
    "kill_multi",
    "armor_hit",
    "pierce_hit",
    "rally_horn",
    "phase_shift",
    "alarm",
    "mint",
    "stone_step",
    "furnace_vent",
    "moat",
    "pointer",
    "reload",
)


def _is_dummy_driver() -> bool:
    """无窗口或无音频驱动环境下直接跳过混音器初始化，避免测试产生副作用。"""
    return (
        os.environ.get("SDL_VIDEODRIVER", "").strip().lower() == "dummy"
        or os.environ.get("SDL_AUDIODRIVER", "").strip().lower() == "dummy"
    )


def _envelope(index: int, total: int, attack_ratio: float = 0.06, decay: float = 4.0) -> float:
    """平滑起音与指数衰减包络，消除波形首尾直流阶跃引起的爆音。"""
    if total <= 1:
        return 0.0
    pos = index / (total - 1)
    attack = min(1.0, pos / attack_ratio) if attack_ratio > 0 else 1.0
    tail = min(1.0, (1.0 - pos) / 0.08)
    return attack * tail * math.exp(-decay * pos)


def _tone_samples(
    freqs: tuple[tuple[float, float], ...],
    duration: float,
    sample_rate: int,
    *,
    volume: float = 0.25,
    decay: float = 4.5,
    waveform: str = "sine",
    harmonic: float = 0.15,
) -> list[float]:
    """按给定频率段生成单声道浮点采样序列，值域控制在 [-1, 1]。"""
    if not freqs or duration <= 0 or sample_rate <= 0:
        return []
    total = max(1, int(sample_rate * duration))
    seg_len = total / len(freqs)
    phase = 0.0
    out: list[float] = []
    for idx in range(total):
        seg_idx = min(len(freqs) - 1, int(idx / seg_len))
        seg_start = seg_idx * seg_len
        local_t = min(1.0, (idx - seg_start) / max(1.0, seg_len))
        f0, f1 = freqs[seg_idx]
        freq = f0 + (f1 - f0) * local_t
        phase += 2.0 * math.pi * freq / sample_rate
        if waveform == "triangle":
            val = (2.0 / math.pi) * math.asin(math.sin(phase))
        elif waveform == "soft_square":
            s = math.sin(phase)
            val = 0.65 * s + 0.35 * math.tanh(2.4 * s)
        else:
            val = math.sin(phase) + harmonic * math.sin(2.0 * phase)
            val /= 1.0 + harmonic
        out.append(val * volume * _envelope(idx, total, decay=decay))
    return out


def _chord_samples(
    notes: tuple[tuple[float, float, float], ...],
    duration: float,
    sample_rate: int,
    *,
    volume: float = 0.22,
) -> list[float]:
    """叠加多个错峰起音的音符，生成守波和弦或失守低音。"""
    total = max(1, int(sample_rate * duration))
    mix = [0.0] * total
    for freq, start_s, decay in notes:
        start_idx = max(0, min(total - 1, int(start_s * sample_rate)))
        span = max(1, total - start_idx)
        phase = 0.0
        for offset in range(span):
            phase += 2.0 * math.pi * freq / sample_rate
            env = _envelope(offset, span, attack_ratio=0.05, decay=decay)
            sample = (math.sin(phase) + 0.18 * math.sin(2.0 * phase)) / 1.18
            mix[start_idx + offset] += sample * env * volume
    peak = max((abs(v) for v in mix), default=0.0)
    if peak > 0.85:
        scale = 0.85 / peak
        mix = [v * scale for v in mix]
    return mix


def _noise_samples(
    duration: float,
    sample_rate: int,
    *,
    volume: float = 0.16,
    decay: float = 8.0,
    seed: int = 1337,
    smooth: int = 1,
) -> list[float]:
    """生成确定性短促噪声脉冲，用于枪口冲击与迫击炮爆破余震。"""
    if duration <= 0 or sample_rate <= 0:
        return []
    total = max(1, int(sample_rate * duration))
    state = seed & 0xFFFFFFFF
    raw: list[float] = []
    acc = 0.0
    alpha = 1.0 / max(1, smooth)
    for idx in range(total):
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        white = ((state / 0xFFFFFFFF) * 2.0) - 1.0
        acc += (white - acc) * alpha
        raw.append(acc * volume * _envelope(idx, total, attack_ratio=0.02, decay=decay))
    return raw


def _mix_layers(*layers: list[float]) -> list[float]:
    """将多条采样层叠合并平滑限幅至 [-0.88, 0.88]，防止高潮齐射削波爆音。"""
    total = max((len(layer) for layer in layers), default=0)
    if total <= 0:
        return []
    out = [0.0] * total
    for layer in layers:
        for i, v in enumerate(layer):
            out[i] += v
    peak = max((abs(v) for v in out), default=0.0)
    if peak > 0.88:
        scale = 0.88 / peak
        out = [v * scale for v in out]
    return out


def synthesize_pcm(event: str, sample_rate: int = DEFAULT_SAMPLE_RATE, channels: int = 1) -> bytes:
    """程序化生成指定事件的 16-bit 有符号小端 PCM 字节流。

    规则依据与边界条件：
    - 仅使用标准库 array/math 合成短促、不刺耳的提示音。
    - 未知事件抛出 ValueError；声道数非 1/2 时抛出 ValueError。
    """
    if channels not in (1, 2):
        raise ValueError(f"不支持的声道数: {channels!r}")
    if event in FIELD_EVENTS:
        from .field_sounds import _render

        samples = _render(sample_rate)[event]
    elif event == "rally_horn":
        samples = _mix_layers(
            _tone_samples(
                ((146, 147), (147, 220), (220, 220)), 0.42, sample_rate, volume=0.14, harmonic=0.32
            ),
            _tone_samples(((293, 294), (294, 440), (440, 440)), 0.42, sample_rate, volume=0.07),
        )
    elif event == "phase_shift":
        samples = _mix_layers(
            _tone_samples(((760, 256), (256, 1130)), 0.21, sample_rate, volume=0.07),
            _noise_samples(0.24, sample_rate, smooth=4, volume=0.13),
        )
    elif event == "alarm":
        samples = _mix_layers(
            *(
                _tone_samples(((f, f),), 0.64, sample_rate, volume=0.075, decay=4)
                for f in (330, 496, 831)
            )
        )
    elif event == "mint":
        samples = _tone_samples(
            ((1175, 1175), (1568, 1568), (2349, 2349)), 0.16, sample_rate, volume=0.105, decay=2
        )
    elif event == "stone_step":
        samples = _mix_layers(
            _tone_samples(((94, 42),), 0.12, sample_rate, volume=0.095),
            _noise_samples(0.09, sample_rate, smooth=6, volume=0.14),
        )
    elif event == "furnace_vent":
        samples = _mix_layers(
            _tone_samples(((83, 64),), 0.56, sample_rate, volume=0.038),
            _noise_samples(0.62, sample_rate, smooth=5, volume=0.064, decay=3),
        )
    elif event == "moat":
        samples = _mix_layers(
            _noise_samples(0.72, sample_rate, smooth=13, volume=0.09, decay=2),
            _tone_samples(((536, 835), (620, 1130)), 0.15, sample_rate, volume=0.018),
        )
    elif event == "pointer":
        samples = _tone_samples(((785, 614),), 0.038, sample_rate, volume=0.046)
    elif event == "reload":
        samples = _mix_layers(
            _noise_samples(0.08, sample_rate, volume=0.12),
            _tone_samples(((970, 519),), 0.085, sample_rate, volume=0.07),
        )
    elif event == "build":
        samples = _tone_samples(
            ((523.25, 523.25), (783.99, 783.99)),
            0.10,
            sample_rate,
            volume=0.26,
            decay=3.2,
            harmonic=0.18,
        )
    elif event == "sell":
        samples = _tone_samples(
            ((659.25, 587.33), (440.0, 392.0)),
            0.095,
            sample_rate,
            volume=0.22,
            decay=3.8,
            waveform="triangle",
        )
    elif event == "shot_mg":
        body = _tone_samples(
            ((1080.0, 260.0),),
            0.046,
            sample_rate,
            volume=0.18,
            decay=7.2,
            waveform="triangle",
        )
        punch = _noise_samples(0.028, sample_rate, volume=0.14, decay=11.0, seed=101, smooth=2)
        samples = _mix_layers(body, punch)
    elif event == "shot_sniper":
        rail = _tone_samples(
            ((1860.0, 420.0),),
            0.105,
            sample_rate,
            volume=0.22,
            decay=4.6,
            waveform="soft_square",
        )
        zing = _tone_samples(
            ((2480.0, 880.0),),
            0.075,
            sample_rate,
            volume=0.11,
            decay=6.2,
            waveform="sine",
        )
        crack = _noise_samples(0.032, sample_rate, volume=0.16, decay=12.0, seed=202, smooth=1)
        samples = _mix_layers(rail, zing, crack)
    elif event == "shot_mortar":
        thump = _tone_samples(
            ((136.0, 38.0),),
            0.22,
            sample_rate,
            volume=0.34,
            decay=3.2,
            waveform="soft_square",
        )
        rumble = _noise_samples(0.20, sample_rate, volume=0.22, decay=4.6, seed=303, smooth=5)
        samples = _mix_layers(thump, rumble)
    elif event == "leak":
        first = _tone_samples(
            ((260.0, 170.0),),
            0.11,
            sample_rate,
            volume=0.32,
            decay=2.4,
            waveform="soft_square",
        )
        gap = [0.0] * max(1, int(sample_rate * 0.028))
        second = _tone_samples(
            ((215.0, 138.0),),
            0.14,
            sample_rate,
            volume=0.34,
            decay=2.2,
            waveform="soft_square",
        )
        alarm = _chord_samples(
            ((520.0, 0.0, 4.5), (415.0, 0.13, 3.8)),
            0.28,
            sample_rate,
            volume=0.18,
        )
        samples = _mix_layers(first + gap + second, alarm)
    elif event == "victory":
        samples = _chord_samples(
            ((392.0, 0.0, 2.5), (493.88, 0.07, 2.6), (587.33, 0.14, 2.8), (783.99, 0.21, 3.0)),
            0.46,
            sample_rate,
            volume=0.24,
        )
    elif event == "defeat":
        samples = _chord_samples(
            ((293.66, 0.0, 2.2), (261.63, 0.11, 2.2), (196.0, 0.22, 2.0)),
            0.48,
            sample_rate,
            volume=0.24,
        )
    elif event == "click":
        samples = _tone_samples(
            ((740.0, 560.0),),
            0.032,
            sample_rate,
            volume=0.14,
            decay=6.5,
            waveform="sine",
            harmonic=0.05,
        )
    elif event == "error":
        samples = _tone_samples(
            ((220.0, 165.0), (165.0, 130.0)),
            0.11,
            sample_rate,
            volume=0.22,
            decay=4.4,
            waveform="triangle",
        )
    elif event == "undo":
        samples = _tone_samples(
            ((587.33, 440.0),),
            0.08,
            sample_rate,
            volume=0.18,
            decay=4.2,
            waveform="sine",
            harmonic=0.10,
        )
    elif event == "wave_start":
        samples = _chord_samples(
            ((329.63, 0.0, 3.0), (440.0, 0.05, 3.0), (659.25, 0.10, 3.2)),
            0.28,
            sample_rate,
            volume=0.22,
        )
    elif event == "select":
        samples = _tone_samples(
            ((880.0, 680.0),),
            0.026,
            sample_rate,
            volume=0.12,
            decay=7.5,
            waveform="sine",
            harmonic=0.05,
        )
    elif event == "kill":
        pop = _tone_samples(
            ((620.0, 980.0),),
            0.068,
            sample_rate,
            volume=0.19,
            decay=5.2,
            waveform="triangle",
        )
        snap = _noise_samples(0.024, sample_rate, volume=0.11, decay=13.0, seed=404, smooth=2)
        samples = _mix_layers(pop, snap)
    elif event == "kill_shadow":
        samples = _chord_samples(
            ((659.25, 0.0, 4.2), (987.77, 0.035, 3.8), (1318.5, 0.075, 3.4)),
            0.22,
            sample_rate,
            volume=0.21,
        )
    elif event == "kill_multi":
        chime = _chord_samples(
            ((587.33, 0.0, 4.6), (880.0, 0.03, 4.2), (1174.66, 0.06, 3.6)),
            0.18,
            sample_rate,
            volume=0.22,
        )
        pop = _noise_samples(0.025, sample_rate, volume=0.12, decay=12.0, seed=505, smooth=2)
        samples = _mix_layers(chime, pop)
    elif event == "armor_hit":
        samples = _tone_samples(
            ((1420.0, 1180.0),),
            0.042,
            sample_rate,
            volume=0.14,
            decay=9.0,
            waveform="triangle",
        )
    elif event == "pierce_hit":
        samples = _tone_samples(
            ((1760.0, 1040.0), (1320.0, 880.0)),
            0.062,
            sample_rate,
            volume=0.17,
            decay=6.5,
            waveform="sine",
            harmonic=0.22,
        )
    else:
        raise ValueError(f"未知音效事件: {event!r}")

    pcm = array.array("h")
    for val in samples:
        clamped = max(-32767, min(32767, int(val * 32767)))
        pcm.append(clamped)
        if channels == 2:
            pcm.append(clamped)
    return pcm.tobytes()


def _clamp_volume(volume: float) -> float:
    """将输入音量钳制到 [0.0, 1.0]；非有限数值或布尔值抛出 ValueError。"""
    if (
        isinstance(volume, bool)
        or not isinstance(volume, (int, float))
        or not math.isfinite(volume)
    ):
        raise ValueError(f"音量必须是有限数值: {volume!r}")
    return max(0.0, min(1.0, float(volume)))


class SoundBank:
    """管理程序化音效、全局音量、静音开关与同拍防爆音节流。

    在 dummy 驱动、无音频设备或混音器初始化失败时静默降级为 no-op，
    保证桌面端与无窗口测试环境都不会因音频子系统异常而中断。
    """

    def __init__(self, *, muted: bool = False, volume: float = 0.8):
        """创建音效库；默认静音时延迟初始化混音器，减少无声启动开销。"""
        self.muted = bool(muted)
        self.volume = _clamp_volume(volume)
        self.enabled = False
        self._initialized = False
        self._sounds: dict[str, pg.mixer.Sound] = {}
        self._last_shot_tick: int | None = None
        self._tick_shot_counts: dict[str, int] = {}
        self._tick_shots_total = 0
        self._last_shot_time: dict[str, float] = {}
        if not self.muted:
            self._ensure_ready()

    def _ensure_ready(self) -> bool:
        """安全初始化 pygame.mixer 并缓存合成 Sound 对象，失败后不再重试。"""
        if self._initialized:
            return self.enabled
        self._initialized = True
        if _is_dummy_driver():
            self.enabled = False
            return False
        try:
            init_info = pg.mixer.get_init()
            if init_info is None:
                pg.mixer.init(frequency=DEFAULT_SAMPLE_RATE, size=-16, channels=1, buffer=512)
                init_info = pg.mixer.get_init()
            if init_info is None:
                return False
            sample_rate, fmt, channels = init_info
            if fmt != -16 or channels not in (1, 2):
                return False
            sounds: dict[str, pg.mixer.Sound] = {}
            for event in SOUND_EVENTS:
                raw = synthesize_pcm(event, sample_rate=sample_rate, channels=channels)
                sound = pg.mixer.Sound(buffer=raw)
                sound.set_volume(self.volume)
                sounds[event] = sound
            self._sounds = sounds
            self.enabled = True
            return True
        except (pg.error, OSError, ValueError):
            self._sounds = {}
            self.enabled = False
            return False

    def set_volume(self, volume: float) -> float:
        """设置全局音量（钳制至 0.0..1.0），并同步更新所有已缓存音效对象。"""
        self.volume = _clamp_volume(volume)
        for sound in self._sounds.values():
            try:
                sound.set_volume(self.volume)
            except pg.error:
                pass
        return self.volume

    def toggle_mute(self) -> bool:
        """切换静音状态并返回切换后的布尔值（True 表示已静音）。"""
        self.muted = not self.muted
        if not self.muted:
            self._ensure_ready()
        return self.muted

    def reset_playback(self) -> None:
        """重置回放节流计数，确保重新回放第 0 拍时音效可正常触发。"""
        self._last_shot_tick = None
        self._tick_shot_counts.clear()
        self._tick_shots_total = 0

    def _allow_shot(self, event: str, tick: int | None) -> bool:
        """对同拍或极短时间内的重复开火事件限流，防止多塔齐射叠加爆音。"""
        if tick is not None:
            if tick != self._last_shot_tick:
                self._last_shot_tick = tick
                self._tick_shot_counts.clear()
                self._tick_shots_total = 0
            if (
                self._tick_shot_counts.get(event, 0) >= 1
                or self._tick_shots_total >= MAX_SHOTS_PER_TICK
            ):
                return False
            self._tick_shot_counts[event] = self._tick_shot_counts.get(event, 0) + 1
            self._tick_shots_total += 1
            return True
        now = time.monotonic()
        if now - self._last_shot_time.get(event, -1.0) < SHOT_COOLDOWN_SEC:
            return False
        self._last_shot_time[event] = now
        return True

    def play(self, event: str, *, tick: int | None = None) -> bool:
        """播放指定音效事件；静音、降级、未知事件或触发节流时安全返回 False。"""
        if self.muted or event not in SOUND_EVENTS:
            return False
        if not self._ensure_ready():
            return False
        sound = self._sounds.get(event)
        if sound is None:
            return False
        if event in SHOT_EVENTS and not self._allow_shot(event, tick):
            return False
        if event in IMPACT_EVENTS:
            now = time.monotonic()
            if now - self._last_shot_time.get(event, -1.0) < IMPACT_COOLDOWN_SEC:
                return False
            self._last_shot_time[event] = now
        try:
            sound.play()
            return True
        except pg.error:
            return False
