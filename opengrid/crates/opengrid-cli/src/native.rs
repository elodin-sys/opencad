use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::LazyLock;
use std::time::{Duration, Instant};

use opengrid_io::{NativeCheck, NativeMetric, NativeSet};
use opengrid_quality::label_sha256;
use regex::Regex;
use serde::Serialize;
use serde_json::Value;
use sha2::{Digest, Sha256};
use tempfile::TempDir;
use thiserror::Error;
use wait_timeout::ChildExt;

/// A pinned solver image: the mutable tag and the OCI index and platform
/// manifest digests it must resolve to.
struct Image {
    tag: &'static str,
    digests: [&'static str; 2],
}

const OPENFOAM: Image = Image {
    tag: "opencfd/openfoam-default:2412",
    digests: [
        "sha256:1ba02114b1c025c370f2e269a07677c16c9bea8d990fcd75ac8378aff9d41b50",
        "sha256:b8b674f7d634a7b272efa00beabfe13eefdfe9d83b28281522544d06d47a17e4",
    ],
};

const SU2: Image = Image {
    tag: "opencad/su2:8.5.0-oc1",
    digests: [
        "sha256:b456b3c8ccc6695cac9a8c8ca688cadb0d8b7b4d0446a1624008ccbb1e8a0ec9",
        "sha256:45a6976754e588020df2ec3f5c54d1706c42813ff69ba2e6020c041c938d1187",
    ],
};

static RUNTIME_PROGRESS: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^\[\d+/\d+\]").expect("valid runtime-progress regex"));
const FLOAT: &str = r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?|[-+]?(?:nan|inf))";

#[derive(Debug, Error)]
pub enum NativeError {
    #[error("no Apple container or Docker runtime is running")]
    NoRuntime,
    #[error("cannot execute {program}: {source}")]
    Process { program: String, source: io::Error },
    #[error("container command timed out after {0} seconds")]
    Timeout(u64),
    #[error("pinned image {0} is unavailable")]
    MissingImage(&'static str),
    #[error("image {image} digest {actual} does not match either pinned digest")]
    DigestMismatch { image: &'static str, actual: String },
    #[error("cannot prepare native case: {0}")]
    Prepare(#[from] io::Error),
    #[error("cannot parse native output: {0}")]
    Parse(String),
}

fn process(program: &str, arguments: &[&str]) -> Result<std::process::Output, NativeError> {
    Command::new(program)
        .args(arguments)
        .output()
        .map_err(|source| NativeError::Process {
            program: program.to_string(),
            source,
        })
}

fn runtime() -> Result<&'static str, NativeError> {
    if let Ok(preferred) =
        std::env::var("OPENGRID_CONTAINER").or_else(|_| std::env::var("OPENCAD_CONTAINER"))
    {
        return match preferred.as_str() {
            "container"
                if process("container", &["system", "status"])?
                    .status
                    .success() =>
            {
                Ok("container")
            }
            "docker" if process("docker", &["info"])?.status.success() => Ok("docker"),
            _ => Err(NativeError::NoRuntime),
        };
    }
    if process("container", &["system", "status"]).is_ok_and(|output| output.status.success()) {
        return Ok("container");
    }
    if process("docker", &["info"]).is_ok_and(|output| output.status.success()) {
        return Ok("docker");
    }
    Err(NativeError::NoRuntime)
}

/// A native oracle's peak memory against the mesh's cells: least squares `a + b × cells` (`a`,
/// `b` ≥ 0) over runs of the pinned image on eight blade-row meshes of 0.10–6.92 M cells (order
/// 049: `results/_spikes/opengrid/049-m5-evidence-idle-bench/oracle-law.md`), within 2.1 % from
/// 0.7 M cells up and 36 MiB below.
#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct MemoryLaw {
    pub fixed_mib: f64,
    pub mib_per_million_cells: f64,
}

/// `SU2_CFD` 8.5, `ITER= 0` with the explicit dry-run configuration.
pub const SU2_MEMORY: MemoryLaw = MemoryLaw {
    fixed_mib: 79.6,
    mib_per_million_cells: 1888.0,
};

/// Stock `checkMesh -allGeometry -allTopology -writeSets vtk` of OpenFOAM v2412.
pub const CHECK_MESH_MEMORY: MemoryLaw = MemoryLaw {
    fixed_mib: 55.7,
    mib_per_million_cells: 1260.0,
};

/// Headroom over the fitted peak: a quarter, and 512 MiB for the guest system.
const MEMORY_MARGIN: f64 = 1.25;
const GUEST_MIB: f64 = 512.0;
/// Every container gets at least this.
const FLOOR_GIB: u64 = 8;
/// What the machine keeps beside the container: OpenGrid's own 8 GiB (NFR-3) and 8 GiB for the
/// host.
const HOST_RESERVE_GIB: u64 = 16;

/// The container's memory and how it was chosen. The oracle's memory is the solver image's, not
/// OpenGrid's budget.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ContainerMemory {
    /// The runtime's memory argument.
    pub limit: String,
    pub cells: usize,
    pub law: MemoryLaw,
    /// The law's size for these cells, before the floor and the cap.
    pub law_gib: u64,
    /// The machine's memory less [`HOST_RESERVE_GIB`], where the machine reports its memory.
    pub cap_gib: Option<u64>,
    /// `law`, or `override` when `OPENGRID_CONTAINER_MEMORY` (a count with an `m` or `g` suffix)
    /// set the limit.
    pub source: String,
}

