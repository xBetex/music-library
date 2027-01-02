"""What the map needs besides musiclib: a few packages and two models. Nothing is fetched before the user has said yes.

The models are not musiclib's, and it does not pass them on: everybody gets them from where their makers put them. The
sound model is for non-commercial use only."""
import importlib.util
import os
import shutil
from collections import namedtuple
from pathlib import Path

from ..db import beside

SOUND, LYRICS, HANDS = "sound", "lyrics", "hands"  # what a model is for
Model = namedtuple("Model", "file url size sha256 use")
_ESSENTIA = "https://essentia.upf.edu/models/feature-extractors/discogs-effnet/"
_HF = "https://huggingface.co/"
_MEDIAPIPE = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.5.0/"
MODELS = [
    Model("discogs-effnet-bsdynamic-1.onnx", _ESSENTIA + "discogs-effnet-bsdynamic-1.onnx", 18027718,
          "a280825b334797cf677939db8cd5762c0392aedd0ca6415dbc1cd083f045e43c", SOUND),
    Model("discogs-effnet-bs64-1.json", _ESSENTIA + "discogs-effnet-bs64-1.json", 14983,
          "a35003202384735c33154e20264267f9941705218a7b93202b655a1d408d4ff6", SOUND),
    Model("multilingual-e5-base.onnx",
          _HF + "Xenova/multilingual-e5-base/resolve/main/onnx/model_quantized.onnx", 278647662,
          "df7a9a29309e3ad491e1783adf8baee710262cc06079c7cbab63c630277fac94", LYRICS),
    Model("sentencepiece.bpe.model",
          _HF + "intfloat/multilingual-e5-base/resolve/main/sentencepiece.bpe.model", 5069051,
          "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865", LYRICS),
    # for steering with your hands; it runs in the page, and the pictures of the camera never leave it
    Model("vision_bundle.mjs", _MEDIAPIPE + "vision_bundle.mjs", 168229,
          "841243fae6e875aabc14ee1578edb8ca3eb718aaa2914685dedb9ad198a5e43e", HANDS),
    Model("vision_wasm_module_internal.js", _MEDIAPIPE + "wasm/vision_wasm_module_internal.js", 345266,
          "359a23ccd39f2f4184bc5938d5788c859eff7f0760c36dc29b5facc3522210c8", HANDS),
    Model("vision_wasm_module_internal.wasm", _MEDIAPIPE + "wasm/vision_wasm_module_internal.wasm", 13793942,
          "9551169cf8ba633aef26ce709ec4fc9084540b119706440f66ce8f967418cf1a", HANDS),
    Model("hand_landmarker.task", "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/"
          "float16/1/hand_landmarker.task", 7819105,
          "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1", HANDS),
]
PACKAGES = {"numpy": 13e6, "onnxruntime": 17e6}  # and about how much pip fetches for each
LYRICS_PACKAGES = {"sentencepiece": 2e6}
LICENCES = ("The sound model (discogs-effnet, by the Music Technology Group of Universitat Pompeu Fabra) is under "
            "CC BY-NC-SA 4.0: for non-commercial use only. The lyrics model (multilingual-e5-base, by Microsoft) "
            "is under the MIT licence.")


class Cancelled(Exception):
    """The user stopped a download."""


def folder(db_path):
    """Where a library's map lives: beside the library. Deleting the folder removes everything the map has made."""
    return Path(beside(db_path, "map"))


def models_folder(db_path):
    return Path(os.environ.get("MUSICLIB_MAP_MODELS") or folder(db_path) / "models")


def packages_wanted(lyrics):
    return [p for p in (*PACKAGES, *(LYRICS_PACKAGES if lyrics else ())) if importlib.util.find_spec(p) is None]


def uses(lyrics):
    return (SOUND, LYRICS) if lyrics else (SOUND,)


def models_wanted(db_path, uses):
    """The models for these uses that are not there yet, or not whole."""
    here = models_folder(db_path)

    def there(model):
        try:
            return (here / model.file).stat().st_size == model.size
        except OSError:
            return False

    return [m for m in MODELS if m.use in uses and not there(m)]


def to_fetch(db_path, lyrics):
    """About how many bytes have to be downloaded."""
    sizes = {**PACKAGES, **LYRICS_PACKAGES}
    models = models_wanted(db_path, uses(lyrics))
    return int(sum(sizes[p] for p in packages_wanted(lyrics)) + sum(m.size for m in models))


def ready(db_path, lyrics=False):
    return not packages_wanted(lyrics) and not models_wanted(db_path, uses(lyrics))


def has_ffmpeg():
    """The songs are read with ffmpeg, which musiclib also uses for downloads."""
    return shutil.which("ffmpeg") is not None


def install_packages(lyrics, only=None):
    from .. import updates

    wanted = [p for p in packages_wanted(lyrics) if only is None or p in only]
    if wanted:
        updates._pip(*wanted, what="install what the map needs")
    still = [p for p in packages_wanted(lyrics) if p in wanted]
    if still:
        raise RuntimeError(f"pip installed {', '.join(still)}, but Python can't find it. "
                           "Start musiclib again and try once more.")


def fetch(db_path, uses, count=lambda done, total: None, cancelled=lambda: False, get=None):
    """Download the models that are missing. Each is checked before it is used: a broken download, or another file
    than the one musiclib was tested with, is thrown away."""
    import hashlib

    if get is None:
        import requests

        def get(url):
            answer = requests.get(url, stream=True, timeout=30)
            answer.raise_for_status()
            return answer.iter_content(1 << 18)

    wanted, here, done = models_wanted(db_path, uses), models_folder(db_path), 0
    total = sum(m.size for m in wanted)
    here.mkdir(parents=True, exist_ok=True)
    for model in wanted:
        part, seen = here / (model.file + ".part"), hashlib.sha256()
        try:
            with open(part, "wb") as out:
                for chunk in get(model.url):
                    if cancelled():
                        raise Cancelled
                    out.write(chunk)
                    seen.update(chunk)
                    done += len(chunk)
                    count(done, total)
            if seen.hexdigest() != model.sha256:
                raise RuntimeError(f"{model.file} did not arrive as it should, so it was deleted. Try again later.")
            os.replace(part, here / model.file)
        finally:
            part.unlink(missing_ok=True)
