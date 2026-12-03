import csv
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import campaign_qualification as gate
from stage35_five_update import mature_endpoint as endpoint

SOURCES = HERE / "mature-endpoint-sources.zip"
SOURCES_SHA256 = "5a36fb152cf2b913b339951ce368870220031155baf7497b4c6f1f957741832c"


def ref(path):
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def write(path, obj):
    path.write_text(json.dumps(obj))
    return ref(path)


def actual(root, attempt):
    root.mkdir(exist_ok=True)
    def extract(source, name, destiny):
        with zipfile.ZipFile(source) as archive:
            dest = root / destiny
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(archive.read(name))
            return ref(dest)
    assert ref(SOURCES)["sha256"] == SOURCES_SHA256
    def source(name, dest=None):
        return extract(SOURCES, str(attempt) + "/" + name, dest or name)
    if attempt == 185:
        packet = {k: source(n) for k, n in (("issue", "issue.json"), ("start", "start.json"), ("end", "end.json"),
                                             ("exit", "native-exit.json"), ("arm", "receipt.json"))}
        packet["histories"] = {n: extract(endpoint.peak.HISTORIES, "candidate/" + n, n)["path"]
                               for n in endpoint.peak.HISTORY_FILES}
    elif attempt == 187:
        packet = {"issue": source("issue.json")}
        for k, n in (("start", "start.json"), ("exit", "native-exit.json")):
            packet[k] = extract(endpoint.peak.FINE_HISTORIES, n, n)
    else:
        assert attempt == 189
        archive = HERE / "fine-peak-candidate-189.zip"
        packet = {k: extract(archive, n, k + ".json") for k, n in
                  (("issue", "input/issue.json"), ("start", "captured/start.json"), ("exit", "native-exit.json"),
                   ("child", "captured/diagnostic/receipt.json"))}
        packet["histories"] = {n: extract(archive, "captured/diagnostic/" + n, n)["path"] for n in endpoint.peak.HISTORY_FILES}
    grid = "coarse" if attempt == 185 else "fine"
    for name in ("run.cfg", "zone_1_warm.cfg", "zone_2_warm.cfg"):
        path = "decks/candidate/" + name
        extract(SOURCES, grid + "/" + path, path)
    return packet


def read(root, packet, grid):
    manifest = write(root/"packet.json",packet)
    return endpoint.verify(Path(manifest["path"]), manifest["sha256"], grid)


@pytest.mark.parametrize("attempt", [187, 189])
def test_original_candidate_crashes_are_failures(tmp_path, attempt):
    packet = actual(tmp_path, attempt)
    result = read(tmp_path, packet, "fine")
    assert result["native_updates_reported"] == 4 and result["process_exit"] == 1 and not result["passed"]
    assert result["endpoint"] is None and result["formal_score"] is None
    supplied = {"packet": "packet.json", "packet_sha256": ref(tmp_path/"packet.json")["sha256"]}
    name = "mature-peak-eight-update"
    args = ["--candidate", str(tmp_path/"candidate.json"), "--control", name, "--case", "stage-35"]
    for manifests, code, status in [({name:supplied},1,"failed"), ({},2,"missing")]:
        write(tmp_path/"candidate.json", {"controls":{"stage-35":manifests}})
        proc = subprocess.run([sys.executable, "-IB", str(HERE.parent/"run.py"), *args], capture_output=True, text=True)
        assert proc.returncode == code and json.loads(proc.stdout)["cases"]["stage-35"]["controls"][name]["status"] == status


def fixed_packet(tmp_path, attempt):
    archive = HERE / "mature-endpoint-fixed-and-reporter.zip"
    assert ref(archive)["sha256"] == "b515968d6d6a0bdd09c84e4865ab34ceaf1735ab774d77d5a23dea370e45a102"
    with zipfile.ZipFile(archive) as z:
        z.extractall(tmp_path)
    root = tmp_path / str(attempt)
    return root, json.loads((root / "packet.json").read_bytes())


@pytest.mark.parametrize("attempt", [191,194])
def test_actual_fixed_cfl_failure_identifies_executed_solver(tmp_path, attempt):
    root, packet = fixed_packet(tmp_path, attempt)
    output = endpoint.verify(root/"packet.json", ref(root/"packet.json")["sha256"], "fine")
    stock = "e0e8e2aa723911ab4ed2a836c6dbe9f47f2ff4243d3e2c79908d53697e236c66"
    assert output["process_exit"] == 1 and output["native_updates_reported"] == 5
    assert not output["passed"] and output["endpoint"] is None
    if attempt == 191:
        assert output["solver_sha256"] == stock and "native_rhs_report" not in output
    else:
        assert output["solver_sha256"] == "e22b7140fe432701257983c3b75333016593a2475b34bfb3dd509c4098abcb42"
        assert output["platform_solver_sha256"] == stock and output["advancing_diagnostic_ranks"] == 368
        assert "equation=k component=0 owned_nan_count=1 gid=8907632 owner_rank=350 rhs=nan" in output["native_rhs_report"]