/// The law's size for `cells` (its fit with the margin, rounded up to GiB), the machine's cap and
/// the size used: the law's, at most the cap, at least [`FLOOR_GIB`].
fn container_gib(
    law: MemoryLaw,
    cells: usize,
    machine_bytes: Option<u64>,
) -> (u64, Option<u64>, u64) {
    let peak_mib = law.fixed_mib + law.mib_per_million_cells * cells as f64 / 1e6;
    let law_gib = ((MEMORY_MARGIN * peak_mib + GUEST_MIB) / 1024.0).ceil() as u64;
    let cap_gib = machine_bytes.map(|bytes| (bytes >> 30).saturating_sub(HOST_RESERVE_GIB));
    let gib = cap_gib
        .map_or(law_gib, |cap| law_gib.min(cap))
        .max(FLOOR_GIB);
    (law_gib, cap_gib, gib)
}

impl ContainerMemory {
    /// `law` with its margin for `cells`, rounded up to GiB, at least [`FLOOR_GIB`] and at most what
    /// the machine leaves.
    pub fn sized(law: MemoryLaw, cells: usize) -> Result<Self, NativeError> {
        let (law_gib, cap_gib, gib) = container_gib(law, cells, opengrid_io::memory_bytes());
        let mut memory = Self {
            limit: format!("{gib}g"),
            cells,
            law,
            law_gib,
            cap_gib,
            source: "law".to_string(),
        };
        if let Ok(limit) = std::env::var("OPENGRID_CONTAINER_MEMORY") {
            let valid = limit
                .strip_suffix(['m', 'g', 'M', 'G'])
                .is_some_and(|count| {
                    !count.is_empty() && count.bytes().all(|byte| byte.is_ascii_digit())
                });
            if !valid {
                return Err(NativeError::Parse(format!(
                    "OPENGRID_CONTAINER_MEMORY must be a count with an m or g suffix, got {limit:?}"
                )));
            }
            memory.limit = limit;
            memory.source = "override".to_string();
        }
        Ok(memory)
    }
}

/// The volume elements of every SU2 mesh beside `config` (each zone's `NELEM=`), for sizing its
/// dry run.
pub fn su2_cells(config: &Path) -> Result<usize, NativeError> {
    let source = config.parent().unwrap_or_else(|| Path::new("."));
    let mut cells = 0;
    for entry in fs::read_dir(source)? {
        let path = entry?.path();
        if path.extension().and_then(|value| value.to_str()) != Some("su2") {
            continue;
        }
        let mut reader = io::BufReader::new(fs::File::open(&path)?);
        let mut line = String::new();
        while io::BufRead::read_line(&mut reader, &mut line)? > 0 {
            if let Some(count) = line.trim_start().strip_prefix("NELEM=") {
                cells += count.trim().parse::<usize>().map_err(|_| {
                    NativeError::Parse(format!("{}: invalid NELEM {count:?}", path.display()))
                })?;
            }
            line.clear();
        }
    }
    Ok(cells)
}

fn image_digest(runtime: &str, image: &Image) -> Result<String, NativeError> {
    let output = process(runtime, &["image", "inspect", image.tag])?;
    if !output.status.success() {
        return Err(NativeError::MissingImage(image.tag));
    }
    let values: Value = serde_json::from_slice(&output.stdout)
        .map_err(|error| NativeError::Parse(format!("image inspect JSON: {error}")))?;
    let first = values
        .as_array()
        .and_then(|values| values.first())
        .unwrap_or(&values);
    let digest = if runtime == "container" {
        first
            .pointer("/configuration/descriptor/digest")
            .or_else(|| first.get("id"))
            .and_then(Value::as_str)
    } else {
        first
            .get("RepoDigests")
            .and_then(Value::as_array)
            .and_then(|values| values.first())
            .and_then(Value::as_str)
            .and_then(|value| value.rsplit_once('@').map(|(_, digest)| digest))
            .or_else(|| first.get("Id").and_then(Value::as_str))
    }
    .ok_or_else(|| NativeError::Parse("image inspect has no digest".to_string()))?;
    let digest = if digest.starts_with("sha256:") {
        digest.to_string()
    } else {
        format!("sha256:{digest}")
    };
    if !image.digests.contains(&digest.as_str()) {
        return Err(NativeError::DigestMismatch {
            image: image.tag,
            actual: digest,
        });
    }
    Ok(digest)
}

fn copy_directory(source: &Path, destination: &Path) -> io::Result<()> {
    fs::create_dir_all(destination)?;
    for entry in fs::read_dir(source)? {
        let entry = entry?;
        let source_path = entry.path();
        let destination_path = destination.join(entry.file_name());
        if entry.file_type()?.is_dir() {
            copy_directory(&source_path, &destination_path)?;
        } else {
            fs::copy(source_path, destination_path)?;
        }
    }
    Ok(())
}

