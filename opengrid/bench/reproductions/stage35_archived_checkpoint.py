"""Run the signed Stage 35 checkpoint reader against an explicitly selected historical checkout."""

import argparse
import hashlib
import runpy
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--archive-root", type=Path, required=True)
    args, reader_args = parser.parse_known_args()
    source = Path(__file__).with_name("stage35_cloud_preflight.py")
    sources = {
        source: "c35e6422979092b94f79929824f0f7ec1a5706d63c00bc4b734517cf5a18bff6",
        source.with_name("stage35_thermal.py"): "9126312036658ad089cda41e817eabf20e08d4af1f754e01e7bd00672ef9a4ed",
    }
    for path, pin in sources.items():
        if hashlib.sha256(path.read_bytes()).hexdigest() != pin:
            parser.error(f"The working checkout's D133 reader changed: {path.name}")
    # The signed reader and its thermal scanner load from this checkout. Only its historical
    # data locations change in this private process; candidate paths and receipt pins stay intact.
    read = runpy.run_path(str(source))["main"]
    paths = read.__globals__
    root = args.archive_root.resolve()
    for key in ("RECOVERY", "TAKEOVER", "B", "OWNER", "FINE_TERMINAL", "PUBLIC_PHASES", "ADMISSION"):
        paths[key] = root / paths[key].relative_to(paths["ROOT"])
    paths["ROOT"] = root
    sys.argv[1:] = reader_args
    return read()


if __name__ == "__main__":
    sys.exit(main())
