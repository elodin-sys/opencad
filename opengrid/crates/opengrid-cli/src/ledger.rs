//! The cost ledger (GUIDE §6.10): `docs/performance.md` and its HTML page, generated from
//! `bench/` alone (the baseline history, the fixture list and the milestone table), so an
//! extracted repository regenerates it without the raw run records. Each milestone M1–M10 gets
//! what its capability cost in every stage rate it moved, the accepting orders' reasons, and, where
//! no acceptance exists yet, why it is pending and which source will fill it.

use std::collections::BTreeSet;
use std::path::Path;

use serde::Deserialize;

use crate::bench::{Acceptance, Baseline, BaselineSummary, rate_regression};

#[derive(Debug, Clone, Deserialize)]
pub struct Milestones {
    pub schema_version: u32,
    pub milestone: Vec<Milestone>,
}

/// One roadmap milestone as the ledger reads it.
#[derive(Debug, Clone, Deserialize)]
pub struct Milestone {
    pub id: String,
    pub title: String,
    pub status: String,
    /// Order-number prefixes (`"030"`) whose acceptances the milestone owns.
    #[serde(default)]
    pub orders: Vec<String>,
    /// Why its capability costs what it does.
    pub capability: String,
    /// Why the ledger has no accepted cost for it yet, and the source that will supply one.
    #[serde(default)]
    pub pending: Option<String>,
    /// Independently measured campaign costs kept under bench/ for standalone regeneration.
    #[serde(default)]
    pub evidence: Option<EvidenceTable>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct EvidenceTable {
    title: String,
    note: String,
    columns: Vec<String>,
    rows: Vec<Vec<String>>,
}

#[derive(Debug, Clone, Deserialize)]
struct Suite {
    fixture: Vec<SuiteFixture>,
}

#[derive(Debug, Clone, Deserialize)]
struct SuiteFixture {
    id: String,
    introduced: String,
    budget_wall_s: f64,
}

/// Markdown and HTML written side by side from one sequence of blocks.
#[derive(Default)]
struct Doc {
    markdown: String,
    html: String,
}

fn escape(value: &str) -> String {
    value
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

impl Doc {
    fn heading(&mut self, level: usize, text: &str) {
        self.markdown
            .push_str(&format!("{} {text}\n\n", "#".repeat(level)));
        self.html
            .push_str(&format!("<h{level}>{}</h{level}>", escape(text)));
    }

    fn paragraph(&mut self, text: &str) {
        self.markdown.push_str(&format!("{text}\n\n"));
        self.html.push_str(&format!("<p>{}</p>", escape(text)));
    }

    fn table(&mut self, headers: &[&str], rows: &[Vec<String>]) {
        self.markdown
            .push_str(&format!("| {} |\n", headers.join(" | ")));
        self.markdown
            .push_str(&format!("|{}\n", "---|".repeat(headers.len())));
        self.html.push_str("<table><tr>");
        for header in headers {
            self.html.push_str(&format!("<th>{}</th>", escape(header)));
        }
        self.html.push_str("</tr>");
        for row in rows {
            let cells: Vec<String> = row.iter().map(|c| c.replace('|', "\\|")).collect();
            self.markdown
                .push_str(&format!("| {} |\n", cells.join(" | ")));
            self.html.push_str("<tr>");
            for cell in row {
                self.html
                    .push_str(&format!("<td>{}</td>", escape(&cell.replace('`', ""))));
            }
            self.html.push_str("</tr>");
        }
        self.markdown.push('\n');
        self.html.push_str("</table>");
    }
}

fn order_number(order: &str) -> &str {
    order.split('-').next().unwrap_or(order)
}

fn percent(value: f64) -> String {
    format!("{:+.1} %", 100.0 * value)
}

fn rate(value: Option<f64>) -> String {
    value.map_or_else(|| "—".to_string(), |v| format!("{v:.6}"))
}

fn summary_rate(summary: &BaselineSummary, stage: &str, name: &str) -> Option<f64> {
    summary
        .stage_rates
        .get(stage)
        .and_then(|rates| rates.get(name))
        .copied()
}

/// One fixture's cost inside one milestone: the acceptance before it (None: introduced there),
/// the milestone's last acceptance, and every acceptance it owns.
struct FixtureCost<'a> {
    fixture: &'a str,
    machine: &'a str,
    before: Option<&'a Acceptance>,
    after: &'a Acceptance,
    owned: Vec<&'a Acceptance>,
}

/// `(stage, rate, before, after, cost)`.
type RateRow = (String, String, Option<f64>, Option<f64>, Option<f64>);

impl FixtureCost<'_> {
    /// One row for every rate either summary carries; the cost is the regression of `after`
    /// against `before` (positive is slower), when both exist.
    fn rows(&self) -> Vec<RateRow> {
        let mut keys = BTreeSet::new();
        for summary in self
            .before
            .map(|a| &a.summary)
            .into_iter()
            .chain([&self.after.summary])
        {
            for (stage, rates) in &summary.stage_rates {
                for name in rates.keys() {
                    keys.insert((stage.clone(), name.clone()));
                }
            }
        }
        keys.into_iter()
            .map(|(stage, name)| {
                let before = self
                    .before
                    .and_then(|a| summary_rate(&a.summary, &stage, &name));
                let after = summary_rate(&self.after.summary, &stage, &name);
                let cost = match (before, after) {
                    (Some(b), Some(a)) if b > 0.0 => Some(rate_regression(a, b, &name)),
                    _ => None,
                };
                (stage, name, before, after, cost)
            })
            .collect()
    }