fn write_system(root: &Path) -> io::Result<()> {
    let system = root.join("system");
    fs::create_dir_all(&system)?;
    fs::write(
        system.join("controlDict"),
        "FoamFile { version 2.0; format ascii; class dictionary; object controlDict; }\n\
         application checkMesh;\nstartFrom startTime;\nstartTime 0;\nstopAt endTime;\nendTime 1;\n\
         deltaT 1;\nwriteControl timeStep;\nwriteInterval 1;\nrunTimeModifiable false;\n",
    )?;
    fs::write(
        system.join("fvSchemes"),
        "FoamFile { version 2.0; format ascii; class dictionary; object fvSchemes; }\n\
         ddtSchemes { default Euler; }\ngradSchemes { default Gauss linear; }\n\
         divSchemes { default none; }\nlaplacianSchemes { default Gauss linear corrected; }\n\
         interpolationSchemes { default linear; }\nsnGradSchemes { default corrected; }\n",
    )?;
    fs::write(
        system.join("fvSolution"),
        "FoamFile { version 2.0; format ascii; class dictionary; object fvSolution; }\n\
         solvers {}\nSIMPLE { nNonOrthogonalCorrectors 0; }\n",
    )
}

fn prepare_case(source: &Path) -> Result<(TempDir, PathBuf), NativeError> {
    let temporary = tempfile::tempdir()?;
    let case = temporary.path().join("case");
    if source.join("constant/polyMesh").is_dir() {
        copy_directory(&source.join("constant"), &case.join("constant"))?;
        if source.join("system").is_dir() {
            copy_directory(&source.join("system"), &case.join("system"))?;
        } else {
            write_system(&case)?;
        }
    } else {
        copy_directory(source, &case.join("constant/polyMesh"))?;
        write_system(&case)?;
    }
    Ok((temporary, case))
}

/// The labels of an OpenFOAM ASCII set file. checkMesh writes up to ten labels
/// on one line, `4(120 121 171 132)`, and longer lists one label per line.
fn parse_labels(path: &Path) -> Result<Vec<usize>, NativeError> {
    let text = fs::read_to_string(path)?;
    let comments = Regex::new(r"(?s)/\*.*?\*/|//[^\n]*").expect("valid comment regex");
    let uncommented = comments.replace_all(&text, "");
    let header = Regex::new(r"(?s)FoamFile\s*\{.*?\}").expect("valid header regex");
    let body = header.replace(&uncommented, "");
    let list = Regex::new(r"(?s)\A\s*(\d+)\s*\(([^)]*)\)").expect("valid label regex");
    let capture = list
        .captures(&body)
        .ok_or_else(|| NativeError::Parse(format!("{} has no label list", path.display())))?;
    let count: usize = capture[1]
        .parse()
        .map_err(|_| NativeError::Parse(format!("{} has invalid count", path.display())))?;
    let values: Vec<usize> = capture[2]
        .split_whitespace()
        .map(str::parse)
        .collect::<Result<_, _>>()
        .map_err(|_| NativeError::Parse(format!("{} has invalid label", path.display())))?;
    if values.len() != count {
        return Err(NativeError::Parse(format!(
            "{} declares {count} labels but has {}",
            path.display(),
            values.len()
        )));
    }
    Ok(values)
}

fn normalized_transcript(text: &str) -> String {
    text.lines()
        .filter(|line| !RUNTIME_PROGRESS.is_match(line))
        .map(|line| {
            let trimmed = line.trim_start();
            for key in ["Date", "Time", "Host", "PID", "Case"] {
                if trimmed.starts_with(key) {
                    return format!("{key} : <runtime>");
                }
            }
            line.to_string()
        })
        .collect::<Vec<_>>()
        .join("\n")
}

fn first_capture(pattern: &str, text: &str) -> Option<String> {
    Regex::new(pattern)
        .expect("valid checkMesh regex")
        .captures(text)
        .and_then(|captures| captures.get(1))
        .map(|capture| capture.as_str().to_string())
}

/// What a `checkMesh -allGeometry -allTopology` transcript says. Only the
/// verdict is required: checkMesh prints a metric's count line only when
/// faces or cells fail it (for example "Number of severely non-orthogonal
/// (> 70 degrees) faces" only when there are such faces), so every summary
/// line is optional and an absent count is zero.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct CheckMeshTranscript {
    pub mesh_ok: bool,
    pub failed_checks: usize,
    pub fatal_error: Option<String>,
    pub metrics: BTreeMap<String, NativeMetric>,
    /// Every `***` line: the checks checkMesh failed.
    pub failures: Vec<String>,
}