@pytest.mark.parametrize("defect", ["missing dispatch","wrong child binary","crossed boot","unissued platform","same physical core",
                                     "repeated PID","missing process","wrong inode","missing rank advancement","wrong child token"])
def test_diagnostic_solver_requires_own_processes_on_distinct_cores(tmp_path, defect):
    root, packet = fixed_packet(tmp_path, 194)
    def change(key, edit):
        path = root / packet[key]["path"]
        data = json.loads(path.read_bytes())
        edit(data)
        packet[key] = write(path, data)
    def witness(edit):
        change("child", lambda d:edit(d["rank_witness"]))
    if defect == "missing dispatch":
        del packet["dispatch"]
    elif defect == "wrong child binary":
        change("start",lambda d:d["hardware"]["diagnostic_binary"].update(sha256=d["hardware"]["elf_sha256"]))
    elif defect == "unissued platform":
        change("start", lambda d:d["hardware"].update(elf_sha256="2"*64))
    elif defect == "crossed boot":
        change("dispatch",lambda d:d.update(boot_id="another boot"))
    elif defect == "same physical core":
        change("start",lambda d:d["hardware"]["linux_cpu_to_socket_core"].update({"0":d["hardware"]["linux_cpu_to_socket_core"]["1"]}))
    elif defect == "repeated PID":
        witness(lambda w:w["rank_executable"].update({"0":w["rank_executable"]["1"]}))
    elif defect == "missing process":
        witness(lambda w:w["rank_executable"].pop("350"))
    elif defect == "wrong inode":
        witness(lambda w:w["rank_executable"]["350"].__setitem__(2,0))
    elif defect == "missing rank advancement":
        witness(lambda w:w["active_rank_to_cpu"].pop("0"))
    else:
        change("dispatch",lambda d:d.update(grant_sha256="0"*64))
    with pytest.raises((KeyError, ValueError)):
        read(root, packet, "fine")


def test_actual_coarse_healthy_requires_separate_native_occurrence(tmp_path):
    sample = actual(tmp_path, 185)
    outcome = read(tmp_path, sample, "coarse")
    assert outcome["passed"] and outcome["native_updates_reported"] == 8 and outcome["process_exit"] == 0
    assert [z["points"] for z in outcome["endpoint"]] == [2541800,1952157]
    assert outcome["endpoint"][0]["minimum_K"] == pytest.approx(104.792100069)
    with pytest.raises(ValueError, match="mesh or entering"):
        read(tmp_path,sample,"fine")
    def observed(sample, outcome):
        output = sample["arm"]
        receive = write(tmp_path/"coordinator-return.json", {"issue":sample["issue"]["sha256"], "solver":outcome["solver_sha256"],
                                                           "output":output["sha256"]})
        manifest = write(tmp_path/"packet.json",sample)
        files = {v["path"]:v["sha256"] for v in [manifest,output]}
        return {"inputs":{"packet":manifest["path"],"packet_sha256":manifest["sha256"]},"files":files,
                "origins":{"candidate":{"issue":sample["issue"],"return":receive,"native_output":output["path"]}},
                "measurement_sha256":gate.measurement_sha256(outcome)}
    plan = {"reader":"mature-peak-eight-update","origins":{"candidate":{
        "component":"solver","settings_sha256":json.loads(Path(sample["issue"]["path"]).read_text())["files"]["decks/candidate/run.cfg"],
        "issue_id_field":None, "occurrence_fields":[["row"]], "return_issue_field":["issue"], "implementation_field":["solver"],
        "settings_field":["files","decks/candidate/run.cfg"],"output_field":["output"]}}}
    review = observed(sample, outcome)
    assert gate.verify_role(tmp_path,"stage-35",plan,review,{"solver":outcome["solver_sha256"]},role="healthy")[0] == "passed"
    with pytest.raises(ValueError, match="could not verify"):
        gate.verify_role(tmp_path,"stage-35",plan,review,{"solver":outcome["solver_sha256"]},role="repair")
    with pytest.raises(ValueError, match="executable differ"):
        gate.verify_role(tmp_path,"stage-35",plan,review,{"solver":"1"*64},role="healthy")


