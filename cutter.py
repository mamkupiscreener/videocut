"""Анализ файла и команды для ffmpeg: копирование без потерь и точный монтаж."""
import math
import os
import re
from dataclasses import dataclass, field

import av
import imageio_ffmpeg


@dataclass
class MediaInfo:
    path: str
    duration: float
    fps: float
    is_mov: bool
    is_mpeg: bool
    is_asf: bool
    b_frames: bool
    deep_color: bool  # больше 8 бит на канал (HDR с телефонов и т. п.)
    rate: str  # частота кадров для пересжатого видео, дробью
    subs: bool
    audio: list = field(default_factory=list)  # подписи звуковых дорожек
    codec: str = ""
    side: int = 0  # большая сторона кадра в точках


def _bits(stream):
    fmt = stream.codec_context.format
    return max((c.bits for c in fmt.components), default=8) if fmt else 8


def _rate(stream):
    base, average = stream.base_rate, stream.average_rate
    rate = base if base and base <= 120 else average or 25
    return str(rate)


def probe(path):
    with av.open(path) as c:
        if not c.streams.video:
            raise ValueError("В файле нет видео")
        v = c.streams.video[0]
        if c.duration:
            duration = c.duration / av.time_base
        elif v.duration:
            duration = float(v.duration * v.time_base)
        else:
            raise ValueError("Не удалось определить длительность")
        audio = []
        for i, s in enumerate(c.streams.audio, 1):
            parts = [f"Дорожка {i}"]
            name = s.metadata.get("title") or s.metadata.get("language")
            if name and name != "und":
                parts.append(name)
            parts.append(s.codec_context.name if s.codec_context else "?")
            audio.append(" · ".join(parts))
        fmt = c.format.name.split(",")
        return MediaInfo(path, duration, float(v.average_rate or 25), "mov" in fmt,
                         fmt[0] in ("mpegts", "mpeg"), fmt[0] == "asf",
                         bool(v.codec_context.has_b_frames),
                         _bits(v) > 8, _rate(v), bool(c.streams.subtitles), audio,
                         v.codec_context.name, max(v.codec_context.width, v.codec_context.height))


def _scan(path, t):
    """Ключевые кадры вокруг t как (pts, dts): последний <= t и первый > t."""
    eps = 0.002
    with av.open(path) as c:
        v = c.streams.video[0]
        base = (c.start_time or 0) / av.time_base
        for margin in (0, 2, 15, None):
            pos = 0 if margin is None else max(0, t - margin)
            try:
                c.seek(int((pos + base) * av.time_base), backward=True)
            except av.error.FFmpegError:
                continue
            before = None
            for p in c.demux(v):
                ts = p.pts if p.pts is not None else p.dts
                if ts is None or not p.is_keyframe:
                    continue
                dts = p.dts if p.dts is not None else ts
                key = (max(0.0, float(ts * p.time_base) - base),
                       float(dts * p.time_base) - base)
                if key[0] > t + eps:
                    if before is None:
                        break  # перескочили, пробуем с запасом побольше
                    return before, key
                before = key
            if before is not None:
                return before, None
    return (0.0, 0.0), None


def keyframes_around(path, t):
    """(последний ключевой кадр <= t, первый > t или None)."""
    before, after = _scan(path, t)
    return before[0], after and after[0]


def clean_join(path, t):
    """Можно ли приклеить видео с ключевого кадра t без битых кадров на стыке.

    В HEVC, MPEG-2 и части H.264 сразу за ключевым кадром идут кадры, которые
    показываются раньше него и ссылаются на предыдущий, уже вырезанный кусок.
    """
    with av.open(path) as c:
        v = c.streams.video[0]
        base = (c.start_time or 0) / av.time_base
        for margin in (0, 2, 15, None):
            pos = 0 if margin is None else max(0, t - margin)
            try:
                c.seek(int((pos + base) * av.time_base), backward=True)
            except av.error.FFmpegError:
                continue
            key, after = None, 0
            for p in c.demux(v):
                if p.pts is None:
                    continue
                if key is None:
                    at = float(p.pts * p.time_base) - base
                    if p.is_keyframe and abs(at - t) < 0.003:
                        key = p.pts
                    elif at > t + 1:
                        break  # перескочили, пробуем с запасом побольше
                    continue
                if p.pts < key:
                    return False
                after += 1
                if p.is_keyframe or after > 16:
                    return True
            if key is not None:
                return True
    return False


def _seek_point(info, start):
    """Значение -ss, с которого ffmpeg начнёт копировать ровно с кадра start."""
    if info.is_mpeg:
        # Поиск по dts: встаём чуть раньше кадра, неключевые ffmpeg пропустит.
        seek = _scan(info.path, start)[0][1] - 0.005
    else:
        seek = start + 0.001
    if info.b_frames and not info.is_mov:
        seek += 3 / 23  # на столько ffmpeg сам отступает назад при B-кадрах
    return max(0.0, seek)