pub fn parse_check_mesh(transcript: &str) -> Result<CheckMeshTranscript, NativeError> {
    let number = |pattern: &str| -> Result<Option<f64>, NativeError> {
        first_capture(pattern, transcript)
            .map(|value| {
                value
                    .parse::<f64>()
                    .map_err(|_| NativeError::Parse(format!("invalid number {value:?}")))
            })
            .transpose()
    };
    let count = |pattern: &str| -> Result<usize, NativeError> {
        first_capture(pattern, transcript)
            .map(|value| {
                value
                    .parse::<usize>()
                    .map_err(|_| NativeError::Parse(format!("invalid count {value:?}")))
            })
            .transpose()
            .map(|value| value.unwrap_or(0))
    };
    let rows = [
        (
            "skewness",
            format!(r"Max skewness\s*=\s*{FLOAT}"),
            r"Max skewness\s*=\s*\S+?,\s*(\d+)\s+highly skew faces".to_string(),
            true,
        ),
        (
            "cell_determinant",
            format!(r"Cell determinant \(wellposedness\)\s*:\s*minimum:\s*{FLOAT}"),
            r"Cells with small determinant \(< [0-9.eE+-]+\) found, number of cells:\s*(\d+)"
                .to_string(),
            true,
        ),
        (
            "interpolation_weight",
            format!(r"Face interpolation weight\s*:\s*minimum:\s*{FLOAT}"),
            r"Faces with small interpolation weight \(< [0-9.eE+-]+\) found, number of faces:\s*(\d+)"
                .to_string(),
            true,
        ),
        (
            "non_orthogonality",
            format!(r"Mesh non-orthogonality Max:\s*{FLOAT}"),
            r"Number of severely non-orthogonal \(> 70 degrees\) faces:\s*(\d+)".to_string(),
            false,
        ),
        (
            "non_orthogonality_errors",
            String::new(),
            r"Number of non-orthogonality errors:\s*(\d+)".to_string(),
            true,
        ),
        (
            "cell_volume",
            format!(r"Min volume\s*=\s*{FLOAT}"),
            r"Number of negative volume cells:\s*(\d+)".to_string(),
            true,
        ),
        (
            "face_pyramids",
            String::new(),
            r"Error in face pyramids:\s*(\d+)\s+faces".to_string(),
            true,
        ),
        (
            "concave_cells",
            String::new(),
            r"Concave cells \(using face planes\) found, number of cells:\s*(\d+)".to_string(),
            true,
        ),
        (
            "face_tets",
            String::new(),
            r"Error in face tets:\s*(\d+)\s+faces".to_string(),
            true,
        ),
        (
            "volume_ratio",
            format!(r"Face volume ratio\s*:\s*minimum:\s*{FLOAT}"),
            r"Faces with small volume ratio \(< [0-9.eE+-]+\) found, number of faces:\s*(\d+)"
                .to_string(),
            true,
        ),
        (
            "face_concavity",
            format!(r"Max concave angle\s*=\s*{FLOAT}\s*degrees"),
            r"There are\s+(\d+)\s+faces with concave angles".to_string(),
            false,
        ),
        (
            "face_flatness",
            format!(r"Face flatness \(1 = flat, 0 = butterfly\)\s*:\s*min\s*=\s*{FLOAT}"),
            r"There are\s+(\d+)\s+faces with ratio between projected and actual area".to_string(),
            false,
        ),
    ];
    let mut metrics = BTreeMap::new();
    for (name, extreme, count_pattern, gate) in rows {
        let extreme = if extreme.is_empty() {
            None
        } else {
            number(&extreme)?
        };
        let failed = count(&count_pattern)?;
        if extreme.is_some() || failed > 0 {
            metrics.insert(
                name.to_string(),
                NativeMetric {
                    count: failed,
                    extreme,
                    failed: gate && failed > 0,
                },
            );
        }
    }
    let mesh_ok = Regex::new(r"(?m)^Mesh OK\.\s*$")
        .expect("valid Mesh OK regex")
        .is_match(transcript);
    let failed = first_capture(r"(?m)^\s*Failed\s+(\d+)\s+mesh checks", transcript);
    let fatal_error = Regex::new(r"(?s)--> FOAM FATAL (?:IO )?ERROR[^\n]*\n(.*?)(?:\n\s*\n|\z)")
        .expect("valid fatal-error regex")
        .captures(transcript)
        .map(|captures| {
            captures[1]
                .lines()
                .map(str::trim)
                .filter(|line| !line.is_empty())
                .collect::<Vec<_>>()
                .join(" ")
        });
    let failures = transcript
        .lines()
        .filter(|line| line.trim_start().starts_with("***"))
        .map(|line| line.trim().to_string())
        .collect::<Vec<_>>();
    let failed_checks = match (mesh_ok, &failed, &fatal_error) {
        (true, None, None) => 0,
        (false, Some(value), _) => value
            .parse()
            .map_err(|_| NativeError::Parse(format!("invalid failed-check count {value:?}")))?,
        (false, None, Some(_)) => 0,
        (true, Some(_), _) | (true, None, Some(_)) => {
            return Err(NativeError::Parse(
                "transcript reports both Mesh OK and a failure".to_string(),
            ));
        }
        (false, None, None) => {
            return Err(NativeError::Parse(
                "transcript has no 'Mesh OK.' or 'Failed N mesh checks.' verdict".to_string(),
            ));
        }
    };
    Ok(CheckMeshTranscript {
        mesh_ok,
        failed_checks,
        fatal_error,
        metrics,
        failures,
    })
}