@pytest.mark.parametrize("defect",["lost process","crossed child","missing row","wrong donor","missing zone","cold rotor"])
def test_native_integrity_and_temperature_are_separate(tmp_path,defect):
    packet = actual(tmp_path, 189 if defect in {"lost process","crossed child"} else 185)
    def replace(key,change):
        path=Path(packet[key]["path"])
        data=json.loads(path.read_bytes());change(data);packet[key]=write(path,data)
        return data
    if defect == "lost process":
        del packet["exit"]
    elif defect == "crossed child":
        replace("child",lambda d:d.update(input_sha256="1"*64))
    elif defect == "wrong donor":
        replace("start",lambda d:d["actual_donor"][1].update(sha256="2"*64))
    elif defect == "missing row":
        path=Path(packet["histories"]["history_1.csv"]);path.write_bytes(b"\n".join(path.read_bytes().splitlines()[:-1])+b"\n")
    else:
        def modify(d):
            p=d["physical"]
            if defect == "missing zone":
                p["zone"].pop();p["independent_remote_census"].pop()
            else:
                # Use the real original stock minimum and its complete cold count from this same geometry.
                with zipfile.ZipFile(endpoint.peak.HISTORIES) as archive:
                    assert "stock/history_0.csv" in archive.namelist()
                donor=p["zone"][0]["census"][0].copy()
                p["zone"][0]["census"][1]=donor
                orig=json.loads(Path(packet["start"]["path"]).read_bytes())["actual_donor"][0]
                unchanged={**orig,"sha256":p["raw_native"]["restart_0.dat"]["sha256"]}
                p["independent_remote_census"][0]=unchanged
        replace("arm",modify)
        replace("end",lambda d:d["arms"].update(candidate=packet["arm"]["sha256"]))
    if defect == "cold rotor":
        outcome=read(tmp_path,packet,"coarse")
        assert not outcome["passed"] and outcome["endpoint"][0]["cold_count"] == 2
    else:
        with pytest.raises((ValueError, KeyError)):
            read(tmp_path,packet,"fine" if defect in {"lost process","crossed child"} else "coarse")


def test_new_fine_endpoint_reads_both_full_zone_scans_and_all_native_histories(tmp_path):
    """Manufactured candidate handback. Histories and cold specimens are real #187 stock bytes."""
    incoming = actual(tmp_path, 189)
    with zipfile.ZipFile(endpoint.peak.FINE_HISTORIES) as old, zipfile.ZipFile(SOURCES) as extra:
        arm = json.loads(old.read("stock/receipt.json"))
        for name in endpoint.peak.HISTORY_FILES:
            stream = old.read("stock/" + name) if name == "history_0.csv" else extra.read("187/stock/" + name)
            (tmp_path / name).write_bytes(stream)
    row = hashlib.sha256(b"manufactured new occurrence, never release evidence").hexdigest()
    issue = json.loads(Path(incoming["issue"]["path"]).read_bytes())
    issue["row"] = row
    # The test purposefully supplies a fresh candidate issue without any archived 'pass'.
    iref = write(tmp_path/"new-issue.json", issue)
    start = json.loads(Path(incoming["start"]["path"]).read_bytes())
    start.update(row=row, issue_sha256=iref["sha256"])
    hardware = start["hardware"]
    arm.update(row=row, arm="candidate")
    def compare():
        aref = write(tmp_path/"candidate-receipt.json",arm)
        end = {"row":row, "payload_sha256":iref["sha256"], "arms":{"candidate":aref["sha256"]},
               "vmuuid":hardware["vm_uuid"],"boot_id":hardware["boot_id"]}
        packet = {"issue":iref,"start":write(tmp_path/"new-start.json",start),"arm":aref,"end":write(tmp_path/"end.json",end),
                  "exit":write(tmp_path/"new-exit.json",{"exit":0,"container_absent":True}),
                  "histories":{n:n for n in endpoint.peak.HISTORY_FILES}}
        return read(tmp_path,packet,"fine")
    cold = compare()
    assert not cold["passed"] and cold["native_updates_reported"] == 8
    assert [z["cold_count"] for z in cold["endpoint"]] == [3,0]
    assert [z["minimum_K"] for z in cold["endpoint"]] == pytest.approx([0.83587464616,243.58047995])
    # Manufacture the positive endpoint on both zones to exercise the acceptance path only.
    rotor = arm["physical"]["zone"][0]
    gid = next(gid for gid, point in rotor["spots"].items() if point["K"] > 100)
    rotor.update(cold_count=0, first_cold_ids=[], minimum={"id":int(gid),**rotor["spots"][gid]},
                 sha256=hashlib.sha256(b"manufactured healthy rotor field").hexdigest())
    arm["physical"]["raw_native"]["restart_0.dat"]["sha256"] = rotor["sha256"]
    positive = compare()
    assert positive["passed"] and all(z["minimum_K"] >= 100 for z in positive["endpoint"])
    assert positive["formal_score"] is None
    # An authenticated nonfinite native channel or invalid field point is a physical failure.
    path = tmp_path / "history_0.csv"
    rows = list(csv.reader(io.StringIO(path.read_text()), skipinitialspace=True))
    idx = next(i for i,k in enumerate(rows[0]) if k.strip() == "rms[RhoV]")
    rows[5][idx] = "nan"
    with path.open("w",newline="") as stream:
        csv.writer(stream).writerows(rows)
    arm["physical"]["raw_native"]["history_0.csv"] = {"sha256":ref(path)["sha256"], "bytes":path.stat().st_size}
    invalid_history = compare()
    assert not invalid_history["passed"]
    assert invalid_history["nonfinite_native_history"] == [{"stream":"history_0.csv","update":5,"column":"rms[RhoV]"}]
    rotor["invalid_rows"] = 1
    invalid_field = compare()
    assert not invalid_field["passed"] and invalid_field["invalid_native_rows_by_zone"] == [1,0]
    arm["physical"]["raw_native"]["restart_1.dat"]["bytes"] -= 8
    with pytest.raises(ValueError, match="Full native field"):
        compare()