def _ffmpeg():
    return [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-y",
            "-loglevel", "error", "-progress", "pipe:1"]


def build_command(info, start, end, tracks, out, subs=True):
    """start должен стоять на ключевом кадре. tracks — номера дорожек с нуля."""
    cmd = _ffmpeg()
    seek = 0.0
    skip = []
    if start > 0.001 and info.is_asf:
        # В wmv перемотка неточная: читаем с начала и выбрасываем лишнее.
        seek = start - 0.005
        skip = ["-ss", f"{seek:.6f}", "-copypriorss", "0"]
    elif start > 0.001:
        seek = _seek_point(info, start)
        cmd += ["-ss", f"{seek:.6f}"]
    cmd += ["-i", info.path]
    if end < info.duration - 0.001:
        cmd += ["-t", f"{end - seek:.6f}"]
    cmd += ["-map", "0:V"]
    for i in tracks:
        cmd += ["-map", f"0:a:{i}"]
    if subs:
        cmd += ["-map", "0:s?"]
    cmd += ["-c", "copy", *skip, "-avoid_negative_ts", "make_zero", out]
    return cmd


def build_join_commands(info, pieces, tracks, out, folder):
    """Склейка кусков без пересжатия: [(команда, секунд работы)]. Начала — ключевые кадры."""
    ext = os.path.splitext(info.path)[1]
    todo, names = [], []
    for i, (a, b, _) in enumerate(pieces):
        names.append(f"{i}{ext}")
        if info.b_frames and i < len(pieces) - 1:
            b = max(a + 0.05, b - 3 / info.fps)  # B-кадры вылезают за конец, на стыке была бы пауза
        todo.append((build_command(info, a, b, tracks, os.path.join(folder, names[-1]), False), b - a))
    listing = os.path.join(folder, "list.txt")
    with open(listing, "w", encoding="utf-8") as f:
        for name, (a, b, _) in zip(names, pieces):
            f.write(f"file '{name}'\nduration {b - a:.6f}\n")
    todo.append((_ffmpeg() + ["-f", "concat", "-safe", "0", "-i", listing, "-i", info.path,
                              "-map", "0", "-map_metadata", "1", "-map_chapters", "-1",
                              "-c", "copy", out], sum(b - a for a, b, _ in pieces)))
    return todo


# В эти контейнеры пересжатое видео ложится вместе с исходным звуком.
KEEP_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".ts", ".mts", ".m2ts"}


def exact_ext(ext):
    """Расширение пересжатого видео: старые форматы уходят в mp4."""
    return ext if ext.lower() in KEEP_EXT else ".mp4"


def can_gpu(ext):
    """VP9 видеокарты NVIDIA сжимать не умеют."""
    return ext.lower() != ".webm"


def _input_args(gpu):
    """Видеокарта и распаковывает исходник, иначе этим занят процессор."""
    return ["-hwaccel", "cuda"] if gpu else []


def _gpu_args(info, ext):
    quality = ["-preset", "p6", "-tune", "hq", "-rc", "vbr", "-cq", "18", "-b:v", "0",
               "-spatial-aq", "1", "-rc-lookahead", "20"]
    if not info.deep_color and info.side <= 4096:  # шире H.264 на видеокарте не бывает
        return ["-c:v", "h264_nvenc", *quality, "-profile:v", "high", "-pix_fmt", "nv12"]
    depth = ["main10", "-pix_fmt", "p010le"] if info.deep_color else ["main", "-pix_fmt", "nv12"]
    args = ["-c:v", "hevc_nvenc", *quality, "-profile:v", *depth]
    return args + ["-tag:v", "hvc1"] if ext in (".mp4", ".mov", ".m4v") else args


def gpu_trouble(errors):
    """Почему видеокарта не взялась, по-человечески. Пусто, если NVIDIA в компьютере просто нет."""
    need = re.search(r"minimum required Nvidia driver for nvenc is ([\d.]+)", errors)
    if need:
        return f"нужен драйвер NVIDIA {need[1]} или новее, обнови его"
    if re.search(r"Cannot load (nvcuda|libcuda|nvEncodeAPI|libnvidia-encode)", errors):
        return ""
    if "OpenEncodeSessionEx failed" in errors:
        return "она занята другой записью"
    if "out of memory" in errors:
        return "не хватило видеопамяти"
    return (errors.strip().splitlines() or ["неизвестно почему"])[0][-150:]