struct ContainerRun {
    runtime: &'static str,
    digest: String,
    command: String,
    status: i32,
    elapsed: f64,
    transcript: String,
}

fn run_container(
    image: &Image,
    case: &Path,
    shell: &str,
    memory: &ContainerMemory,
    timeout: Duration,
) -> Result<ContainerRun, NativeError> {
    let runtime = runtime()?;
    let digest = image_digest(runtime, image)?;
    let mut command = Command::new(runtime);
    command.arg("run").arg("--rm").args([
        "--mount",
        &format!("type=bind,source={},target=/case", case.display()),
        "-w",
        "/case",
    ]);
    let limits = if runtime == "container" {
        ["-c", "2", "-m", memory.limit.as_str()]
    } else {
        ["--cpus", "2", "--memory", memory.limit.as_str()]
    };
    command.args(limits);
    command
        .args([image.tag, "bash", "-lc", shell])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let printable = format!(
        "{runtime} run --rm --mount type=bind,source=<case>,target=/case -w /case {} {} bash -lc {shell:?}",
        limits.join(" "),
        image.tag
    );
    let start = Instant::now();
    let mut child = command.spawn().map_err(|source| NativeError::Process {
        program: runtime.to_string(),
        source,
    })?;
    let status = match child
        .wait_timeout(timeout)
        .map_err(|source| NativeError::Process {
            program: runtime.to_string(),
            source,
        })? {
        Some(status) => status,
        None => {
            let _ = child.kill();
            let _ = child.wait();
            return Err(NativeError::Timeout(timeout.as_secs()));
        }
    };
    let output = child
        .wait_with_output()
        .map_err(|source| NativeError::Process {
            program: runtime.to_string(),
            source,
        })?;
    Ok(ContainerRun {
        runtime,
        digest,
        command: printable,
        status: status.code().unwrap_or(-1),
        elapsed: start.elapsed().as_secs_f64(),
        transcript: format!(
            "{}\n{}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        ),
    })
}

fn native_sets(case: &Path) -> BTreeMap<String, NativeSet> {
    let mut sets = BTreeMap::new();
    for name in [
        "skewFaces",
        "underdeterminedCells",
        "lowWeightFaces",
        "nonOrthoFaces",
        "wrongOrientedFaces",
        "lowQualityTetFaces",
        "concaveCells",
        "lowVolRatioFaces",
        "concaveFaces",
        "warpedFaces",
    ] {
        let path = case.join("constant/polyMesh/sets").join(name);
        if let Ok(values) = parse_labels(&path) {
            sets.insert(
                name.to_string(),
                NativeSet {
                    count: values.len(),
                    canonical_label_sha256: label_sha256(&values),
                },
            );
        }
    }
    sets
}

/// Stock `checkMesh` in the pinned OpenFOAM image on a copy of the case, in a container sized for
/// its `cells`; its verdict and failed sets go into the manifest (the container's limits are in
/// the recorded command), beside the raw transcript.
pub fn check(
    source: &Path,
    cells: usize,
    timeout: Duration,
) -> Result<(NativeCheck, String, ContainerMemory), NativeError> {
    let (_temporary, case) = prepare_case(source)?;
    let shell = "source /usr/lib/openfoam/openfoam2412/etc/bashrc \
                 && cd /case \
                 && checkMesh -constant -allGeometry -allTopology -writeSets vtk -noFunctionObjects";
    let memory = ContainerMemory::sized(CHECK_MESH_MEMORY, cells)?;
    let run = run_container(&OPENFOAM, &case, shell, &memory, timeout)?;
    let parsed = parse_check_mesh(&run.transcript)?;
    let check = NativeCheck {
        image: OPENFOAM.tag.to_string(),
        image_digest: run.digest,
        runtime: run.runtime.to_string(),
        command: run.command,
        exit_status: run.status,
        runtime_s: run.elapsed,
        transcript_sha256: hex::encode(Sha256::digest(
            normalized_transcript(&run.transcript).as_bytes(),
        )),
        mesh_ok: parsed.mesh_ok,
        failed_checks: parsed.failed_checks,
        fatal_error: parsed.fatal_error,
        metrics: parsed.metrics,
        sets: native_sets(&case),
    };
    Ok((check, run.transcript, memory))
}

/// One periodic pair SU2 matched: its point count and largest distance.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Su2PeriodicMatch {
    pub matched_points: usize,
    pub max_distance_m: f64,
}

/// What an `SU2_CFD` dry run (`ITER= 0`) reports about a mesh.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Su2Transcript {
    /// Exit 0, `Exit Success (SU2_CFD)` and every volume element oriented.
    pub accepted: bool,
    pub exit_success: bool,
    pub volume_elements_oriented: bool,
    pub zones_read: usize,
    pub surface_reorientations: Vec<String>,
    pub periodic: Vec<Su2PeriodicMatch>,
    pub errors: Vec<String>,
}

