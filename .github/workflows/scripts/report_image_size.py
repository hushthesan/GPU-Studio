#!/usr/bin/env python3
"""Compute the real compressed size of the amd64 manifest for a just-built
image and fail if it exceeds SaladCloud's documented 35GB compressed image
cap. Takes one argument: the digest ref to inspect (owner/image@sha256:...).
Shells out to `docker buildx imagetools inspect --raw`, resolving a
multi-platform index down to the amd64 child manifest if present, since a
top-level index's own entries are descriptors (no layers) and would
otherwise under-report the size.
"""
import json
import subprocess
import sys

SALAD_COMPRESSED_LIMIT_GB = 35.0


def inspect_raw(ref: str) -> dict:
    out = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", ref, "--raw"],
        check=True, capture_output=True, text=True,
    ).stdout
    return json.loads(out)


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: report_image_size.py <image-ref>", file=sys.stderr)
        return 2
    ref = sys.argv[1]
    manifest = inspect_raw(ref)

    if "manifests" in manifest:
        amd64 = next(
            (e for e in manifest["manifests"]
             if e.get("platform", {}).get("architecture") == "amd64"),
            None,
        )
        if amd64 is None:
            print("No amd64 entry found in the multi-platform index.", file=sys.stderr)
            return 1
        repo = ref.split("@")[0]
        manifest = inspect_raw(f"{repo}@{amd64['digest']}")

    layers = manifest.get("layers", [])
    if not layers:
        print("Resolved manifest has no layers; cannot compute size.", file=sys.stderr)
        return 1

    total_bytes = sum(l.get("size", 0) for l in layers)
    total_gb = total_bytes / 1e9
    print(f"amd64 compressed image size: {total_gb:.2f} GB "
          f"(SaladCloud cap: {SALAD_COMPRESSED_LIMIT_GB:.0f} GB)")

    if total_gb > SALAD_COMPRESSED_LIMIT_GB:
        print(
            f"FAILING BUILD: {total_gb:.2f} GB exceeds SaladCloud's "
            f"{SALAD_COMPRESSED_LIMIT_GB:.0f} GB compressed image cap.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