    fn largest(&self) -> Option<(String, f64)> {
        self.rows()
            .into_iter()
            .filter_map(|(stage, name, _, _, cost)| {
                cost.map(|c| (format!("{stage} {name} on `{}`", self.fixture), c))
            })
            .max_by(|a, b| a.1.abs().total_cmp(&b.1.abs()))
    }
}

/// Whether `milestone` owns `fixture`'s acceptance `a`: its `orders` name the accepting order's
/// number, or `<order>/<fixture>` when one order accepted fixtures for several milestones.
fn owns(milestone: &Milestone, fixture: &str, a: &Acceptance) -> bool {
    let order = order_number(&a.order);
    milestone
        .orders
        .iter()
        .any(|o| o == order || o.split_once('/') == Some((order, fixture)))
}

fn costs<'a>(baseline: &'a Baseline, milestone: &Milestone) -> Vec<FixtureCost<'a>> {
    let mut out = Vec::new();
    for (fixture, machines) in &baseline.fixtures {
        let owns = |a: &Acceptance| owns(milestone, fixture, a);
        for (machine, history) in machines {
            let Some(first) = history.acceptances.iter().position(owns) else {
                continue;
            };
            let owned: Vec<&Acceptance> = history.acceptances.iter().filter(|a| owns(a)).collect();
            out.push(FixtureCost {
                fixture,
                machine,
                before: first.checked_sub(1).map(|i| &history.acceptances[i]),
                after: owned.last().expect("one owned acceptance"),
                owned,
            });
        }
    }
    out
}