pub fn parse_su2(transcript: &str, exit_status: i32) -> Su2Transcript {
    let exit_success = transcript.contains("Exit Success (SU2_CFD)");
    let volume_elements_oriented =
        transcript.contains("All volume elements are correctly oriented");
    let periodic = Regex::new(&format!(
        r"Matched (\d+) points with a max distance of:\s*{FLOAT}"
    ))
    .expect("valid periodic regex")
    .captures_iter(transcript)
    .filter_map(|captures| {
        Some(Su2PeriodicMatch {
            matched_points: captures[1].parse().ok()?,
            max_distance_m: captures[2].trim_end_matches('.').parse().ok()?,
        })
    })
    .collect();
    // Each zone's mesh is read inside its "Geometry Preprocessing ( Zone k )" section, which then
    // prints the zone's grid-point count; single-zone SU2 8.5 runs print no "Reading zone k from
    // native SU2 ASCII mesh" line.
    let geometry = Regex::new(r"Geometry Preprocessing \( Zone (\d+) \)")
        .expect("valid geometry banner regex");
    let grid_points = Regex::new(r"^\s*\d+ grid points").expect("valid grid-point regex");
    let mut zones = BTreeSet::new();
    let mut zone = None;
    for line in transcript.lines() {
        if line.contains("Preprocessing") {
            zone = geometry
                .captures(line)
                .and_then(|captures| captures[1].parse::<usize>().ok());
        } else if grid_points.is_match(line) {
            zones.extend(zone);
        }
    }
    let zones_read = zones.len();
    let surface_reorientations = transcript
        .lines()
        .filter(|line| line.contains("re-orientation"))
        .map(|line| line.trim().to_string())
        .collect();
    let errors = transcript
        .lines()
        .filter(|line| line.contains("Error") && !line.contains("Exit Success"))
        .map(|line| line.trim().to_string())
        .collect();
    Su2Transcript {
        accepted: exit_status == 0 && exit_success && volume_elements_oriented,
        exit_success,
        volume_elements_oriented,
        zones_read,
        surface_reorientations,
        periodic,
        errors,
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Su2DryRun {
    pub image: String,
    pub image_digest: String,
    pub runtime: String,
    pub command: String,
    pub container_memory: ContainerMemory,
    pub config: String,
    pub exit_status: i32,
    pub runtime_s: f64,
    pub transcript_sha256: String,
    #[serde(flatten)]
    pub result: Su2Transcript,
}

/// `SU2_CFD <config>` in the pinned SU2 8.5 image on a copy of the
/// configuration's directory (its mesh and zone files), in a container sized for its `cells`, and
/// the raw transcript.
pub fn su2_dry_run(
    config: &Path,
    cells: usize,
    timeout: Duration,
) -> Result<(Su2DryRun, String), NativeError> {
    let source = config.parent().unwrap_or_else(|| Path::new("."));
    let name = config
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or_else(|| NativeError::Parse("SU2 configuration has no file name".to_string()))?
        .to_string();
    let temporary = tempfile::tempdir()?;
    let case = temporary.path().join("case");
    fs::create_dir_all(&case)?;
    for entry in fs::read_dir(source)? {
        let path = entry?.path();
        if path.is_file()
            && matches!(
                path.extension().and_then(|value| value.to_str()),
                Some("su2" | "cfg")
            )
        {
            fs::copy(&path, case.join(path.file_name().expect("listed file")))?;
        }
    }
    // Apple container's /dev/shm is too small for OpenMPI's shared-memory
    // window (as in opencad.sim.su2).
    let shell = format!(
        "export OMPI_ALLOW_RUN_AS_ROOT=1 OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 OMPI_MCA_osc=pt2pt \
         OMPI_MCA_btl_vader_backing_directory=/tmp && /opt/su2/bin/SU2_CFD {name}"
    );
    let memory = ContainerMemory::sized(SU2_MEMORY, cells)?;
    let run = run_container(&SU2, &case, &shell, &memory, timeout)?;
    let report = Su2DryRun {
        image: SU2.tag.to_string(),
        image_digest: run.digest,
        runtime: run.runtime.to_string(),
        command: run.command,
        container_memory: memory,
        config: name,
        exit_status: run.status,
        runtime_s: run.elapsed,
        transcript_sha256: hex::encode(Sha256::digest(
            normalized_transcript(&run.transcript).as_bytes(),
        )),
        result: parse_su2(&run.transcript, run.status),
    };
    Ok((report, run.transcript))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn transcript(name: &str) -> String {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures");
        fs::read_to_string(root.join(name)).unwrap()
    }

    #[test]
    fn containers_follow_the_fitted_law_between_the_floor_and_the_machine_cap() {
        let machine = Some(64 << 30);
        assert_eq!(
            container_gib(SU2_MEMORY, 104_160, machine),
            (1, Some(48), 8)
        );
        assert_eq!(
            container_gib(SU2_MEMORY, 1_821_140, machine),
            (5, Some(48), 8)
        );
        assert_eq!(
            container_gib(SU2_MEMORY, 3_567_000, machine),
            (9, Some(48), 9)
        );
        assert_eq!(
            container_gib(SU2_MEMORY, 6_919_822, machine),
            (17, Some(48), 17)
        );
        assert_eq!(
            container_gib(CHECK_MESH_MEMORY, 2_779_296, machine),
            (5, Some(48), 8)
        );
        assert_eq!(
            container_gib(CHECK_MESH_MEMORY, 6_919_822, machine),
            (12, Some(48), 12)
        );
        assert_eq!(
            container_gib(SU2_MEMORY, 40_000_000, machine),
            (93, Some(48), 48)
        );
        assert_eq!(
            container_gib(SU2_MEMORY, 6_919_822, Some(16 << 30)),
            (17, Some(0), 8)
        );
        assert_eq!(container_gib(SU2_MEMORY, 6_919_822, None), (17, None, 17));
    }

    #[test]
    fn su2_cells_sum_every_zones_volume_elements() {
        let directory = tempfile::tempdir().unwrap();
        fs::write(
            directory.path().join("zone.su2"),
            "NZONE= 2\nIZONE= 1\nNDIME= 2\nNELEM= 3\n9 0 1 2 3 0\nNMARK= 1\nMARKER_TAG= a\nMARKER_ELEMS= 7\nIZONE= 2\nNDIME= 2\n  NELEM=  5\n",
        )
        .unwrap();
        fs::write(directory.path().join("other.su2"), "NDIME= 3\nNELEM= 11\n").unwrap();
        fs::write(directory.path().join("notes.txt"), "NELEM= 1000\n").unwrap();
        let config = directory.path().join("config.cfg");
        fs::write(&config, "MESH_FILENAME= zone.su2\n").unwrap();
        assert_eq!(su2_cells(&config).unwrap(), 19);
    }

    #[test]
    fn counts_non_orthogonality_errors_as_a_failed_check() {
        let parsed =
            parse_check_mesh(&transcript("native-transcripts/swap-nodes-failed.txt")).unwrap();
        assert_eq!(parsed.failed_checks, 3);
        let errors = &parsed.metrics["non_orthogonality_errors"];
        assert_eq!(errors.count, 2);
        assert!(errors.failed);
        assert_eq!(parsed.metrics["non_orthogonality"].extreme, Some(180.0));
        assert!(!parsed.metrics["non_orthogonality"].failed);
        let order_097 = parse_check_mesh(&transcript("order-097/checkMesh.stdout.txt")).unwrap();
        assert!(!order_097.metrics.contains_key("non_orthogonality_errors"));
    }

    #[test]
    fn reads_the_order_097_failure_with_every_summary_line() {
        let parsed = parse_check_mesh(&transcript("order-097/checkMesh.stdout.txt")).unwrap();
        assert!(!parsed.mesh_ok);
        assert_eq!(parsed.failed_checks, 3);
        assert_eq!(parsed.metrics["skewness"].count, 21);
        assert_eq!(parsed.metrics["skewness"].extreme, Some(4.21999));
        assert_eq!(parsed.metrics["cell_determinant"].count, 595);
        assert_eq!(parsed.metrics["interpolation_weight"].count, 414);
        assert_eq!(parsed.metrics["non_orthogonality"].count, 32817);
        assert!(!parsed.metrics["non_orthogonality"].failed);
        assert_eq!(parsed.metrics["volume_ratio"].extreme, Some(0.0175338));
        assert!(!parsed.metrics["volume_ratio"].failed);
        assert_eq!(parsed.metrics["face_flatness"].extreme, Some(0.92506));
        assert!(!parsed.metrics.contains_key("face_concavity"));
        assert_eq!(parsed.failures.len(), 3);
    }

    #[test]
    fn reads_the_reported_face_rows_apart_from_the_failed_checks() {
        let parsed =
            parse_check_mesh(&transcript("native-transcripts/jittered-box-failed.txt")).unwrap();
        assert_eq!(parsed.failed_checks, 2);
        assert_eq!(parsed.metrics["face_tets"].count, 6);
        assert!(parsed.metrics["face_tets"].failed);
        assert_eq!(parsed.metrics["concave_cells"].count, 1);
        assert!(parsed.metrics["concave_cells"].failed);
        let concavity = &parsed.metrics["face_concavity"];
        assert_eq!((concavity.count, concavity.extreme), (7, Some(77.0172)));
        assert!(!concavity.failed);
        let flatness = &parsed.metrics["face_flatness"];
        assert_eq!((flatness.count, flatness.extreme), (10, Some(0.640193)));
        assert!(!flatness.failed);
        assert_eq!(parsed.metrics["volume_ratio"].extreme, Some(0.330313));
        assert_eq!(parsed.failures.len(), 2);
    }

    #[test]
    fn reads_inline_and_multiline_set_files() {
        let directory = tempfile::tempdir().unwrap();
        let inline = directory.path().join("concaveCells");
        fs::write(
            &inline,
            "/*--------------------------------*- C++ -*----------------------------------*\\\n\
             | =========                 |                                                 |\n\
             | \\\\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox           |\n\
             \\*---------------------------------------------------------------------------*/\n\
             FoamFile\n{\n    version     2.0;\n    format      ascii;\n\
             \x20   arch        \"LSB;label=32;scalar=64\";\n    class       faceSet;\n\
             \x20   location    \"constant/polyMesh/sets\";\n    object      concaveFaces;\n}\n\
             // * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //\n\n\
             4(120 121 171 132)\n\n\
             // ************************************************************************* //\n",
        )
        .unwrap();
        assert_eq!(parse_labels(&inline).unwrap(), vec![120, 121, 171, 132]);
        let sets = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/fixtures/order-107/constant/polyMesh/sets");
        assert_eq!(parse_labels(&sets.join("skewFaces")).unwrap().len(), 21);
        assert_eq!(
            parse_labels(&sets.join("nonOrthoFaces")).unwrap().len(),
            32_817
        );
    }

    #[test]
    fn reads_mesh_ok_with_and_without_the_severe_non_orthogonality_line() {
        let with_line =
            parse_check_mesh(&transcript("order-004-2d-determinant/checkMesh.stdout.txt")).unwrap();
        assert!(with_line.mesh_ok);
        assert_eq!(with_line.metrics["non_orthogonality"].count, 318);

        let without_line =
            parse_check_mesh(&transcript("native-transcripts/annular-sector-mesh-ok.txt")).unwrap();
        assert!(without_line.mesh_ok);
        assert_eq!(without_line.failed_checks, 0);
        assert_eq!(without_line.metrics["non_orthogonality"].count, 0);
        assert!(without_line.metrics["non_orthogonality"].extreme.is_some());
        assert!(without_line.failures.is_empty());
        assert!(
            !transcript("native-transcripts/annular-sector-mesh-ok.txt")
                .contains("severely non-orthogonal")
        );
    }

    #[test]
    fn reads_a_failure_without_the_severe_non_orthogonality_line() {
        let text = transcript("native-transcripts/folded-cell-failed.txt");
        assert!(!text.contains("severely non-orthogonal"));
        let parsed = parse_check_mesh(&text).unwrap();
        assert!(!parsed.mesh_ok);
        assert_eq!(parsed.failed_checks, 1);
        assert_eq!(parsed.metrics["face_tets"].count, 12);
        assert!(parsed.metrics["face_tets"].failed);
        assert_eq!(parsed.metrics["non_orthogonality"].count, 0);
        assert_eq!(parsed.failures.len(), 1);
    }

    #[test]
    fn the_literal_verdict_is_required_and_authoritative() {
        let error = parse_check_mesh("Mesh non-orthogonality Max: 1 average: 1\n").unwrap_err();
        assert!(error.to_string().contains("verdict"));
        let fatal = parse_check_mesh(
            "--> FOAM FATAL ERROR: (openfoam-2412)\n    face centres do not match\n\n",
        )
        .unwrap();
        assert!(!fatal.mesh_ok);
        assert_eq!(
            fatal.fatal_error.as_deref(),
            Some("face centres do not match")
        );
        assert!(parse_check_mesh("Mesh OK.\nFailed 1 mesh checks.\n").is_err());
    }

    #[test]
    fn counts_the_zones_whose_geometry_section_read_grid_points() {
        let single = transcript("native-transcripts/su2-single-zone-dry-run.txt");
        assert!(!single.contains("from native SU2 ASCII mesh"));
        let parsed = parse_su2(&single, 0);
        assert!(parsed.accepted);
        assert_eq!(parsed.zones_read, 1);
        assert_eq!(
            parsed.periodic,
            vec![Su2PeriodicMatch {
                matched_points: 262,
                max_distance_m: 1.38778e-17
            }]
        );
        let multizone = parse_su2(
            &transcript("native-transcripts/su2-multizone-dry-run.txt"),
            0,
        );
        assert!(multizone.accepted);
        assert_eq!(multizone.zones_read, 2);
        let unread = parse_su2(
            "------------------- Geometry Preprocessing ( Zone 0 ) -------------------\n\
             Error in \"void CSU2ASCIIMeshReaderFVM::ReadMetadata()\": NPOIN missing\n",
            1,
        );
        assert_eq!(unread.zones_read, 0);
        assert!(!unread.accepted);
    }

    #[test]
    fn reads_su2_acceptance_and_periodic_matching() {
        let parsed = parse_su2(
            "------------------- Geometry Preprocessing ( Zone 0 ) -------------------\n\
             Two dimensional problem.\n648 grid points.\nAll volume elements are correctly oriented.\n\
             Matched 66 points with a max distance of: 1.38778e-17.\n\nExit Success (SU2_CFD)\n",
            0,
        );
        assert!(parsed.accepted);
        assert_eq!(parsed.zones_read, 1);
        assert_eq!(
            parsed.periodic,
            vec![Su2PeriodicMatch {
                matched_points: 66,
                max_distance_m: 1.38778e-17
            }]
        );
        assert!(!parse_su2("All volume elements are correctly oriented.\n", 1).accepted);
    }
}
