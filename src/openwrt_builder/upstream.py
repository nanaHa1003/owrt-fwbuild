import base64
import hashlib
import json
import re
import shutil
import sys
import tarfile
from pathlib import Path
from urllib.request import urlopen

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .models import ResolvedDevice, Upstream

# https://github.com/openwrt/keyring/blob/master/usign/b5043e70f9a75cde
PUBLIC_KEY = base64.b64decode("RWS1BD5w+adc3j2Hqg9+b66CvLR7NlHbsj7wjNVj0XGt/othDgIAOJS+")


def verify_signature(sums: bytes, signature: bytes) -> None:
    # The usign Ed record starts with the algorithm and eight-byte key ID.
    lines = signature.splitlines()
    if len(lines) != 2 or not lines[0].startswith(b"untrusted comment:"):
        raise ValueError("Invalid usign record")
    record = base64.b64decode(lines[1], validate=True)
    if record[:10] != PUBLIC_KEY[:10]:
        raise ValueError("Unexpected signing key or algorithm")
    try:
        Ed25519PublicKey.from_public_bytes(PUBLIC_KEY[10:]).verify(record[10:], sums)
    except InvalidSignature as exc:
        raise ValueError("Invalid checksum signature") from exc


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url: str, path: Path) -> None:
    print(f"Fetching {url}", file=sys.stderr, flush=True)
    with urlopen(url, timeout=120) as response, path.open("xb") as stream:
        shutil.copyfileobj(response, stream)


def signed_digest(path: Path, sums: bytes) -> str:
    pattern = rb"^([0-9a-f]{64}) [ *]" + re.escape(path.name.encode()) + rb"$"
    matches = re.findall(pattern, sums, re.MULTILINE)
    if len(matches) != 1:
        raise ValueError(f"Expected one signed checksum for {path.name}")
    return matches[0].decode()


def verified_download(url: str, path: Path, sums: bytes) -> str:
    expected = signed_digest(path, sums)
    download(f"{url}/{path.name}", path)
    actual = digest(path)
    if actual != expected:
        raise ValueError(f"Checksum mismatch for {path.name}")
    return actual


def target_index(
    work: Path, upstream: Upstream, target: str, *, stable: bool, pinned: bool = False
) -> tuple[dict, str, Path, bytes]:
    version = upstream.stable.version if stable else "SNAPSHOT"
    base = f"{upstream.stable.base_url}/{version}" if stable else upstream.snapshot.base_url
    url = f"{base}/targets/{target}"
    for name in ("sha256sums", "sha256sums.sig"):
        if not pinned:
            download(f"{url}/{name}", work / name)
    sums = (work / "sha256sums").read_bytes()
    verify_signature(sums, (work / "sha256sums.sig").read_bytes())
    profiles = work / "profiles.json"
    if not pinned:
        verified_download(url, profiles, sums)
    elif digest(profiles) != signed_digest(profiles, sums):
        raise ValueError("Pinned profile checksum mismatch")
    index = json.loads(profiles.read_bytes())
    if (
        not isinstance(index, dict)
        or index.get("version_number") != version
        or index.get("target") != target
        or not isinstance(index.get("profiles"), dict)
    ):
        raise ValueError(f"Invalid or mismatched profile index for {target} {version}")
    suffix = target.replace("/", "-")
    prefix = f"{version}-" if stable else ""
    archive = work / f"openwrt-imagebuilder-{prefix}{suffix}.Linux-x86_64.tar.zst"
    signed_digest(archive, sums)
    return index, url, archive, sums


def ensure_archive(url: str, archive: Path, sums: bytes) -> str:
    expected = signed_digest(archive, sums)
    if archive.is_file() and not archive.is_symlink() and digest(archive) == expected:
        print("Verified cache hit, upstream archive bytes=0", file=sys.stderr)
        return expected
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.unlink(missing_ok=True)
    checksum = verified_download(url, archive, sums)
    print(
        f"Verified download, upstream archive bytes={archive.stat().st_size}", file=sys.stderr
    )
    return checksum


def fetch(work: Path, upstream: Upstream, inputs: ResolvedDevice) -> tuple[Path, dict]:
    index, url, archive, sums = target_index(
        work / "pin",
        upstream,
        inputs.target,
        stable=inputs.firmware.channel == "stable",
        pinned=True,
    )
    profile = inputs.profile
    if profile not in index["profiles"]:
        raise ValueError(f"Unsupported profile: {profile}")
    archive = work / "archive" / archive.name
    checksum = ensure_archive(url, archive, sums)
    return archive, {
        "version": index["version_number"],
        "architecture": index.get("arch_packages", ""),
        "revision": index["version_code"],
        "imagebuilder_sha256": checksum,
        "image_prefix": index["profiles"][profile]["image_prefix"],
    }


def extract_builder(archive: Path, dest: Path) -> Path:
    # Restore system tool links only after all archive writes have finished.
    tools = {}
    # Replace paths specific to the OpenWrt build farm with runner equivalents.
    replacements = {
        ("gcc", "ccache_cc.sh"): "gcc",
        ("g++", "ccache_cxx.sh"): "g++",
        ("ldconfig", "noop.sh"): "true",
        ("xxd", "xxdi.pl"): "xxd",
    }

    def filter_member(member: tarfile.TarInfo, directory: str) -> tarfile.TarInfo | None:
        path = Path(member.name)
        link = Path(member.linkname)
        if (
            member.issym()
            and link.is_absolute()
            and len(path.parts) == 5
            and path.parts[1:4] == ("staging_dir", "host", "bin")
        ):
            if path.name in {"python", "python3"} and re.fullmatch(
                r"python3(\.\d+)?", link.name
            ):
                link = Path("/usr/bin/python3")
            elif replacement := replacements.get((path.name, link.name)):
                link = Path("/usr/bin") / replacement
            elif link.parent not in (Path("/bin"), Path("/usr/bin")):
                raise tarfile.AbsoluteLinkError(member)
            if not link.is_file():
                raise ValueError(f"Missing host tool: {link}")
            tools[path.name] = link
            return None
        return tarfile.data_filter(member, directory)

    with tarfile.open(archive) as bundle:
        bundle.extractall(dest, filter=filter_member)
    (builder,) = dest.iterdir()
    for name, tool in tools.items():
        (builder / "staging_dir/host/bin" / name).symlink_to(tool)
    return builder


# OpenWrt 25.12.6 misreads unrelated apk tags as part of an ABI suffix.
ABI_FIX = "2781973f34246c3ec4a06977e5f974c200c397b4"


def apply_abi_fix(builder: Path, metadata: dict) -> None:
    if metadata["version"] != "25.12.6":
        return
    # The image target clears MAKEFLAGS before invoking the package submake.
    makefile = builder / "Makefile"
    content = makefile.read_text()
    query = "define GetABISuffix\n$(shell $(APK) query --fields tags --match provides $(1) | "
    original = query + "grep openwrt:abiversion | awk -F= '{print $$2; exit}')\nendef"
    fixed = query + r"tr ' ' '\n' | grep '^openwrt:abiversion=' | cut -d= -f2)" + "\nendef"
    if content.count(original) != 1:
        raise ValueError("Unexpected GetABISuffix definition in ImageBuilder 25.12.6")
    makefile.write_text(content.replace(original, fixed))
    metadata["imagebuilder_abi_fix"] = ABI_FIX
