"""The image is good only if PARDISO and SPOOLES both solve this thermoelastic deck to the same displacement."""
import math
import subprocess
import tempfile
from pathlib import Path

version = subprocess.run(["/opt/ccx/bin/ccx", "-v"], capture_output=True, text=True)
assert "Version 2.22" in version.stdout, version.stdout + version.stderr
base = """*HEADING
container thermoelastic smoke
*NODE, NSET=NALL
1,0,0,0
2,.1,0,0
3,0,.1,0
4,0,0,.1
*ELEMENT, TYPE=C3D4, ELSET=EALL
1,1,2,3,4
*MATERIAL, NAME=M
*ELASTIC
200e9,0.3
*CONDUCTIVITY
10
*EXPANSION, ZERO=300
12e-6
*SOLID SECTION, ELSET=EALL, MATERIAL=M
*INITIAL CONDITIONS, TYPE=TEMPERATURE
NALL,300
*BOUNDARY
1,1,3
2,2,3
3,3,3
*STEP
*STATIC, SOLVER={solver}
*TEMPERATURE
NALL,400
*NODE PRINT, NSET=NALL
U
*END STEP
"""
values = {}
for solver in ("PARDISO", "SPOOLES"):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d)
        (path / "smoke.inp").write_text(base.format(solver=solver))
        r = subprocess.run(["/opt/ccx/bin/ccx", "-i", "smoke"], cwd=d, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0 and "*ERROR" not in r.stdout, r.stdout + r.stderr
        rows = []
        for line in (path / "smoke.dat").read_text().splitlines():
            cols = line.split()
            if len(cols) == 4 and cols[0].isdigit():
                rows.append([float(v) for v in cols[1:]])
        assert len(rows) == 4, rows
        values[solver] = max(math.sqrt(sum(x * x for x in row)) for row in rows)
        assert math.isclose(values[solver], 1.2e-4, rel_tol=1e-5), (solver, values[solver])
assert math.isclose(values["PARDISO"], values["SPOOLES"], rel_tol=1e-6)
print("ccx 2.22 PARDISO/SPOOLES thermal expansion smoke passed:", values)