/// The ledger's Markdown and HTML.
pub fn render(baseline: &Baseline, suite_text: &str, milestones: &Milestones) -> (String, String) {
    let suite: Option<Suite> = toml::from_str(suite_text).ok();
    let fixtures = suite.map(|s| s.fixture).unwrap_or_default();
    let mut doc = Doc::default();
    doc.html.push_str(
        "<!doctype html><meta charset=\"utf-8\"><title>OpenGrid cost ledger</title>\
         <style>body{font:14px system-ui;max-width:1100px;margin:2rem auto}table{border-collapse:collapse;margin-bottom:1rem}\
         th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}</style>",
    );
    doc.heading(1, "OpenGrid cost ledger");
    doc.paragraph(
        "Generated by `opengrid bench ledger` (`just ledger`) from `bench/baseline.json`, `bench/fixtures.toml` and \
         `bench/milestones.toml`; do not edit by hand. Each milestone lists what its capability cost in every stage \
         rate it moved (the rate at its last acceptance against the fixture's acceptance before the milestone; a \
         positive cost is slower, `_per_s` rates counted inversely), with the accepting orders' reasons. Rates are \
         single-thread release medians on the machine class shown; the raw runs are the authority.",
    );
    let mut summary_rows = Vec::new();
    let mut sections = Vec::new();
    for milestone in &milestones.milestone {
        let costs = costs(baseline, milestone);
        let introduced: Vec<&str> = fixtures
            .iter()
            .filter(|f| {
                f.introduced
                    .trim_end_matches(|c: char| c.is_ascii_alphabetic())
                    == milestone.id
            })
            .map(|f| f.id.as_str())
            .collect();
        let acceptances: usize = costs.iter().map(|c| c.owned.len()).sum();
        let largest = costs
            .iter()
            .filter_map(FixtureCost::largest)
            .max_by(|a, b| a.1.abs().total_cmp(&b.1.abs()))
            .map_or_else(
                || "—".to_string(),
                |(what, c)| format!("{} {what}", percent(c)),
            );
        let has_evidence = acceptances != 0 || milestone.evidence.is_some();
        let state = match (&milestone.pending, has_evidence) {
            (Some(_), false) => "pending".to_string(),
            (Some(_), _) => "partial".to_string(),
            (None, false) => "no stage rate".to_string(),
            (None, _) => "costed".to_string(),
        };
        summary_rows.push(vec![
            milestone.id.clone(),
            milestone.title.clone(),
            milestone.status.clone(),
            if introduced.is_empty() {
                "—".to_string()
            } else {
                introduced
                    .iter()
                    .map(|f| format!("`{f}`"))
                    .collect::<Vec<_>>()
                    .join(", ")
            },
            acceptances.to_string(),
            largest,
            state,
        ]);
        sections.push((milestone, costs, introduced));
    }
    doc.heading(2, "Milestones");
    doc.table(
        &[
            "Milestone",
            "Capability",
            "Status",
            "Fixtures introduced",
            "Acceptances",
            "Largest stage cost",
            "Ledger",
        ],
        &summary_rows,
    );
    for (milestone, costs, introduced) in sections {
        doc.heading(2, &format!("{} — {}", milestone.id, milestone.title));
        doc.paragraph(&format!(
            "Status: {}. Why it costs what it does: {}",
            milestone.status, milestone.capability
        ));
        if let Some(pending) = &milestone.pending {
            doc.paragraph(&format!("Pending: {pending}"));
        }
        if let Some(evidence) = &milestone.evidence {
            doc.heading(3, &evidence.title);
            doc.paragraph(&evidence.note);
            let columns: Vec<_> = evidence.columns.iter().map(String::as_str).collect();
            doc.table(&columns, &evidence.rows);
        }
        if costs.is_empty() {
            doc.paragraph(if introduced.is_empty() {
                "No bench acceptance belongs to this milestone."
            } else {
                "Its fixtures have no accepted run yet."
            });
            continue;
        }
        for cost in &costs {
            let total = match cost.before {
                Some(b) => format!(
                    "total {:.6} s → {:.6} s ({})",
                    b.summary.total_wall_s,
                    cost.after.summary.total_wall_s,
                    percent(cost.after.summary.total_wall_s / b.summary.total_wall_s - 1.0)
                ),
                None => format!("introduced; total {:.6} s", cost.after.summary.total_wall_s),
            };
            let budget = fixtures
                .iter()
                .find(|f| f.id == cost.fixture)
                .map_or(String::new(), |f| {
                    format!(", budget {:.1} s", f.budget_wall_s)
                });
            doc.heading(3, &format!("`{}`", cost.fixture));
            doc.paragraph(&format!(
                "Machine class `{}`: {total}{budget}; from `{}` to `{}`.",
                &cost.machine[..cost.machine.len().min(12)],
                cost.before.map_or("—", |b| b.order.as_str()),
                cost.after.order
            ));
            let rows: Vec<Vec<String>> = cost
                .rows()
                .into_iter()
                .map(|(stage, name, before, after, c)| {
                    vec![
                        stage,
                        name,
                        rate(before),
                        rate(after),
                        c.map_or("new".to_string(), percent),
                    ]
                })
                .collect();
            doc.table(&["Stage", "Rate", "Before", "After", "Cost"], &rows);
            let reasons: Vec<Vec<String>> = cost
                .owned
                .iter()
                .map(|a| vec![a.date.clone(), format!("`{}`", a.order), a.reason.clone()])
                .collect();
            doc.table(&["Date", "Order", "Reason"], &reasons);
        }
    }
    doc.heading(2, "Milestone-entry pointer changes");
    let mut changes = Vec::new();
    for (fixture, machines) in &baseline.fixtures {
        for history in machines.values() {
            for change in &history.milestone_entry_changes {
                changes.push(vec![
                    change.date.clone(),
                    format!("`{fixture}`"),
                    format!("`{}`", change.order),
                    change.reason.clone(),
                ]);
            }
        }
    }
    doc.table(&["Date", "Fixture", "Order", "Reason"], &changes);
    doc.html
        .push_str("<p>Review aid only; the JSON baselines and runs are authoritative.</p>");
    (doc.markdown, doc.html)
}

