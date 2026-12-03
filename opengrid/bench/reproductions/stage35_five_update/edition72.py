"""Read the original Stage 72 issue and its separately sealed return in their actual formats."""

REGISTRATION = "bdc1c7a5cd31669a0934c53c294eb4b8d909b424b12678d0b58702cf26d60cd8"
METHOD = "060fffe43d49e10105bb83460dde72c755db899dbf0e7ce3c4091fe373675081"
RELEASE = "9bfc725cc33573b67ae84dafdeefe07b3164785f690c0b87e84d0c164314ee01"
ISSUED_ENTRY = "34705943f0c33ee9ff4ef7f5a9a20106b93a048ec47cb609bf359f1503762f95"
PACKET = "4796f7313c766795d90d093e78962e1d186cd611c9ffd810ee5bcbb36c1dc67a"


def verify(run, packet, entry, receipt, anchor, checked, read_json, need):
    """The entry predates the return. The external packet binds the handback measured afterward."""
    need(
        all(
            packet[key] == anchor[key]
            for key in ("role", "registration", "elf_sha256", "input_sha256", "evidence_sha256")
        )
        and packet["evidence_sha256"]["entry.json"] == ISSUED_ENTRY,
        "different Stage 72 issue or independently sealed post-return evidence",
    )
    need(
        entry["attempt"] == 72
        and entry["registration"] == receipt["registration"] == REGISTRATION
        and entry["method"] == receipt["method_sha256"] == METHOD
        and entry["release"] == receipt["release_sha256"] == RELEASE
        and receipt["role"] == packet["role"] == "on",
        "different Stage 72 method, release or returned occurrence",
    )
    root = run.parent.parent
    pins = read_json(checked(root / "release.json", RELEASE))["files"]
    need(
        pins["METHOD.md"] == METHOD and pins["build-02/SU2_CFD"] == packet["elf_sha256"],
        "different Stage 72 executable",
    )
    for name in ("METHOD.md", "issuer.py", "build-02/SU2_CFD"):
        checked(root / name, pins[name])
    dry = "../../../dry.json"
    originals = read_json(checked(root / dry, pins[dry]))
    inputs = {name: value["sha256"] for name, value in originals["sources"].items() if name != "local_observer.py"}
    need((inputs | originals["deck_sha256"]) == packet["input_sha256"], "different Stage 72 prospectively bound input")
    argv = entry["argv"]
    elf = packet["elf_sha256"]
    need(
        "S35_COUPLED_WALL=on" in argv
        and argv[-1].endswith("mode_watch.py on " + elf)
        and argv[-1].count(elf) == 2
        and not any("SU2_ADIABATIC_WALL_WORK_MARKER" in word for word in argv),
        "different issued Stage 72 wall mode or binary",
    )
    return "on"
