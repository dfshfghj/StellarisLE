from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def encode_video(raw_path: Path | str, width: int, height: int, fps: int,
                 out_gif: Path | str | None = None,
                 out_mp4: Path | str | None = None,
                 gif_width: int | None = 960) -> dict:
    if not ffmpeg_available():
        raise RuntimeError("ffmpeg not found in PATH")
    raw_path = str(raw_path)
    fps = int(fps)
    results = {}
    if out_mp4:
        out_mp4 = str(out_mp4)
        base = ["ffmpeg", "-y", "-f", "rawvideo", "-pixel_format", "rgb24",
                "-video_size", f"{width}x{height}", "-framerate", str(fps),
                "-i", raw_path, "-an"]
        tail = ["-movflags", "+faststart", out_mp4]
        p = subprocess.run(base + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20"] + tail,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if p.returncode != 0:
            p = subprocess.run(base + ["-c:v", "mpeg4", "-q:v", "4", "-pix_fmt", "yuv420p"] + tail,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if p.returncode != 0:
            raise RuntimeError("ffmpeg mp4 failed: " + p.stdout[-400:])
        results["mp4"] = out_mp4
    if out_gif:
        out_gif = str(out_gif)
        vf = []
        if gif_width and int(gif_width) != int(width):
            vf.append(f"scale={int(gif_width)}:-1:flags=lanczos")
        vf.append("split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer:bayer_scale=3")
        cmd = ["ffmpeg", "-y", "-f", "rawvideo", "-pixel_format", "rgb24",
               "-video_size", f"{width}x{height}", "-framerate", str(fps),
               "-i", raw_path, "-vf", ",".join(vf), "-loop", "0", out_gif]
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if p.returncode != 0:
            raise RuntimeError("ffmpeg gif failed: " + p.stdout[-400:])
        results["gif"] = out_gif
    return results
