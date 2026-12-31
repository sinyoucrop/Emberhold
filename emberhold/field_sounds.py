"""余烬要塞独立机械环境短音色：确定性生成的 16-bit 单声道 PCM。

``field_sounds.samples()`` 返回键到样本字典的映射，键顺序固定为：
wind、crow、lava、steam、spinup、casing、charge、falling、stomp、medal、cheer、alarm。

每个样本字典与 ``emberhold.audio.synthesize_pcm`` 的输出格式兼容：
``{"sample_rate": 22050, "channels": 1, "pcm": bytes}``。
其中 ``pcm`` 为单声道 16-bit 有符号小端 PCM，可直接交给
``pygame.mixer.Sound(buffer=...)``（混音器须按相同采样率与声道数初始化），
也可以在接入 ``synthesize_pcm`` 时按事件键直接返回该字节串。
本模块只负责生成样本，不初始化混音器、不处理播放，也不修改现有事件表。
"""

import array
from functools import lru_cache
from typing import TypedDict

from .audio import (
    DEFAULT_SAMPLE_RATE,
    _chord_samples,
    _mix_layers,
    _noise_samples,
    _tone_samples,
)

SAMPLE_KEYS = (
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
    "alarm",
)
CHANNELS = 1


class Sample(TypedDict):
    """单个短音色的 PCM 描述，字段与现有合成器输出约定一致。"""

    sample_rate: int
    channels: int
    pcm: bytes


def _to_pcm(values: list[float]) -> bytes:
    """按现有合成器相同的量化与限幅规则转为 16-bit 小端 PCM。"""
    pcm = array.array("h")
    for val in values:
        pcm.append(max(-32767, min(32767, int(val * 32767))))
    return pcm.tobytes()


def _gap(seconds: float, sample_rate: int) -> list[float]:
    """生成静音间隔，用于双音节音色（鸦鸣、警报）。"""
    return [0.0] * max(1, int(sample_rate * seconds))