def _video_args(info, ext, gpu=False):
    if gpu:
        return _gpu_args(info, ext)
    if ext == ".webm":
        return ["-c:v", "libvpx-vp9", "-crf", "18", "-b:v", "0", "-row-mt", "1",
                "-deadline", "good", "-cpu-used", "4"]
    if info.deep_color:
        args = ["-c:v", "libx265", "-crf", "16", "-preset", "medium",
                "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error"]
        return args + ["-tag:v", "hvc1"] if ext in (".mp4", ".mov", ".m4v") else args
    return ["-c:v", "libx264", "-crf", "16", "-preset", "medium", "-pix_fmt", "yuv420p"]


def _audio_args(ext):
    return ["-c:a", "libopus" if ext == ".webm" else "aac", "-b:a", "256k"]


def _crop_filter(crop):
    x, y, w, h = crop or (0, 0, 1, 1)
    return (f"crop=trunc(iw*{w:.6f}/2+0.01)*2:trunc(ih*{h:.6f}/2+0.01)*2"
            f":iw*{x:.6f}:ih*{y:.6f}")


def build_exact_command(info, start, end, tracks, crop, out, gpu=False):
    """Один кусок точно по кадрам. crop — (x, y, w, h) в долях показанного кадра или None."""
    src_ext = os.path.splitext(info.path)[1].lower()
    ext = os.path.splitext(out)[1].lower()
    # Грубо встаём с запасом, а точное место отсчитываем уже по кадрам.
    coarse = max(0.0, start - 10)
    fine = max(0.0, start - coarse - 0.002)
    cmd = _ffmpeg() + _input_args(gpu)
    if coarse:
        cmd += ["-ss", f"{coarse:.6f}"]
    cmd += ["-i", info.path, "-map", "0:V:0"]
    for i in tracks:
        cmd += ["-map", f"0:a:{i}"]
    cmd += ["-vf", _crop_filter(crop), "-fps_mode", "vfr", *_video_args(info, ext, gpu)]
    if ext == src_ext:
        cmd += ["-map", "0:s?", "-c:s", "copy", "-c:a", "copy", "-copypriorss", "0"]
    else:
        cmd += _audio_args(ext)
    if fine:
        cmd += ["-ss", f"{fine:.6f}"]
    if end < info.duration - 0.001:
        cmd += ["-t", f"{end - coarse - fine:.6f}"]
    return cmd + [out]


def _tempo(rate):
    """Ускорение звука без «мультяшного» голоса, шагами не больше 2."""
    steps = max(1, math.ceil(math.log2(rate) - 1e-9))
    return ",".join([f"atempo={rate ** (1 / steps):.8f}"] * steps)


def build_montage_command(info, pieces, tracks, crop, out, gpu=False):
    """Несколько кусков с разной скоростью подряд, точно по кадрам."""
    ext = os.path.splitext(out)[1].lower()
    coarse = max(0.0, pieces[0][0] - 10)
    n = len(pieces)
    graph = [f"[0:V:0]{_crop_filter(crop)},split={n}" + "".join(f"[v{i}]" for i in range(n))]
    for t in tracks:
        graph.append(f"[0:a:{t}]asplit={n}" + "".join(f"[a{t}_{i}]" for i in range(n)))
    order = ""
    for i, (a, b, rate) in enumerate(pieces):
        a, b = max(0.0, a - coarse - 0.002), b - coarse - 0.002
        graph.append(f"[v{i}]trim={a:.6f}:{b:.6f},setpts=(PTS-{a:.6f}/TB)/{rate}[V{i}]")
        order += f"[V{i}]"
        for t in tracks:
            speed = "," + _tempo(rate) if rate != 1 else ""
            graph.append(f"[a{t}_{i}]atrim={a:.6f}:{b:.6f},asetpts=PTS-{a:.6f}/TB,"
                         f"aresample=async=1:first_pts=0{speed}[A{t}_{i}]")
            order += f"[A{t}_{i}]"
    names = "".join(f"[s{t}]" for t in tracks)
    graph.append(f"{order}concat=n={n}:v=1:a={len(tracks)}[joined]{names}")
    graph.append(f"[joined]fps={info.rate}[video]")
    cmd = _ffmpeg() + _input_args(gpu)
    if coarse:
        cmd += ["-ss", f"{coarse:.6f}"]
    cmd += ["-t", f"{pieces[-1][1] - coarse + 1:.6f}", "-i", info.path,
            "-filter_complex", ";".join(graph), "-map", "[video]"]
    for t in tracks:
        cmd += ["-map", f"[s{t}]"]
    cmd += [*_video_args(info, ext, gpu), *(_audio_args(ext) if tracks else []), out]
    if sum(len(c) + 3 for c in cmd) > 31000:  # предел длины команды в Windows
        raise ValueError("Слишком много кусков за один раз, сохрани видео в два захода")
    return cmd
