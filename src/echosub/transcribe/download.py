"""Fetches speech and translation models, and NVIDIA's library, after the user has agreed. Must not import Qt.

Plain urllib, because its certificate check uses the Windows certificate store. The usual library brings its own list, which fails on PCs
whose virus scanner re-signs HTTPS. Fixed versions and checksums: what arrives is exactly what EchoSub was tested with.
"""

import hashlib
import logging
import shutil
import ssl
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from ..texts import tr

log = logging.getLogger(__name__)

SERVER = "https://huggingface.co"
BLOCK = 1 << 20
QUIET = 20  # s without any data after which a connection is given up; it is opened again
ATTEMPTS = 5  # in a row without any progress
WAIT = 2.0  # s before the second attempt, then twice as long each time
SPARE = 500_000_000  # bytes to leave free on the disk

_TOKENIZER = {
    "tokenizer.json": (2710337, "297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd"),
    "vocabulary.json": (1068114, "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1"),
}
SOURCES = {  # folder: (repository and version, {file: (size, SHA-256)})
    "ivrit-turbo": ("ivrit-ai/whisper-large-v3-turbo-ct2/resolve/72ad623a37947395efcc3933132353790e5a12f5", {
        "config.json": (1405, "c805eff43fc2a1d00d5cfa315e4b2230895f34994257c185959808a116e7c4f0"),
        "preprocessor_config.json": (357, "654cf18d3e163b948ceaf9766da56ce0b52de265d58673cf61c9376f126bd499"),
        **_TOKENIZER,
        "model.bin": (1617884968, "db2a2265aa012c16c7db9edda3d699c99f984efdd3f2e22a72a8ce7e9720f3a2"),
    }),
    "stock-turbo": ("mobiuslabsgmbh/faster-whisper-large-v3-turbo/resolve/0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf", {
        "config.json": (2263, "b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e"),
        "preprocessor_config.json": (340, "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711"),
        **_TOKENIZER,
        "model.bin": (1617884929, "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"),
    }),
    "ivrit-large": ("ivrit-ai/whisper-large-v3-ct2/resolve/e9ed4a4a98d761b0f617d668303de2c514236c66", {
        "config.json": (1536, "806f7e8837f03fca9aedfefc226a2bf5a3eff974402962776a5b1ef574aa8afc"),
        "model.bin": (3087284276, "765965efd777190f76e8b337520056f00d68e48bb99b2f95d28670b2364a02ce"),
        "preprocessor_config.json": (340, "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711"),
        "tokenizer.json": (2480617, "6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca"),
        "vocabulary.json": (1068114, "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1"),
    }),
    "whisper-large": ("Systran/faster-whisper-large-v3/resolve/edaa852ec7e145841d8ffdb056a99866b5f0a478", {
        "config.json": (2394, "a9306624f5ec14270a014b647e5c316b6e03a662c369758d1b90697a7b0655b9"),
        "model.bin": (3087284237, "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1"),
        "preprocessor_config.json": (340, "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711"),
        "tokenizer.json": (2480617, "6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca"),
        "vocabulary.json": (1068114, "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1"),
    }),
    "whisper-small": ("Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120", {
        "config.json": (2370, "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828"),
        "model.bin": (483546902, "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"),
        "tokenizer.json": (2203239, "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
        "vocabulary.txt": (459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"),
    }),
    "whisper-base": ("Systran/faster-whisper-base/resolve/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66", {
        "config.json": (2309, "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a"),
        "model.bin": (145217532, "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9"),
        "tokenizer.json": (2203239, "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
        "vocabulary.txt": (459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"),
    }),
    "speaker-changes": ("onnx-community/pyannote-segmentation-3.0/resolve/733a93b6473d019a773298e08cefa686894b1854", {
        "onnx/model.onnx": (5986908, "057ee564753071c0b09b5b611648b50ac188d50846bff5f01e9f7bbf1591ea25"),
    }),
    "translate-he-en": ("quickmt/quickmt-he-en/resolve/417b646ecfb987e0865208ec6de05c552d6f3e29", {
        "config.json": (223, "66edc5d58ceb812a41b4b784497001f815c35400884f40984b19de29e1bc3d69"),
        "model.bin": (409915789, "893be4bf2f2dd3193df48ed1ed945577abc9cc7daa39b2a08e7de09ab0a79b65"),
        "source_vocabulary.json": (1157365, "e1bd37402ea3ea193d7116fa5faeaedb182ea7499a239bad4d74472b8d7f5411"),
        "src.spm.model": (882724, "006e2e0f144ae9425cf7ff6b81eb25de0165da5bfa8d220dfb75203ad9ca4ee4"),
        "target_vocabulary.json": (545941, "ff81562987774eaba94282d8737a4754322512995e909206bb19198d4267681c"),
        "tgt.spm.model": (802664, "38aadfae3dd591032d6e46ddcc38a7ec706e1f1429236ce9266882dba6c3ce83"),
    }),
    "translate-en-he": ("quickmt/quickmt-en-he/resolve/b4c3384784a52b2407079cfc0516d934d0f65e69", {
        "config.json": (223, "66edc5d58ceb812a41b4b784497001f815c35400884f40984b19de29e1bc3d69"),
        "model.bin": (409915789, "11034ce42e575f7153cf31acf09f82036f5a49fae66e6b82a9cf470b472b3eb3"),
        "source_vocabulary.json": (545941, "ff81562987774eaba94282d8737a4754322512995e909206bb19198d4267681c"),
        "src.spm.model": (802664, "38aadfae3dd591032d6e46ddcc38a7ec706e1f1429236ce9266882dba6c3ce83"),
        "target_vocabulary.json": (1157365, "e1bd37402ea3ea193d7116fa5faeaedb182ea7499a239bad4d74472b8d7f5411"),
        "tgt.spm.model": (882724, "006e2e0f144ae9425cf7ff6b81eb25de0165da5bfa8d220dfb75203ad9ca4ee4"),
    }),
    "translate-100-large": ("jncraton/m2m100_1.2B-ct2-int8/resolve/e50078df6be13a88592b70ea42f4d74c2082e448", {
        "config.json": (189, "4244772990e30069563e3ddfb4ad6dc95bdfd2ac3de667ea8858c9b0a8433fa8"),
        "model.bin": (1249655149, "c97df052a558895317312470e1ff7cb8eae5416f7ae16214a2983c6853dd3ce5"),
        "sentencepiece.bpe.model": (2423393, "d8f7c76ed2a5e0822be39f0a4f95a55eb19c78f4593ce609e2edbc2aea4d380a"),
        "shared_vocabulary.json": (2796509, "7eb5d0ff184c6095c7c10f9911c0aea492250abd12854f9c3d787c64b1c6397e"),
    }),
    "translate-100-small": ("jncraton/m2m100_418M-ct2-int8/resolve/7c1b2620a4e58dacecbd8bf89cfd6da7eb9eb7b0", {
        "config.json": (189, "4244772990e30069563e3ddfb4ad6dc95bdfd2ac3de667ea8858c9b0a8433fa8"),
        "model.bin": (490667713, "d6703dd9f920ff896e45c3d97b490761bed5944937b90bbe6a7245f5652542d4"),
        "sentencepiece.bpe.model": (2423393, "d8f7c76ed2a5e0822be39f0a4f95a55eb19c78f4593ce609e2edbc2aea4d380a"),
        "shared_vocabulary.json": (2796509, "7eb5d0ff184c6095c7c10f9911c0aea492250abd12854f9c3d787c64b1c6397e"),
    }),
}

LIBRARY = "nvidia-library"  # cuBLAS, from NVIDIA's own package. Only these two files of it are used
LIBRARY_URL = "https://files.pythonhosted.org/packages/20/e2/fc9a0e985249d873150276d5afb02e39a66817fedbf1a385724393e505ed/nvidia_cublas_cu12-12.9.2.10-py3-none-win_amd64.whl"
LIBRARY_SIZE, LIBRARY_SHA256 = 553162896, "623f43027d40d44ceadf0043f002bd25cf353e8f13ce90b9a87057019f560661"
LIBRARY_FILES = (("nvidia/cublas/bin/cublas64_12.dll", 102518272), ("nvidia/cublas/bin/cublasLt64_12.dll", 668673536),
                 ("nvidia_cublas_cu12-12.9.2.10.dist-info/licenses/License.txt", 59262))
if sys.platform != "win32":
    LIBRARY_URL = "https://files.pythonhosted.org/packages/cb/c0/0a517bfe63ccd3b92eb254d264e28fca3c7cab75d07daea315250fb1bf73/nvidia_cublas_cu12-12.9.2.10-py3-none-manylinux_2_27_x86_64.whl"
    LIBRARY_SIZE, LIBRARY_SHA256 = 581240110, "e4f53a8ca8c5d6e8c492d0d0a3d565ecb59a751b19cfdaa4f6da0ab2104c1702"
    LIBRARY_FILES = (("nvidia/cublas/lib/libcublas.so.12", 105140976), ("nvidia/cublas/lib/libcublasLt.so.12", 749210000), LIBRARY_FILES[2])


class DownloadError(Exception):
    """The message is for the user."""


@dataclass(frozen=True)
class File:
    path: Path
    url: str
    size: int
    sha256: str
    unpack: tuple[tuple[str, int], ...] = ()  # files wanted from this archive, with their sizes; the archive itself is not kept

    @property
    def part(self) -> Path:
        """What has arrived so far; kept, so that a download can go on later."""
        return self.path.with_name(self.path.name + ".part")

    def here(self) -> bool:
        wanted = [(self.path.with_name(name.rsplit("/", 1)[1]), size) for name, size in self.unpack] or [(self.path, self.size)]
        return all(path.is_file() and path.stat().st_size == size for path, size in wanted)


def missing(folder: Path, names: Iterable[str], server: str = SERVER, sources=None) -> list[File]:
    """Files of the models `names` that are not there in full length. Checksums are compared after a download, not at every start."""
    files = []
    for name in names:
        if name == LIBRARY:
            files.append(File(folder / name / "library.zip", LIBRARY_URL, LIBRARY_SIZE, LIBRARY_SHA256, LIBRARY_FILES))
            continue
        where, contents = (sources or SOURCES)[name]
        files += (File(folder / name / file, f"{server}/{where}/{file}", size, checksum) for file, (size, checksum) in contents.items())
    return [f for f in files if not f.here()]


def arrived(file: File) -> int:
    return file.part.stat().st_size if file.part.is_file() else 0


def fetch(files: list[File], progress: Callable[[int], None] = lambda done: None, stop: Callable[[], bool] = lambda: False) -> bool:
    """Downloads `files`; `progress` gets the bytes that are here. False if stopped; calling it again goes on from there."""
    if not files:
        return True
    needed = sum(f.size - arrived(f) + sum(size for _, size in f.unpack) for f in files)
    for f in files:
        f.path.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(files[0].path.parent).free < needed + SPARE:
        raise DownloadError(tr("There is not enough free disk space. EchoSub needs {gigabytes:.1f} GB.", gigabytes=(needed + SPARE) / 1000000000.0))
    before = 0
    for f in files:
        if not _fetch(f, lambda done, start=before: progress(start + done), stop):
            return False
        before += f.size
    return True


def _fetch(file: File, progress: Callable[[int], None], stop: Callable[[], bool]) -> bool:
    failures = 0
    while arrived(file) < file.size:
        before = arrived(file)
        try:
            if not _receive(file, progress, stop):
                return False
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                log.error("download of %s refused: %s", file.path.name, e)
                raise DownloadError(tr("The server refused the download (error {code}).", code=e.code)) from e
            error = e
        except OSError as e:  # no connection, a broken one, or a certificate that is not trusted
            if isinstance(getattr(e, "reason", e), ssl.SSLCertVerificationError):
                raise DownloadError(tr("The connection to the server is not trusted by Windows, so nothing was downloaded.") if sys.platform == "win32" else
                                    tr("The connection to the server is not trusted by this computer, so nothing was downloaded.")) from e
            if file.part.parent.exists() and shutil.disk_usage(file.part.parent).free < BLOCK:
                raise DownloadError(tr("The disk is full.")) from e
            error = e
        else:
            error = None  # the connection ended, complete or early
        if arrived(file) > before:
            failures = 0
        elif arrived(file) < file.size:
            failures += 1
            log.warning("download of %s: %s", file.path.name, error or "nothing arrived")
            if failures == ATTEMPTS:
                raise DownloadError(tr("The download was interrupted. Check the internet connection and try again; it goes on where it stopped."))
            until = time.monotonic() + WAIT * 2 ** (failures - 1)
            while time.monotonic() < until:
                if stop():
                    return False
                time.sleep(0.05)
    digest = hashlib.sha256()
    with file.part.open("rb") as f:
        while block := f.read(BLOCK):
            digest.update(block)
    if arrived(file) != file.size or digest.hexdigest() != file.sha256:
        file.part.unlink()
        log.error("%s does not have the expected checksum", file.path.name)
        raise DownloadError(tr("{name} arrived damaged and was deleted. Please try again.", name=file.path.name))
    if file.unpack:
        _unpack(file)
    else:
        file.part.replace(file.path)
    return True


def _unpack(file: File) -> None:
    try:
        with zipfile.ZipFile(file.part) as archive:
            for name, _ in file.unpack:
                target = file.path.with_name(name.rsplit("/", 1)[1])
                temporary = target.with_name(target.name + ".new")
                with archive.open(name) as packed, temporary.open("wb") as out:
                    shutil.copyfileobj(packed, out, BLOCK)
                temporary.replace(target)
    except OSError as e:
        log.error("unpacking failed: %s", e)
        raise DownloadError(tr("The download could not be unpacked. Check the free disk space and try again.")) from e
    file.part.unlink()


def _receive(file: File, progress: Callable[[int], None], stop: Callable[[], bool]) -> bool:
    have = arrived(file)
    request = urllib.request.Request(file.url, headers={"User-Agent": "EchoSub", **({"Range": f"bytes={have}-"} if have else {})})
    with urllib.request.urlopen(request, timeout=QUIET, context=ssl.create_default_context()) as answer:
        if have and answer.status != 206:  # it sends everything from the beginning
            have = 0
        with file.part.open("ab" if have else "wb") as out:
            while have < file.size and (block := answer.read1(min(BLOCK, file.size - have))):
                out.write(block)
                have += len(block)
                progress(have)
                if stop():
                    return False
    return True
