#!/usr/bin/env python3
"""Package a prebuilt CP0 CMake install tree as a Debian arm64 package."""
import argparse
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEVICE = ROOT / "device"
PACKAGE = "codex-cardputer"
VERSION = "0.0.5~beta1"
DEBIAN_VERSION = f"1:{VERSION}"  # Upgrade older 0.2.x test packages.


def tar_bytes(root, paths):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz", format=tarfile.GNU_FORMAT) as archive:
        def owner(info):
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            return info
        for path in sorted(paths):
            archive.add(path, arcname="./" + str(path.relative_to(root)), recursive=False, filter=owner)
    return data.getvalue()


def write_ar_member(output, name, contents):
    header = f"{name + '/':<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(contents):<10}`\n".encode("ascii")
    if len(header) != 60:
        raise ValueError("invalid ar header")
    output.write(header)
    output.write(contents)
    if len(contents) % 2:
        output.write(b"\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--maintainer", default="Local build <local@invalid>", help="Debian Maintainer field; replace for public distribution")
    parser.add_argument("--output", type=Path, default=DEVICE / "dist" / f"{PACKAGE}_{VERSION}_arm64.deb")
    args = parser.parse_args()
    if "\n" in args.maintainer or "\r" in args.maintainer:
        raise ValueError("maintainer must be a single line")
    with tempfile.TemporaryDirectory(prefix="cp0-package-") as temporary:
        root = Path(temporary)
        stage = root / "data"
        stage.mkdir()
        env = dict(os.environ, DESTDIR=str(stage))
        subprocess.run(["cmake", "--install", str(DEVICE / "build/cp0-cross"), "--config", "Release", "--prefix", "/usr"], env=env, check=True)
        control = root / "control"
        control.mkdir()
        (control / "control").write_text(
            f"Package: {PACKAGE}\nVersion: {DEBIAN_VERSION}\nArchitecture: arm64\nMaintainer: {args.maintainer}\n"
            "Section: utils\nPriority: optional\n"
            "Depends: libc6, libstdc++6, libgcc-s1, libfreetype6, libpng16-16, libjpeg62-turbo, zlib1g, python3, openssh-client, ca-certificates\n"
            "Description: Keystack, a Codex client for CardputerZero\n Keyboard-first local and SSH-connected Codex sessions.\n", encoding="utf-8")
        (control / "conffiles").write_text("/etc/codex-cardputer.conf\n", encoding="utf-8")
        control_tar = tar_bytes(control, [control / "control", control / "conffiles"])
        data_tar = tar_bytes(stage, list(stage.rglob("*")))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("wb") as output:
            output.write(b"!<arch>\n")
            write_ar_member(output, "debian-binary", b"2.0\n")
            write_ar_member(output, "control.tar.gz", control_tar)
            write_ar_member(output, "data.tar.gz", data_tar)
    print(args.output)


if __name__ == "__main__":
    main()