/// The acceptances that no milestone, or more than one, owns: either would drop or double a cost
/// in the ledger silently.
pub fn unassigned(baseline: &Baseline, milestones: &Milestones) -> Vec<String> {
    let mut out = BTreeSet::new();
    for (fixture, machines) in &baseline.fixtures {
        for history in machines.values() {
            for acceptance in &history.acceptances {
                let owners = milestones
                    .milestone
                    .iter()
                    .filter(|m| owns(m, fixture, acceptance))
                    .count();
                if owners != 1 {
                    out.insert(format!("{fixture}: {} ({owners} owners)", acceptance.order));
                }
            }
        }
    }
    out.into_iter().collect()
}

pub fn ledger(
    baseline_path: &Path,
    suite_path: &Path,
    milestones_path: &Path,
    markdown_path: &Path,
    html_path: &Path,
) -> Result<Vec<String>, Box<dyn std::error::Error>> {
    let baseline: Baseline = serde_json::from_str(&std::fs::read_to_string(baseline_path)?)?;
    let milestones: Milestones = toml::from_str(&std::fs::read_to_string(milestones_path)?)?;
    if milestones.schema_version != 1 {
        return Err(format!(
            "{}: schema_version {} (this ledger reads 1)",
            milestones_path.display(),
            milestones.schema_version
        )
        .into());
    }
    let missing = unassigned(&baseline, &milestones);
    if !missing.is_empty() {
        return Err(format!("acceptances no milestone owns: {missing:?}").into());
    }
    let (markdown, html) = render(
        &baseline,
        &std::fs::read_to_string(suite_path)?,
        &milestones,
    );
    std::fs::write(markdown_path, markdown)?;
    std::fs::write(html_path, html)?;
    Ok(milestones.milestone.iter().map(|m| m.id.clone()).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn root() -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    fn inputs() -> (Baseline, String, Milestones) {
        let root = root();
        (
            serde_json::from_str(
                &std::fs::read_to_string(root.join("bench/baseline.json")).unwrap(),
            )
            .unwrap(),
            std::fs::read_to_string(root.join("bench/fixtures.toml")).unwrap(),
            toml::from_str(&std::fs::read_to_string(root.join("bench/milestones.toml")).unwrap())
                .unwrap(),
        )
    }

    /// The table covers M1–M10 in order, owns every acceptance, and names the source of each
    /// pending milestone.
    #[test]
    fn the_milestone_table_covers_m1_to_m10_and_every_acceptance() {
        let (baseline, _, milestones) = inputs();
        let ids: Vec<&str> = milestones.milestone.iter().map(|m| m.id.as_str()).collect();
        assert_eq!(
            ids,
            ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9", "M10"]
        );
        assert_eq!(unassigned(&baseline, &milestones), Vec::<String>::new());
        for id in ["M9", "M10"] {
            let milestone = milestones.milestone.iter().find(|m| m.id == id).unwrap();
            let evidence = milestone.evidence.as_ref().expect("measured costs");
            assert!(
                !evidence.columns.is_empty() && !evidence.rows.is_empty(),
                "{id}"
            );
            assert!(
                evidence
                    .rows
                    .iter()
                    .all(|r| r.len() == evidence.columns.len()),
                "{id}"
            );
            if milestone.status == "in progress" {
                assert!(milestone.pending.as_ref().is_some_and(|p| !p.is_empty()));
            }
            assert!(costs(&baseline, milestone).is_empty(), "{id}");
        }
    }

    /// The committed ledger is the one the inputs generate, byte for byte, so it cannot drift
    /// from `bench/`.
    #[test]
    fn the_stored_ledger_is_the_generated_one() {
        let (baseline, suite, milestones) = inputs();
        let (markdown, html) = render(&baseline, &suite, &milestones);
        assert_eq!(render(&baseline, &suite, &milestones).0, markdown);
        let root = root();
        assert_eq!(
            std::fs::read_to_string(root.join("docs/performance.md")).unwrap(),
            markdown,
            "run `just ledger`"
        );
        assert_eq!(
            std::fs::read_to_string(root.join("docs/performance.html")).unwrap(),
            html,
            "run `just ledger`"
        );
        for evidence in milestones
            .milestone
            .iter()
            .filter_map(|m| m.evidence.as_ref())
        {
            assert!(markdown.contains(&format!("### {}", evidence.title)));
            assert!(html.contains(&format!("<h3>{}</h3>", escape(&evidence.title))));
        }
        assert!(markdown.contains("## M9 — ") && markdown.contains("## M10 — "));
    }
}
