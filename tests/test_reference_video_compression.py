"""Reference videos over the per-file limit are compressed on every input path (real ffmpeg, no network)."""
import asyncio
import base64
import io
import os
import subprocess
import sys
import tempfile
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
home = tempfile.TemporaryDirectory()
os.environ.update(MUSE2API_HOME=home.name, MUSE2API_PROFILE_ROOT=home.name, MUSE2API_KEY="test-only")
import app  # noqa: E402
import engine  # noqa: E402

LIMIT, SOURCE_LIMIT, MIB = engine.MAX_REFERENCE_IMAGE_BYTES, engine.MAX_REFERENCE_VIDEO_SOURCE_BYTES, 1024 * 1024


def noisy_video(name, seconds, fps, size="1280x720"):
    """Noise barely compresses, so the size limit is met by rate control and not by easy content."""
    path = Path(home.name, name)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-f", "lavfi", "-i", f"color=gray:s={size}:r={fps}:d={seconds},noise=alls=60:allf=t",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-b:v", f"{60 * MIB * 8 // seconds}", "-c:a", "aac", "-shortest", str(path)], check=True)
    return path.read_bytes()


def data_url(data, mime="video/quicktime"):
    return f"data:{mime};base64," + base64.b64encode(data).decode()


def probe(data):
    path = Path(home.name, "probe.mp4")
    path.write_bytes(data)
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height",
                          "-of", "csv=p=0", str(path)], check=True, capture_output=True, text=True).stdout
    return out.split()


def rejected(call, text):
    try:
        call()
    except (engine.MuseGenerationError, app.HTTPException) as exc:
        message = str(getattr(exc, "detail", exc))
        assert text in message, message
    else:
        raise AssertionError(f"expected rejection containing {text!r}")


muse = app.MuseEngine(SimpleNamespace(profile_dir=home.name, ref_image_local_files=True, ref_image_private_fetch=False))
big = noisy_video("big.mov", 10, 24, size="2560x1440")
assert LIMIT < len(big) < SOURCE_LIMIT, len(big) / MIB


def check(result, seconds):
    b64, mime = result
    data = base64.b64decode(b64)
    assert mime == "video/mp4" and 0 < len(data) <= LIMIT, (mime, len(data) / MIB)
    assert abs(engine._mp4_duration(data) - seconds) < .1
    # The worker normalizes the prepared copy again; it must pass untouched.
    with patch.object(engine, "_compress_video", side_effect=AssertionError("compressed twice")):
        assert muse._normalize_image(data_url(data, mime)) == (b64, mime)
    return data


streams = probe(check(muse._normalize_image(data_url(big)), 10))
assert streams == ["h264,1920,1080", "aac"], streams

# The longest allowed video still fits the size limit and stays inside the duration limit.
longest = noisy_video("longest.mov", 120, 4)
assert LIMIT < len(longest) < SOURCE_LIMIT, len(longest) / MIB
check(muse._normalize_image(data_url(longest)), 120)

# Local file and URL inputs read past the normal limit only for videos.
check(muse._normalize_image(str(Path(home.name, "big.mov"))), 10)


class Response(io.BytesIO):
    headers = Message()


def url_input(body):
    with patch.object(engine, "_open_public_ref_image", return_value=Response(body)) as opened:
        result = muse._normalize_image("https://example.com/reference")
        assert opened.called
        return result


check(url_input(big), 10)
png = b"\x89PNG\r\n\x1a\n" + b"x" * (LIMIT + MIB)
rejected(lambda: url_input(png), "40 MiB")
rejected(lambda: muse._normalize_image(data_url(png, "image/png")), "40 MiB")
rejected(lambda: muse._normalize_image(data_url(big + b"\0" * (SOURCE_LIMIT + 1 - len(big)))), "150 MiB")


class Upload:
    content_type = "video/quicktime"

    def __init__(self, data):
        self.read = lambda size=-1, stream=io.BytesIO(data): asyncio.sleep(0, stream.read(size))


def edit(*videos):
    form = {"prompt": "x", "async": True}

    class Form(dict):
        def getlist(self, key):
            return [Upload(v) for v in videos] if key == "video" else []

    async def read_form(**_):
        return Form(form)

    request = SimpleNamespace(headers={"content-type": "multipart/form-data; boundary=x"}, form=read_form)
    with patch.object(app, "_queue_image", side_effect=lambda req, prompt, refs, *a: refs):
        return asyncio.run(app.images_edits(request, None))


refs = edit(big, big)  # above 100 MiB before compression, below it afterwards
assert 2 * len(big) > app.MAX_REFERENCE_TOTAL_BYTES
assert len(refs) == 2 and all(r.startswith("data:video/mp4;base64,") for r in refs)
rejected(lambda: edit(big + b"\0" * (SOURCE_LIMIT + 1 - len(big))), "150 MiB")

with patch.object(engine.shutil, "which", return_value=None):
    rejected(lambda: muse._normalize_image(data_url(big)), "ffmpeg")
# Valid duration metadata with unreadable frames must fail clearly.
broken = bytearray(big)
moov = big.rfind(b"stsd")
broken[moov:moov + 4] = b"free"
rejected(lambda: muse._normalize_image(data_url(bytes(broken))), "压缩失败")
assert not list(Path(tempfile.gettempdir()).glob("muse2api-video-*")), "temporary files were left behind"
home.cleanup()
print("PASS: oversized reference videos are compressed within size and duration limits")