@lru_cache(maxsize=2)
def _render(sample_rate: int = DEFAULT_SAMPLE_RATE) -> dict[str, list[float]]:
    """按固定参数生成全部浮点样本；不读取随机数、时间或外部状态。"""
    # 风：低通噪声缓慢起伏，叠一层很轻的气流低音。
    wind = _mix_layers(
        _noise_samples(0.82, sample_rate, volume=0.075, decay=1.8, seed=1101, smooth=14),
        _noise_samples(0.62, sample_rate, volume=0.035, decay=2.8, seed=1102, smooth=26),
        _tone_samples(
            ((96.0, 78.0),),
            0.78,
            sample_rate,
            volume=0.035,
            decay=2.2,
            waveform="sine",
            harmonic=0.08,
        ),
    )

    # 乌鸦：两声低沉短促的三角波啼叫，中间留出气口。
    caw_one = _tone_samples(
        ((370.0, 300.0), (300.0, 320.0)),
        0.11,
        sample_rate,
        volume=0.085,
        decay=3.0,
        waveform="triangle",
        harmonic=0.18,
    )
    caw_two = _tone_samples(
        ((330.0, 268.0), (268.0, 288.0)),
        0.125,
        sample_rate,
        volume=0.075,
        decay=3.2,
        waveform="triangle",
        harmonic=0.14,
    )
    crow = _mix_layers(caw_one + _gap(0.045, sample_rate) + caw_two)

    # 熔岩：极低频滚动，叠一点温和的冒泡上滑。
    lava = _mix_layers(
        _noise_samples(0.78, sample_rate, volume=0.085, decay=2.0, seed=2101, smooth=18),
        _tone_samples(
            ((48.0, 44.0), (44.0, 40.0)),
            0.74,
            sample_rate,
            volume=0.115,
            decay=2.4,
            waveform="sine",
            harmonic=0.10,
        ),
        _tone_samples(
            ((86.0, 70.0),),
            0.50,
            sample_rate,
            volume=0.045,
            decay=3.4,
            waveform="triangle",
            harmonic=0.05,
        ),
    )

    # 蒸汽：柔化后的气流嘶声，配一条很轻的下行气息。
    steam = _mix_layers(
        _noise_samples(0.58, sample_rate, volume=0.085, decay=2.8, seed=3101, smooth=10),
        _noise_samples(0.36, sample_rate, volume=0.030, decay=4.0, seed=3102, smooth=22),
        _tone_samples(
            ((460.0, 360.0),),
            0.44,
            sample_rate,
            volume=0.018,
            decay=3.0,
            waveform="sine",
            harmonic=0.05,
        ),
    )

    # 蓄力：音高分段上行，叠低八度与轻微气流噪声。
    spinup = _mix_layers(
        _tone_samples(
            ((110.0, 165.0), (165.0, 247.0), (247.0, 330.0)),
            0.56,
            sample_rate,
            volume=0.085,
            decay=1.4,
            waveform="triangle",
        ),
        _tone_samples(
            ((220.0, 330.0), (330.0, 494.0), (494.0, 660.0)),
            0.56,
            sample_rate,
            volume=0.032,
            decay=1.8,
            waveform="sine",
            harmonic=0.10,
        ),
        _noise_samples(0.54, sample_rate, volume=0.025, decay=1.2, seed=4101, smooth=8),
    )

    # 弹壳：短促黄铜轻响，高频分量压低音量避免刺耳。
    casing = _mix_layers(
        _tone_samples(
            ((1480.0, 1180.0),),
            0.20,
            sample_rate,
            volume=0.052,
            decay=8.0,
            waveform="triangle",
        ),
        _tone_samples(
            ((1980.0, 1560.0),),
            0.15,
            sample_rate,
            volume=0.028,
            decay=9.5,
            waveform="sine",
            harmonic=0.08,
        ),
        _noise_samples(0.05, sample_rate, volume=0.035, decay=10.0, seed=5101, smooth=2),
    )

    # 充能：两段平滑抬升，尾音柔和收束。
    charge = _mix_layers(
        _tone_samples(
            ((196.0, 294.0), (294.0, 440.0)),
            0.42,
            sample_rate,
            volume=0.075,
            decay=1.6,
            waveform="sine",
            harmonic=0.12,
        ),
        _tone_samples(
            ((392.0, 587.0), (587.0, 880.0)),
            0.42,
            sample_rate,
            volume=0.034,
            decay=2.2,
            waveform="triangle",
            harmonic=0.08,
        ),
        _noise_samples(0.40, sample_rate, volume=0.018, decay=2.0, seed=6101, smooth=16),
    )

    # 下坠：温和的三角波滑音向下落。
    falling = _mix_layers(
        _tone_samples(
            ((620.0, 330.0), (330.0, 176.0)),
            0.32,
            sample_rate,
            volume=0.085,
            decay=2.6,
            waveform="triangle",
            harmonic=0.10,
        ),
        _noise_samples(0.20, sample_rate, volume=0.022, decay=4.0, seed=7101, smooth=9),
    )

    # 重踏：低而短的闷响，避免软方波带来的硬边。
    stomp = _mix_layers(
        _tone_samples(
            ((96.0, 52.0), (52.0, 40.0)),
            0.30,
            sample_rate,
            volume=0.155,
            decay=4.2,
            waveform="sine",
            harmonic=0.12,
        ),
        _tone_samples(
            ((190.0, 86.0),),
            0.12,
            sample_rate,
            volume=0.045,
            decay=6.0,
            waveform="triangle",
            harmonic=0.05,
        ),
        _noise_samples(0.14, sample_rate, volume=0.050, decay=7.0, seed=8101, smooth=7),
    )

    # 奖章：暖色错峰钟声和弦，音高落在中高音区但不刮耳。
    medal = _chord_samples(
        ((523.25, 0.0, 3.2), (659.25, 0.055, 3.4), (783.99, 0.11, 3.6), (1046.5, 0.165, 3.8)),
        0.48,
        sample_rate,
        volume=0.095,
    )

    # 欢呼：错峰人声感和弦叠柔化噪声，像远处人群的起伏。
    cheer = _mix_layers(
        _chord_samples(
            (
                (261.63, 0.0, 2.4),
                (329.63, 0.05, 2.6),
                (392.0, 0.10, 2.6),
                (523.25, 0.15, 2.8),
            ),
            0.64,
            sample_rate,
            volume=0.075,
        ),
        _noise_samples(0.60, sample_rate, volume=0.045, decay=2.2, seed=10101, smooth=12),
    )

    # 警报：两声温柔的下行三角波脉冲，与现有长鸣 alarm 区分。
    pulse = _tone_samples(
        ((440.0, 440.0), (440.0, 392.0)),
        0.22,
        sample_rate,
        volume=0.080,
        decay=2.6,
        waveform="triangle",
        harmonic=0.06,
    )
    alarm = _mix_layers(pulse + _gap(0.06, sample_rate) + [value * 0.88 for value in pulse])

    return {
        "wind": wind,
        "crow": crow,
        "lava": lava,
        "steam": steam,
        "spinup": spinup,
        "casing": casing,
        "charge": charge,
        "falling": falling,
        "stomp": stomp,
        "medal": medal,
        "cheer": cheer,
        "alarm": alarm,
    }


def samples() -> dict[str, Sample]:
    """返回全部独立短音色：键固定，每次调用生成逐字节相同的结果。"""
    rendered = _render(DEFAULT_SAMPLE_RATE)
    return {
        key: {
            "sample_rate": DEFAULT_SAMPLE_RATE,
            "channels": CHANNELS,
            "pcm": _to_pcm(rendered[key]),
        }
        for key in SAMPLE_KEYS
    }
