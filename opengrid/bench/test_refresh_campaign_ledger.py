"""Exercise the science/expense join independently from the Azure receipt archive."""
import copy
import hashlib
import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import refresh_campaign_ledger as ledger


class Stage35LedgerTests(unittest.TestCase):
    @unittest.skipUnless(any((ledger.STAGE_FINE_OWNER / "book").glob("*.issued.json")),
                         "Requires the independently issued fine allocation")
    def test_signed_fine_owner_matches_the_actual_held_or_closed_account(self):
        r = ledger.reconciler()
        evidence = {}
        book, booking, run, grant = ledger.include_stage_fine_limiter(r, None, evidence)
        snapshot = book.account()
        held = [h for h in snapshot["held"] if h["occurrence_id"] == run.name]
        charges = [v for v in snapshot["closed"] if v["occurrence_id"] == run.name]
        if held:
            ledger.verify_fine_hold(grant, held, charges)
        elif charges:
            self.assertEqual(len(charges), 1)
            pin = r.sha(run / "financial-close/settled.json")
            row = r.paid_rec(charges[0], {run.name: pin}, None)
            self.assertIsNone(row["accepted_slot"])
            self.assertGreater(row["charged_seconds"], 0)
            self.assertIn("status", evidence)
        else:
            close = book.BOOK / (grant["reservation_id"] + ".settled.json")
            self.assertEqual(ledger.verify_no_create(r, (book, booking, run, grant), r.sha(close))["charged_seconds"], 0)

    @unittest.skipUnless(ledger.FINE.is_file(), "Requires the archived D133 fine-peak handback")
    def test_original_d133_handback_replays_after_design_amendment(self):
        run = (ledger.TAKEOVER / "combined-budget-public-restarts-20261128/stage35-followon-coordinator"
               / "fine-peak-live-20261129T1702Z")
        saved = (run / "coordinator-accepted-fine.json").read_bytes()
        self.assertEqual(hashlib.sha256(saved).hexdigest(),
                         "a0c9e3bfbc5e1e0aeaebe7c577793dbe730dcc5c93a9ea90ae635915e7cdf12e")
        expected = json.loads(saved)
        wrapper = Path(__file__).parent / "reproductions/stage35_ordinary_handback.py"
        returned = subprocess.check_output([
            sys.executable, "-IB", str(wrapper), expected["slot"], str(run),
            "--admission-sha256", expected["admission_sha256"], "--issued-sha256", expected["issued_sha256"],
            "--settlement", str(run / "financial-close/settled.json"),
            "--settlement-sha256", expected["settlement_sha256"], "--terminal-sha256", expected["terminal_sha256"],
        ])
        self.assertEqual(json.loads(returned), expected)

    @unittest.skipUnless(ledger.FIVE.is_file() and ledger.FINE.is_file(), "Requires the six retained native receipts")
    def test_six_historical_returns_against_current_stage_limits(self):
        def authenticated(path, pin):
            raw = path.read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), pin)
            return json.loads(raw)

        five = authenticated(ledger.FIVE, ledger.FIVE_SHA)
        fine = authenticated(ledger.FINE, ledger.FINE_SHA)
        cases = five["cases"] | {fine["slot"]: fine}
        self.assertEqual(set(cases), set(ledger.SLOTS.values()))
        current = runpy.run_path(str(ledger.ROOT / "opengrid/bench/reproductions/stage35_mature_interface/check.py"))
        self.assertEqual(fine["limits"]["interface_total_enthalpy"], 0.001)
        for slot, row in cases.items():
            with self.subTest(slot=slot):
                self.assertLessEqual(row["relative_defects"]["interface_mass"], current["RELATIVE_LIMITS"]["mass"])
                self.assertLessEqual(row["relative_defects"]["interface_total_enthalpy"], current["RELATIVE_LIMITS"]["energy"])
                for axis, limit in current["MOMENTUM_LIMITS"].items():
                    self.assertLessEqual(row["relative_defects"][f"interface_{axis}_momentum"], limit)

    def setUp(self):
        self.fine = {"slot": "0.64/peak", "terminal_sha256": "fine-terminal",
                     "limits": dict.fromkeys((*ledger.METRICS, "interface_axial_momentum", "interface_tangential_momentum"), 0.001),
                     "relative_defects": {"interface_mass": 0.0010901, "interface_total_enthalpy": 0.0014087,
                                          "interface_axial_momentum": 0.001, "interface_tangential_momentum": 0.0012}}
        self.handback = {"slot": "0.64/peak", "terminal_sha256": "fine-terminal"}
        self.five = {"cases": {slot: {"relative_defects": {"interface_mass": 0.0011, "interface_total_enthalpy": 0.0014,
                                                         "interface_axial_momentum": 0.0009, "interface_tangential_momentum": 0.00112}}
                               for slot in set(ledger.SLOTS.values()) - {self.fine["slot"]}}}

    def test_replay_keeps_clock_fields_and_predecessor_science(self):
        rows = [[*key, "123 seconds", "12.34 dollars"] for key in ledger.SLOTS]
        rows.append(["stage-35 (D133)", "1 / near-stall attempt", "18 seconds", "0.01 dollars"])
        raw = ('[[milestone]]\nid = "M9"\npending = "frozen financial narrative"\n'
               '[milestone.evidence]\ncolumns = ["machine", "level", "time", "cost"]\nrows = [\n'
               + "".join("  " + json.dumps(row) + ",\n" for row in rows) + "]\n")
        previous = raw.replace("frozen financial narrative", ledger.LEGACY + " Keep the later test result.")
        results = ledger.stage35_outcomes(self.five, self.fine, self.handback)
        output = ledger.annotated(raw, previous, results)
        self.assertEqual(ledger.annotated(raw, output, results), output)
        prior = previous.replace(ledger.LEGACY, ledger.D133)
        self.assertEqual(ledger.annotated(raw, prior, results), output)
        self.assertEqual(ledger.annotated(raw, previous.replace(ledger.LEGACY, ledger.D135), results), output)
        self.assertEqual(ledger.annotated(raw, previous.replace(ledger.LEGACY, ledger.D136), results), output)
        self.assertIn("0.12% tangential momentum", ledger.m9(output)["pending"])
        self.assertIn("meet the 0.20% mass limit and the 0.20% energy limit", ledger.m9(output)["pending"])
        merged = ledger.m9(output)
        self.assertTrue(merged["pending"].endswith("Keep the later test result."))
        self.assertEqual([row[:-1] for row in merged["evidence"]["rows"]], rows)
        self.assertEqual(merged["evidence"]["rows"][-1][-1], "—")
        self.assertTrue(all(row[-1].endswith("(pass)") for row in merged["evidence"]["rows"][:-1]))

    def test_changed_conservation_or_fine_identity_rejected(self):
        with self.assertRaisesRegex(ValueError, "fine terminal mismatch"):
            ledger.stage35_outcomes(self.five, self.fine, self.handback | {"terminal_sha256": "other"})
        for metric in ledger.METRICS:
            changed = copy.deepcopy(self.fine)
            changed["relative_defects"][metric] = 0.002
            self.assertTrue(ledger.stage35_outcomes(self.five, changed, self.handback)["0.64/peak"]["passed_both"])
            changed["relative_defects"][metric] = 0.0020001
            self.assertFalse(ledger.stage35_outcomes(self.five, changed, self.handback)["0.64/peak"]["passed_both"])
            changed["relative_defects"][metric] = float("nan")
            with self.subTest(metric=metric), self.assertRaisesRegex(ValueError, "invalid station defect"):
                ledger.stage35_outcomes(self.five, changed, self.handback)
        for axis, limit in ledger.MOMENTUM_LIMITS.items():
            changed = copy.deepcopy(self.fine)
            key = f"interface_{axis}_momentum"
            changed["relative_defects"][key] = limit
            self.assertTrue(ledger.stage35_outcomes(self.five, changed, self.handback)["0.64/peak"]["passed_all"])
            changed["relative_defects"][key] = limit + 1e-12
            self.assertFalse(ledger.stage35_outcomes(self.five, changed, self.handback)["0.64/peak"]["passed_all"])
        with self.assertRaisesRegex(ValueError, "unexpected earlier case roster"):
            ledger.stage35_outcomes({"cases": {}}, self.fine, self.handback)

    def test_cost_replay_keeps_reviewed_benchmark_without_borrowing_other_sections(self):
        raw = ('[[milestone]]\nid = "M9"\npending = "independent clock"\n'
               '[[milestone]]\nid = "M10"\nstatus = "in progress"\n'
               '[milestone.evidence]\ncolumns = ["Run", "Verdict"]\n'
               'rows = [["old", "FAIL"]]\n')
        prior = raw.replace('["old", "FAIL"]]', '["old", "FAIL"], ["new", "PASS_WITH_NOTES"]]')
        changed = prior.replace("independent clock", "invalid M9 score")
        output, count = ledger.preserve_benchmark_rows(raw, changed)
        self.assertEqual((output, count), (prior, 2))
        self.assertEqual(ledger.preserve_benchmark_rows(output, prior), (prior, 2))
        for bad in (prior.replace("old", "missing"), prior.replace("new", "old"),
                    prior.replace('"in progress"', '"complete"'), prior.replace('"M10"', '"M11"'),
                    prior.replace('"new", "PASS_WITH_NOTES"', '"new"')):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                ledger.preserve_benchmark_rows(raw, bad)
        with self.assertRaisesRegex(ValueError, "new scientific status"):
            ledger.annotated(raw, changed, {})


class PressureHoldLedgerTests(unittest.TestCase):
    def setUp(self):
        self.run = ledger.HOLD_OWNER / ledger.HOLD_RUN
        self.booking = {"coarse_authority_sha256": ledger.HOLD_GRANT,
                        "coordinator_public_sha256": ledger.HOLD_PUBLIC}
        self.grant = {"registration_attempt": 90, "formal": False, "reservation_id": "fixture"}
        self.book = Mock(BOOK=self.run.parent / "book")
        self.context = (self.book, self.booking, self.run, self.grant)
        self.r = Mock()
        self.r.ref.side_effect = lambda p: {"path": str(p), "sha256": "fixture"}
        self.owner = Mock(SCOPE="test-pressure-scope")
        self.closed = {"disposition": {"sha256": "disp"}, "owner_error": None}
        self.disp = {"run_id": self.run.name, "scope": self.owner.SCOPE, "official_score": None, "error": None}
        self.first = {"role": "changed501", "passed": True, "physical_health": True, "formal_score": None,
                      "admit_fixed": False, "native_rows": 305, "manifest_sha256": "manifest",
                      "held": {"first_definite_failure": {"update": 302, "upper_kg_s": "20.500002"}}}

    def reader(self, pin):
        evidence = {}
        with patch.object(ledger, "include_diagnostic", return_value=self.context) as include:
            ledger.include_pressure_hold(self.r, pin, evidence)
        return include.call_args.kwargs["describe"], evidence

    def test_failed_owner_and_financial_only_return_make_no_scientific_claim(self):
        describe, evidence = self.reader(None)
        args = self.r, self.owner, self.run, self.closed
        describe(*args, self.disp, "close")
        self.assertEqual(evidence["status"], "paid_awaiting_assessment")
        describe(*args, self.disp | {"error": "no native claim"}, "close")
        self.assertEqual(evidence["status"], "paid_without_scientific_result")
        describe, _ = self.reader("assessment")
        with self.assertRaisesRegex(ValueError, "scientific claim"):
            describe(*args, self.disp | {"error": "no native claim"}, "close")
        self.booking["coordinator_public_sha256"] = "foreign"
        with self.assertRaisesRegex(ValueError, "unexpected held-pressure owner"):
            self.reader(None)

    def test_single_paid_negative_binds_native_history_and_short_row_count(self):
        gate = self.first
        baseline = {"screen": "first_held_window_failed", "settled": False, "new_mesh_evidence": False,
                    "formal_score": None, "changed": gate, "fixed": None}
        result = baseline | {"arms": {"changed501": gate}, "settlement_sha256": "close", "native_bytes": 50}
        ret = {"native_bytes": 50, "arms": {"changed501": {"issue_sha256": "event", "manifest_sha256": "manifest",
                                                            "gate_sha256": "gate"}}}
        event = {"run_id": self.run.name, "phase": "changed501", "reservation_sha256": ledger.HOLD_GRANT,
                 "release_sha256": ledger.HOLD_RELEASE}
        docs = {"scientific-result.json": result, "release.json": {"files": {"window.py": "file"}},
                "changed501-issue.json": event, "manifest.json": {"issue": dict(event),
                "files": {"history.csv": {"sha256": "history"}}}, "changed501-gate.json": gate}
        self.r.doc.side_effect = lambda p, pin: docs[p.name]
        window = self.r.module.return_value
        window.read_table.return_value = (["MassFlowIn_1"], [None] * gate["native_rows"])
        window.inspect_window.return_value = gate["held"]
        self.owner.s.compare_pair.return_value = dict(baseline)
        describe, evidence = self.reader("assessment")
        args = self.r, self.owner, self.run, self.closed, self.disp | {"return": ret}, "close"
        text = describe(*args)
        self.assertIn("update 302", text)
        self.assertIn("305 updates", text)
        self.assertEqual(evidence["native_rows"], {"changed501": 305})
        self.r.safe.assert_called_once_with(self.run / "changed501/history.csv", "history")
        with self.assertRaisesRegex(ValueError, "different close"):
            describe(*args[:-1], "other close")
        window.read_table.return_value = ([], [None] * 501)
        with self.assertRaisesRegex(ValueError, "native pressure window"):
            describe(*args)
        docs["changed501-issue.json"] = event | {"phase": "fixed501"}
        with self.assertRaisesRegex(ValueError, "native event"):
            describe(*args)

    def test_matched_pair_and_zero_create_have_separate_admission(self):
        first = self.first | {"native_rows": 501, "admit_fixed": True,
                              "held": {"first_definite_failure": None, "strictly_above": True}}
        fixed = first | {"role": "fixed501", "admit_fixed": False, "held": {"strictly_below": True}}
        pair = {"changed501": first, "fixed501": fixed}
        self.assertIn("Both pressure arms", ledger.hold_screen_note("finite_window_with_matched_response", pair))
        with self.assertRaisesRegex(ValueError, "control roster"):
            ledger.hold_screen_note("finite_window_with_matched_response", {"changed501": first})
        cp = self.run / "charge.json"
        charge = {"no_create": True, "inclusive_s": 0, "actual_usd": 0}
        self.book.charged.return_value = cp, None, charge, None, None
        self.assertEqual(ledger.verify_no_create(self.r, self.context, "zero")["status"], "no_create")
        self.book.charged.return_value = cp, None, charge, None, ["VM"]
        with self.assertRaisesRegex(ValueError, "paid allocation"):
            ledger.verify_no_create(self.r, self.context, "zero")


class ContactPairLedgerTests(unittest.TestCase):
    def setUp(self):
        self.run = ledger.CONTACT_OWNER / ledger.CONTACT_RUN
        self.issue = {"coarse_authority_sha256": ledger.CONTACT_GRANT, "coordinator_public_sha256": ledger.HOLD_PUBLIC}
        self.grant = {"registration_attempt": 124, "formal": False, "reservation_id": "reservation"}
        self.r = Mock()
        self.r.ref.side_effect = lambda path: {"path": str(path), "sha256": "hash"}
        self.owner = Mock(SCOPE="contact scope")
        self.closed = {"disposition": {"sha256": "disp"}, "owner_error": None}
        self.disposition = {"run_id": self.run.name, "scope": self.owner.SCOPE, "official_score": None, "error": None}
        self.roles = ("ordinary1", "contact1")

    def reader(self, pin):
        context = (Mock(), self.issue, self.run, self.grant)
        evidence = {}
        with patch.object(ledger, "include_diagnostic", return_value=context) as include:
            self.assertEqual(ledger.include_contact_pair(self.r, pin, evidence), context)
        self.assertEqual(include.call_args.args[3], dict.fromkeys(self.roles, 1))
        return include.call_args.kwargs["describe"], evidence

    def test_no_result_possible_after_failed_owner_or_before_assessment(self):
        describe, record = self.reader(None)
        describe(self.r, self.owner, self.run, self.closed, self.disposition, "close")
        self.assertEqual(record["status"], "paid_awaiting_assessment")
        bad = self.disposition | {"error": "stock pilot rejected"}
        describe(self.r, self.owner, self.run, self.closed, bad, "close")
        self.assertEqual(record["status"], "paid_without_scientific_result")
        describe, _ = self.reader("result")
        with self.assertRaisesRegex(ValueError, "scientific claim"):
            describe(self.r, self.owner, self.run, self.closed, bad, "close")
        self.issue["coarse_authority_sha256"] = "old authority"
        with self.assertRaisesRegex(ValueError, "unexpected whole-grid contact owner"):
            self.reader(None)

    def test_zero_create_and_scientific_receipts_cannot_be_combined(self):
        for enabled, result, zero in ((False, None, "zero"), (False, "result", None), (True, "result", "zero")):
            args = ledger.SimpleNamespace(include_contact_pair=enabled, contact_pair_result_sha256=result,
                                          contact_pair_no_create_sha256=zero)
            with self.subTest(enabled=enabled, result=result, zero=zero), patch.object(ledger, "reconciler"):
                with self.assertRaisesRegex(ValueError, "compatible receipt"):
                    ledger.stage(args)
        book = Mock(BOOK=self.run.parent / "book")
        receipt = {"no_create": True, "inclusive_s": 0, "actual_usd": 0}
        book.charged.return_value = self.run / "charge.json", None, receipt, None, None
        context = book, self.issue, self.run, self.grant
        self.assertEqual(ledger.verify_no_create(self.r, context, "zero")["charged_seconds"], 0)
        book.charged.return_value = self.run / "charge.json", None, receipt | {"inclusive_s": 1}, None, None
        with self.assertRaisesRegex(ValueError, "paid allocation"):
            ledger.verify_no_create(self.r, context, "zero")

    def test_only_matching_native_pair_can_describe_positive_or_negative_measurement(self):
        gates = {role: {"passed": True, "manifest_sha256": role+"-manifest"} for role in self.roles}
        arms = {role: {"gate_sha256": role+"-gate", "issue_sha256": role+"-issue", "manifest_sha256": role+"-manifest"}
                for role in self.roles}
        events = {role: {"run_id": self.run.name, "phase": role, "rows": 1, "reservation_sha256": ledger.CONTACT_GRANT,
                         "release_sha256": ledger.CONTACT_RELEASE} for role in self.roles}
        docs = {}
        for role in self.roles:
            docs[role+"-manifest"] = {"issue": dict(events[role])}
            docs[role+"-gate"] = gates[role]
            docs[role+"-issue"] = events[role]
        self.r.doc.side_effect = lambda path, pin: docs[pin]
        self.owner.s.gate.side_effect = lambda path, role, event, timeout: gates[role]
        disposition = self.disposition | {"return": {"native_bytes": 50, "arms": arms}}
        for outcome, change in (("true_global_candidate_refused", .005), ("true_global_one_update_density_improved", -.1)):
            compare = {"outcome": outcome, "formal_score": None, "relative_squared_density_change": change,
                       "terminal_public_window_measured": False, "operating_point_137000_measured": False}
            self.owner.s.compare_pair.return_value = compare
            docs["result"] = compare | {"settlement_sha256": "close", "native_bytes": 50, "arms": gates}
            describe, evidence = self.reader("result")
            args = self.r, self.owner, self.run, self.closed, disposition, "close"
            self.assertIn("remain open", describe(*args))
            self.assertEqual(evidence["status"], outcome)
            self.assertIsNone(evidence["formal_score"])
            with self.assertRaisesRegex(ValueError, "different close or pair"):
                describe(*args[:-1], "wrong close")
        docs["contact1-issue"]["phase"] = "ordinary1"
        with self.assertRaisesRegex(ValueError, "contact native event"):
            describe(*args)


class SharedStateLedgerTests(unittest.TestCase):
    def setUp(self):
        self.run = ledger.SHARED_OWNER / ledger.SHARED_RUN
        self.roles = ("rebuild1", "carry1", "fresh1")
        booking = {"coarse_authority_sha256": ledger.SHARED_GRANT, "coordinator_public_sha256": ledger.HOLD_PUBLIC}
        self.grant = {"registration_attempt": 127, "formal": False, "reservation_id": "reservation"}
        self.context = (Mock(BOOK=self.run.parent), booking, self.run, self.grant)
        self.r = Mock()
        self.r.ref.side_effect = lambda path: {"path": str(path), "sha256": path.name}
        self.owner = Mock(SCOPE="registered shared state")
        self.own = {"run_id": self.run.name, "release_sha256": ledger.SHARED_RELEASE, "registration_sha256": ledger.SHARED_GRANT}
        self.closed = {"disposition": {"sha256": "disp"}, "owner_error": None, "overrun_s": 0,
                       "held_vm_h": 0, "verified_owner": {"sha256": "owner"}}
        self.disposition = {"run_id": self.run.name, "scope": self.owner.SCOPE, "official_score": None, "error": None}
        self.docs = {"owner": self.own}
        self.r.doc.side_effect = lambda path, pin: self.docs[pin]

    def read(self, pin):
        evidence = {}
        with patch.object(ledger, "include_diagnostic", return_value=self.context) as register:
            ledger.include_shared_state(self.r, pin, evidence)
        self.assertEqual(register.call_args.args[3], dict.fromkeys(self.roles, 1))
        note = register.call_args.kwargs["describe"](self.r, self.owner, self.run, self.closed, self.disposition, "close")
        return evidence, note

    def complete(self):
        events, gates, arms = {}, {}, {}
        for index, role in enumerate(self.roles):
            self.own[role + "_issued_utc"], self.own[role + "_ended_utc"] = str(index * 2), str(index * 2 + 1)
            events[role] = {"run_id": self.run.name, "phase": role, "rows": 1}
            gates[role] = {"role": role, "passed": True, "manifest_sha256": role + "-manifest"}
            arms[role] = {"issue_sha256": role + "-issue", "gate_sha256": role + "-gate", "manifest_sha256": role + "-manifest"}
            self.docs.update({role + "-issue": dict(events[role]), role + "-gate": gates[role],
                              role + "-manifest": {"issue": dict(events[role])}})
        self.owner.s.issue.side_effect = lambda role, *args: events[role]
        self.owner.s.gate.side_effect = lambda path, role, event, timeout: gates[role]
        self.disposition["return"] = {"arms": arms, "native_bytes": 99}
        return gates

    def test_qualified_comparison_and_returned_negative(self):
        gates = self.complete()
        self.assertEqual(self.read(None)[0]["status"], "paid_awaiting_assessment")
        for outcome, change, wording in (("fresh_current_state_reduces_second_sample", -0.08, "settling window"),
                                         ("fresh_current_state_second_sample_refused", 0.03, "Stop this correction")):
            comparison = {"outcome": outcome, "second_relative_squared_density_change": change, "formal_score": None,
                          "historical_unaltered_trajectory": {51: {"log10_rms": -9}, 52: {"log10_rms": -8.9}},
                          "one_sample_residual_over_allowance": 11.2, "quiet_branch_equal": {"375431": True, "97720": True},
                          "terminal_public_window_measured": False, "operating_point_137000_measured": False}
            self.owner.s.compare_pair.return_value = comparison
            self.docs["assessed"] = json.loads(json.dumps(comparison | {"native_bytes": 99, "arms": gates, "settlement_sha256": "close"}))
            evidence, note = self.read("assessed")
            self.assertEqual(evidence["status"], outcome)
            self.assertEqual(evidence["native_rows"], dict.fromkeys(self.roles, 1))
            self.assertIsNone(evidence["formal_score"])
            self.assertIn(wording, note)
        self.docs["fresh1-issue"]["phase"] = "carry1"
        with self.assertRaisesRegex(ValueError, "native event"):
            self.read("assessed")
        self.disposition["return"]["arms"].pop("carry1")
        with self.assertRaisesRegex(ValueError, "missing shared-state native role"):
            self.read(None)

    def test_stopped_partial_and_crossed_or_substituted_receipts(self):
        self.own.update(rebuild1_issued_utc="1", rebuild1_ended_utc="2", carry1_issued_utc="3")
        self.disposition["error"] = "native return guard refused"
        evidence, note = self.read(None)
        self.assertEqual(evidence["native_processes_ended"], ["rebuild1"])
        self.assertEqual(evidence["issued_roles"], ["rebuild1", "carry1"])
        self.assertIsNone(evidence["formal_score"])
        self.assertIn("1 of three", note)
        with self.assertRaisesRegex(ValueError, "scientific claim"):
            self.read("assessed")
        self.own["carry1_issued_utc"] = "1"
        with self.assertRaisesRegex(ValueError, "reversed"):
            self.read(None)
        self.grant["registration_attempt"] = 124
        with self.assertRaisesRegex(ValueError, "unexpected shared-state owner"):
            self.read(None)

    def test_no_create_has_no_paid_roles_or_score(self):
        self.docs["zero"] = {"reservation_id": self.grant["reservation_id"]}
        self.context[0].charged.return_value = (self.run / "charge.json", None,
                                                {"no_create": True, "inclusive_s": 0, "actual_usd": 0}, None, None)
        record = ledger.verify_no_create(self.r, self.context, "zero")
        self.assertEqual((record["status"], record["charged_seconds"], record["formal_score"]), ("no_create", 0, None))
        for enabled, pin in ((False, None), (True, "assessed")):
            args = ledger.SimpleNamespace(include_shared_state=enabled, shared_state_result_sha256=pin,
                                          shared_state_no_create_sha256="zero")
            with self.subTest(enabled=enabled), patch.object(ledger, "reconciler"), self.assertRaisesRegex(ValueError, "compatible receipt"):
                ledger.stage(args)

    @unittest.skipUnless((ledger.BOOK / "closed-contact-pair-20261130/review.json").is_file(),
                         "Requires the published 38-allocation predecessor")
    def test_38_allocation_publication_replays_byte_for_byte(self):
        publisher = ledger.reconciler()
        directory = ledger.BOOK / "closed-contact-pair-20261130"
        review = publisher.doc(directory / "review.json", "ee5193fa93b320e3364fa757e37fd5821846d0119521b1de41c9a617b0423a9e")
        inventory = publisher.readref(review["inventory"])
        self.assertEqual(inventory["paid_count"], 38)
        self.assertNotIn(ledger.SHARED_RUN, [row["occurrence_id"] for row in inventory["subsequent_charges"]])
        pages = {name: (directory / name).read_bytes() for name in publisher.PAGES.values()}
        with tempfile.TemporaryDirectory() as folder:
            rendered = publisher.ordinary.render({"milestones.toml": pages["milestones.toml"]}, pages, Path(folder))
        self.assertEqual({key: hashlib.sha256(rendered[name]).hexdigest() for key, name in publisher.PAGES.items()}, review["outputs"])


class StageMatureLimiterLedgerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        owner_path = patch.object(ledger, "STAGE_MATURE_OWNER", directory)
        owner_path.start()
        self.addCleanup(owner_path.stop)
        self.run = directory / ledger.STAGE_MATURE_RUN
        self.run.mkdir()
        (self.run / "independent-vm.json").write_text("{}")
        self.booking = {"coarse_authority_sha256": ledger.STAGE_MATURE_GRANT, "coordinator_public_sha256": ledger.HOLD_PUBLIC}
        self.grant = {"scope": "stage35-mature-peak-stock-then-limiter-eight", "machine": "stage-35",
                      "level": "public-short", "native_rows": {"stock": 8, "candidate_if_original_repeats": 8},
                      "release_sha256": ledger.STAGE_MATURE_RELEASE, "registration_attempt": 182,
                      "registration_entry_sha256": ledger.STAGE_MATURE_ROW, "formal": False,
                      "predecessor_settlement_sha256": ledger.SHARED_SETTLEMENT, "reservation_id": "reservation"}
        self.book = Mock(BOOK=directory / "book")
        self.book.admitted.return_value = self.booking, self.run, self.grant
        contract = ledger.SimpleNamespace(ISSUE="issue", SCOPE=self.grant["scope"])
        self.owner = ledger.SimpleNamespace(s=contract, verify=Mock(), f=ledger.SimpleNamespace(n=self.book), assess=Mock())
        self.r = Mock()
        self.r.finance = ledger.SimpleNamespace()
        self.r.module.return_value = self.owner
        self.predecessor = Mock(return_value="earlier paid row")
        self.charge = {"machine": "stage-35", "occurrence_id": self.run.name,
                       "charged_seconds": 314.5, "charge_ref": "paid"}
        self.closed = {"run_id": self.run.name, "charge": "paid", "disposition": "outcome", "held_vm_h": 0,
                       "closed_utc": "now", "owner_error": None, "overrun_s": 0}
        self.close_ref = {"path": "account/financial-close/settled.json", "sha256": "close"}
        self.outcome = {"run_id": self.run.name, "scope": contract.SCOPE, "official_score": None, "error": None}
        self.book.positive.return_value = self.charge
        self.docs = {ledger.STAGE_MATURE_RELEASE: {"files": {"owner.py": "source"}}, "close": self.closed, "zero": {}}
        self.r.doc.side_effect = lambda path, pin: self.docs[pin]
        self.r.readref.side_effect = lambda ref: {"paid": {"actual_usd": 1.73}, "outcome": self.outcome}[ref]
        self.r.ref.side_effect = lambda p: self.close_ref if p.name == "settled.json" else {"path": str(p), "sha256": p.name}

    def register(self, assessment):
        self.r.paid_rec = self.predecessor
        evidence = {}
        context = ledger.include_stage_mature_limiter(self.r, assessment, evidence)
        return context, evidence

    def pay(self, assessment):
        _, evidence = self.register(assessment)
        row = self.r.paid_rec(self.charge, {self.run.name: "close"}, None)
        self.assertIsNone(row["accepted_slot"])
        self.assertEqual(row["ledger_cells"][:3], ["stage-35", "1 / mature peak limiter diagnostic", "4380059"])
        self.assertEqual((row["charged_seconds"], row["estimated_compute_usd"]), (314.5, 1.73))
        self.assertIsNone(evidence["formal_score"])
        return evidence

    def returned(self, candidate_counts=None):
        roles = ["stock"] if candidate_counts is None else ["stock", "candidate"]
        heat = {"stock_cold_counts": [0, 1] if candidate_counts is None else [2, 0],
                "stock_zone_minima_K": [105.0, 96.5] if candidate_counts is None else [89.5, 105.0],
                "stock_trigger": {"persisting_original_rotor_ids": [] if candidate_counts is None else [2406162]}}
        if candidate_counts is not None:
            heat.update(candidate_cold_counts=candidate_counts, candidate_zone_minima_K=[99.0 if n else 101.0 for n in candidate_counts],
                        full_recovery=not any(candidate_counts),
                        per_original_tip={"2406162": {"candidate_minus_stock_K": 5.5}})
        self.outcome["return"] = {"roles": roles, "formal_score": None, "native_bytes": 1240}
        self.docs["assessed"] = {"enrollment": ledger.STAGE_MATURE_ROW, "production_qualified": False,
                                 "continuous_U8001_identified": False, "data": {k: {"native": list(range(8))} for k in roles},
                                 "mature_thermal": heat}
        self.owner.assess.return_value = {"status": "original_did_not_reproduce_candidate_withheld" if candidate_counts is None
                                         else "two_registered_arms", "formal_score": None, "settlement": self.close_ref,
                                         "result_sha256": "assessed"}

    def test_stock_only_partial_and_complete_thermal_return(self):
        for counts in (None, [1, 1], [0, 0]):
            with self.subTest(counts=counts):
                self.returned(counts)
                self.assertEqual(self.pay(None)["status"], "paid_awaiting_assessment")
                evidence = self.pay("assessed")
                self.assertEqual(evidence["stock_cold_counts"], self.docs["assessed"]["mature_thermal"]["stock_cold_counts"])
                if counts is None:
                    self.assertEqual(evidence["native_rows"], {"stock": 8})
                    self.assertNotIn("candidate_cold_counts", evidence)
                else:
                    self.assertEqual(evidence["native_rows"], {"stock": 8, "candidate": 8})
                    self.assertEqual(evidence["candidate_cold_counts"], counts)
                    self.assertEqual(evidence["full_thermal_recovery"], not any(counts))
                    self.assertIn("2406162", evidence["per_original_tip"])

    def test_stopped_paid_and_wrong_result_cannot_claim_science(self):
        self.outcome["error"] = "startup failed"
        self.assertEqual(self.pay(None)["status"], "paid_without_scientific_result")
        with self.assertRaisesRegex(ValueError, "incomplete Stage 35"):
            self.pay("assessed")
        self.owner.assess.assert_not_called()
        self.outcome["error"] = None
        self.returned([1, 0])
        self.owner.assess.return_value["settlement"] = {"sha256": "another close"}
        with self.assertRaisesRegex(ValueError, "foreign Stage 35"):
            self.pay("assessed")
        self.returned([0, 0])
        self.docs["assessed"]["data"]["candidate"]["native"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete Stage 35 thermal"):
            self.pay("assessed")
        self.grant["predecessor_settlement_sha256"] = "different previous close"
        with self.assertRaisesRegex(ValueError, "grant or predecessor"):
            self.register(None)

    def test_zero_create_separate_from_paid_account_and_inherited_history(self):
        ctx, evidence = self.register(None)
        self.book.charged.return_value = (self.run / "charge", None, {"no_create": True, "inclusive_s": 0, "actual_usd": 0}, None, None)
        evidence.update(ledger.verify_no_create(self.r, ctx, "zero"))
        self.assertEqual((evidence["status"], evidence["charged_seconds"]), ("no_create", 0))
        self.assertNotIn("native_rows", evidence)
        self.book.positive.assert_not_called()
        self.owner.assess.assert_not_called()
        self.assertEqual(self.r.paid_rec({"occurrence_id": ledger.SHARED_RUN}, {}, None), "earlier paid row")
        self.predecessor.assert_called_once()
        args = ledger.SimpleNamespace(include_stage_mature_limiter=True, stage_mature_limiter_result_sha256="assessed",
                                      stage_mature_limiter_no_create_sha256="zero")
        with patch.object(ledger, "reconciler"), self.assertRaisesRegex(ValueError, "compatible receipt"):
            ledger.stage(args)

    def test_retry_requires_the_separate_paid_predecessor_and_keeps_partial_science(self):
        directory = self.run.parent / "retry-owner"
        self.run = directory / "s35short-0000000000000184"
        self.run.mkdir(parents=True)
        (self.run / "independent-vm.json").write_text("{}")
        self.grant.update(run_id=self.run.name, registration_attempt=184, registration_entry_sha256=ledger.STAGE_PLATFORM_ROW,
                          release_sha256=ledger.STAGE_PLATFORM_RELEASE, predecessor_settlement_sha256=ledger.STAGE_MATURE_SETTLEMENT)
        self.booking["coarse_authority_sha256"] = "grant.json"
        self.book.admitted.return_value = self.booking, self.run, self.grant
        self.charge["occurrence_id"] = self.closed["run_id"] = self.outcome["run_id"] = self.run.name
        self.docs[ledger.STAGE_PLATFORM_RELEASE] = {"files": {"owner.py": "successor source"}}
        self.returned([1, 0])
        self.docs["assessed"]["enrollment"] = ledger.STAGE_PLATFORM_ROW
        evidence = {}
        self.r.paid_rec = self.predecessor
        with patch.object(ledger, "STAGE_PLATFORM_OWNER", directory):
            ledger.include_stage_platform_retry(self.r, "assessed", evidence)
            row = self.r.paid_rec(self.charge, {self.run.name: "close"}, None)
            self.assertIsNone(row["accepted_slot"])
            self.assertEqual(row["ledger_cells"][1], "1 / mature peak limiter retry")
            self.assertEqual(evidence["candidate_cold_counts"], [1, 0])
            self.assertFalse(evidence["full_thermal_recovery"])
            self.assertEqual(self.r.paid_rec({"occurrence_id": ledger.STAGE_MATURE_RUN}, {}, None), "earlier paid row")
            self.grant["predecessor_settlement_sha256"] = ledger.SHARED_SETTLEMENT
            with self.assertRaisesRegex(ValueError, "grant or predecessor"):
                ledger.include_stage_platform_retry(self.r, None, {})
            self.grant["predecessor_settlement_sha256"] = ledger.STAGE_MATURE_SETTLEMENT
            self.booking["coarse_authority_sha256"] = "other signed grant"
            with self.assertRaisesRegex(ValueError, "retry occurrence"):
                ledger.include_stage_platform_retry(self.r, None, {})

    def test_stage_runtime_charge_keeps_a_native_failure_separate_from_physics(self):
        directory = self.run.parent / "runtime-owner"
        self.run = directory / "s35short-0000000000000185"
        self.run.mkdir(parents=True)
        self.booking["coarse_authority_sha256"] = "grant.json"
        self.grant.update(run_id=self.run.name, registration_attempt=185, registration_entry_sha256=ledger.STAGE_RUNTIME_ROW,
                          release_sha256=ledger.STAGE_RUNTIME_RELEASE, predecessor_settlement_sha256=ledger.STAGE_PLATFORM_SETTLEMENT)
        self.book.admitted.return_value = self.booking, self.run, self.grant
        self.charge["occurrence_id"] = self.closed["run_id"] = self.outcome["run_id"] = self.run.name
        self.docs[ledger.STAGE_RUNTIME_RELEASE] = {"files": {"owner.py": "runtime source"}}
        self.outcome["error"] = "stock solver exited with code 53 before the first update"
        self.r.paid_rec = self.predecessor
        evidence = {}
        with patch.object(ledger, "STAGE_RUNTIME_OWNER", directory):
            ledger.include_stage_runtime_repair(self.r, None, evidence)
            row = self.r.paid_rec(self.charge, {self.run.name: "close"}, None)
            self.assertIsNone(row["accepted_slot"])
            self.assertEqual(row["ledger_cells"][1], "1 / mature peak MPI runtime repair")
            self.assertEqual(evidence["status"], "paid_without_scientific_result")
            self.assertNotIn("assessment", evidence)
            self.grant["predecessor_settlement_sha256"] = ledger.STAGE_MATURE_SETTLEMENT
            with self.assertRaisesRegex(ValueError, "grant or predecessor"):
                ledger.include_stage_runtime_repair(self.r, None, {})

    @unittest.skipUnless((ledger.BOOK / "closed-stage-mature-startup-20261130/review.json").is_file(),
                         "Requires the published 40-allocation predecessor")
    def test_first_platform_failure_keeps_its_separate_charge_and_zero_physics(self):
        path = ledger.BOOK / "closed-stage-mature-startup-20261130/review.json"
        report, inventory = ledger.reconciler().previous(ledger.SimpleNamespace(
            previous=path, previous_sha256="c056b89166a3f93b4180cf5743135a3c538d6ce976105d646b817aba98becbd4"))
        self.assertEqual(inventory["paid_count"], 40)
        evidence = report["stage_mature_limiter"]
        self.assertEqual(evidence["status"], "paid_without_scientific_result")
        self.assertEqual(evidence["settlement"]["sha256"], ledger.STAGE_MATURE_SETTLEMENT)
        self.assertNotIn("assessment", evidence)
        paid, = [r for r in inventory["subsequent_charges"] if r["occurrence_id"] == ledger.STAGE_MATURE_RUN]
        self.assertAlmostEqual(paid["charged_seconds"], 342.502209)
        self.assertIsNone(paid["accepted_slot"])

    @unittest.skipUnless((ledger.BOOK / "closed-shared-state-20261130/review.json").is_file(),
                         "Requires the published 39-allocation predecessor")
    def test_predecessor_preserves_all_39_charges_and_its_reviewed_physics(self):
        path = ledger.BOOK / "closed-shared-state-20261130/review.json"
        report, inventory = ledger.reconciler().previous(ledger.SimpleNamespace(
            previous=path, previous_sha256="52f008510b8c1328d9099fcdf72002517e8589078e59dd835d3efb9833384aad"))
        self.assertEqual(inventory["paid_count"], 39)
        self.assertEqual(report["accepted_stage35_cases"], 6)
        self.assertEqual(report["shared_state"]["settlement"]["sha256"], ledger.SHARED_SETTLEMENT)
        self.assertEqual(report["shared_state"]["native_rows"], {"rebuild1": 1, "carry1": 1, "fresh1": 1})
        self.assertNotIn(ledger.STAGE_MATURE_RUN, [item["occurrence_id"] for item in inventory["subsequent_charges"]])


class StageFineLimiterLedgerTests(unittest.TestCase):
    def setUp(self):
        StageMatureLimiterLedgerTests.setUp(self)
        self.directory = self.run.parent / "fine-owner"
        self.run = self.directory / "s35fine-0000000000000187"
        self.run.mkdir(parents=True)
        (self.run / "independent-vm.json").write_text("{}")
        fine = patch.object(ledger, "STAGE_FINE_OWNER", self.directory)
        fine.start()
        self.addCleanup(fine.stop)
        self.grant.update(scope="stage35-fine-peak-eight-limiter", run_id=self.run.name, registration_attempt=187,
                          registration_entry_sha256=ledger.STAGE_FINE_ROW, release_sha256=ledger.STAGE_FINE_RELEASE,
                          predecessor_settlement_sha256=ledger.STAGE_RUNTIME_SETTLEMENT, max_vm_seconds=1799,
                          native_rows={"stock": 8, "candidate_if_original_repeats_and_time": 8})
        self.owner.s.SCOPE = self.outcome["scope"] = self.grant["scope"]
        self.booking["coarse_authority_sha256"] = "grant.json"
        self.book.admitted.return_value = self.booking, self.run, self.grant
        self.charge["occurrence_id"] = self.closed["run_id"] = self.outcome["run_id"] = self.run.name
        self.docs[ledger.STAGE_FINE_RELEASE] = {"files": {"fine_owner.py": "fine-source"}}
        self.closed["verified_owner"] = {"sha256": "owner"}
        self.docs["owner"] = {"run_id": self.run.name, "native_issued_utc": None}

    def pay(self, assessment):
        self.r.paid_rec = self.predecessor
        evidence = {}
        ctx = ledger.include_stage_fine_limiter(self.r, assessment, evidence)
        self.assertIs(ctx[0], self.book)
        self.assertEqual(self.r.paid_rec({"occurrence_id": ledger.STAGE_MATURE_RUN}, {}, None), "earlier paid row")
        row = self.r.paid_rec(self.charge, {self.run.name: "close"}, None)
        self.assertIsNone(row["accepted_slot"])
        self.assertEqual(row["ledger_cells"][:3], ["stage-35", "0.64 / mature peak limiter diagnostic", "16764499"])
        self.assertEqual((row["charged_seconds"], row["estimated_compute_usd"]), (314.5, 1.73))
        return evidence

    @staticmethod
    def arm(tips, cold_counts):
        rotor_min = min(55.0 if cold_counts[0] else 280., *tips)
        stator_min = 94.0 if cold_counts[1] else 245.0
        zones = [{"points": n, "cold_count": cold, "invalid_rows": 0, "minimum": {"K": low}}
                 for n, cold, low in zip((9397683, 7645869), cold_counts, (rotor_min, stator_min), strict=True)]
        zones[0]["spots"] = {str(g): {"K": t} for g, t in zip(ledger.STAGE_FINE_TIPS, tips, strict=True)}
        return {"all_cores": 368, "station": [{"mass": {"relative_gap": 0.002}, "enthalpy": {"relative_gap": 0.0021}}] * 8,
                "initial_update_pressure": {"native_rows": 8, "out_of_band": [{"outer": 2}]},
                "field_integrals": {"whole_stage_signed_pct": -0.25},
                "probes": {str(g): {"temperature_K": [t] * 8} for g, t in zip(ledger.STAGE_FINE_TIPS, tips, strict=True)},
                "remaining": [g for g, t in zip(ledger.STAGE_FINE_TIPS, tips, strict=True) if t < 100.],
                "zones": zones, "all_zones_recovered": not any(cold_counts)}

    def returned(self, stock, candidate, disposition, status):
        arms = {"stock": stock} if candidate is None else {"stock": stock, "candidate": candidate}
        self.outcome["return"] = {"roles": list(arms), "formal_score": None, "native_bytes": 1240, "end_disposition": disposition}
        self.docs["assessed"] = {"enrollment": ledger.STAGE_FINE_ROW, "production_qualified": False, "data": arms,
                                 "disposition": disposition, "terminal_design_assessed": False,
                                 "continuous_original_update_12501_assessed": False}
        self.owner.assess.return_value = {"status": status, "formal_score": None, "settlement": self.close_ref, "result_sha256": "assessed"}

    def test_fine_original_cohort_time_deferral_partial_and_complete(self):
        mixed = self.arm([95., 102., 110.], [1, 0])
        for disposition, status, stock, candidate, recovered in (
            ("candidate-untested-no-original-tip-cold-at-stock-end", "original_did_not_reproduce_candidate_withheld",
             self.arm([101., 102., 103.], [1, 0]), None, None),
            ("candidate-untested-time-budget", "stock_returned_candidate_withheld_for_time", mixed, None, None),
            ("matched-candidate-returned", "two_registered_arms", mixed, self.arm([99., 120., 130.], [1, 1]), False),
            ("matched-candidate-returned", "two_registered_arms", mixed, self.arm([100., 120., 130.], [0, 0]), True)):
            with self.subTest(disposition=disposition, recovered=recovered):
                self.returned(stock, candidate, disposition, status)
                self.assertEqual(self.pay(None)["status"], "paid_awaiting_assessment")
                evidence = self.pay("assessed")
                self.assertEqual(evidence["status"], status)
                self.assertEqual(evidence["native_rows"], {"stock": 8, "candidate": 8} if candidate else {"stock": 8})
                self.assertEqual(evidence.get("full_thermal_recovery"), recovered)
                self.assertEqual(evidence["persisting_original_rotor_ids"], stock["remaining"])
                self.assertTrue(evidence["native_controls"]["stock"]["interface_mass_pass"])
                self.assertFalse(evidence["native_controls"]["stock"]["interface_energy_pass"])
                self.assertEqual(evidence["native_controls"]["stock"]["pressure_outside_rows"], [2])
                if candidate:
                    self.assertEqual(evidence["per_original_tip_change_K"]["8899188"], 20.0)

    def test_fine_setup_failure_is_distinct_from_unknown_native_progress(self):
        self.outcome["error"] = "technical failure"
        self.assertEqual(self.pay(None)["status"], "paid_before_native_issue")
        self.docs["owner"]["native_issued_utc"] = "now"
        evidence = self.pay(None)
        self.assertEqual(evidence["status"], "paid_without_scientific_result")
        self.assertNotIn("full_thermal_recovery", evidence)
        with self.assertRaisesRegex(ValueError, "incomplete Stage 35"):
            self.pay("assessed")
        self.owner.assess.assert_not_called()

    def test_charged_aborted_arm_can_retain_only_the_separately_verified_stock(self):
        pin = "a" * 64
        self.outcome["error"] = "candidate reduction stopped; partial-stock-status=" + pin
        self.docs["owner"]["native_issued_utc"] = "now"
        temperatures = dict(zip(map(str, ledger.STAGE_FINE_TIPS), (86.5, 102., 94.), strict=True))
        partial = {"status": "verified_stock_evidence_from_aborted_occurrence", "native_rows": 8,
                   "remaining_original_ids": [8898380, 8899188], "original_tip_K": temperatures,
                   "zone_minimum_K": [86.5, 245.], "paired_result": False, "formal_score": None}
        self.docs[pin] = partial
        self.owner.assess.return_value = {"status": "charged_without_scientific_claim", "settlement": self.close_ref,
                                         "partial_stock_receipt_sha256": pin, "partial_stock": partial, "formal_score": None}
        ev = self.pay(None)
        self.assertEqual(ev["status"], "paid_aborted_with_verified_stock")
        self.assertEqual(ev["native_rows"], {"stock": 8})
        self.assertEqual(ev["original_tip_endpoint_K"]["stock"], temperatures)
        self.assertNotIn("full_thermal_recovery", ev)
        self.owner.assess.return_value["partial_stock_receipt_sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "foreign fine abort-stock"):
            self.pay(None)

    def test_fine_rejects_foreign_grid_point_cohort_branch_and_predecessor(self):
        stock = self.arm([105., 120., 128.], [0, 0])
        self.returned(stock, None, "candidate-untested-time-budget", "stock_returned_candidate_withheld_for_time")
        with self.assertRaisesRegex(ValueError, "remaining cold tips"):
            self.pay("assessed")
        stock["zones"][0]["points"] = 2541800
        with self.assertRaisesRegex(ValueError, "incomplete fine"):
            self.pay("assessed")
        self.grant["predecessor_settlement_sha256"] = ledger.STAGE_PLATFORM_SETTLEMENT
        with self.assertRaisesRegex(ValueError, "grant or predecessor"):
            self.pay(None)

    def test_fine_hold_cannot_be_counted_as_paid_or_as_another_machine(self):
        hold = {"machine": "stage-35", "reservation_id": "reservation", "max_vm_seconds": 1799}
        expected = {"reservation_id": "reservation", "max_vm_seconds": 1799}
        ledger.verify_fine_hold(expected, [hold], [])
        for held, paid in (([hold], [self.charge]), ([], []), ([hold, hold], []),
                           ([dict(hold, machine="rotor-37")], []), ([dict(hold, max_vm_seconds=1200)], [])):
            with self.subTest(held=held, paid=paid), self.assertRaisesRegex(ValueError, "signed book"):
                ledger.verify_fine_hold(expected, held, paid)

    @unittest.skipUnless((ledger.BOOK / "closed-stage-native-runtime-20261130/review.json").is_file(),
                         "Requires the authentic 42-allocation Stage 35 predecessor")
    def test_prefine_book_retains_42_charges_and_all_six_d136_interface_passes(self):
        path = ledger.BOOK / "closed-stage-native-runtime-20261130/review.json"
        review, snapshot = ledger.reconciler().previous(ledger.SimpleNamespace(
            previous=path, previous_sha256="2fb05952ebfbb8dd724a22e37a1d1e3fe688ca0c9e80304804ad97e32be13fa6"))
        self.assertEqual(snapshot["paid_count"], 42)
        self.assertEqual(review["stage_runtime_repair"]["settlement"]["sha256"], ledger.STAGE_RUNTIME_SETTLEMENT)
        self.assertEqual(review["stage35_interface_checks"]["passed_both"], review["stage35_interface_checks"]["returned"])
        self.assertEqual(review["stage35_interface_checks"]["passed_both"], 6)
        self.assertEqual(review["stage35_interface_checks"]["limits"], ledger.STATION_LIMITS)


class SstTermLedgerTests(unittest.TestCase):
    def setUp(self):
        self.sites = [(o,g) for o in (4,5) for g in (6702244,8907632)]
        self.raw = {"status":"complete_targeted_rows", "raw_log_sha256":"a"*64, "active_ranks":368,
                    "distinct_advancing_cores":368, "same_first_failure_and_prefix_as_194":False,
                    "nonfinite_stages":[], "incomplete":[],
                    "snapshots":[{"outer":o,"gid":g,"rank":15,"first_nonfinite_observed_operation":None}
                                 for o,g in self.sites]}
        self.diag = {"rhs_location":{"whole_log_sha256":"a"*64,"sst_k_terms":self.raw}}

    def test_complete_partial_missing_and_unassessed_stage_rows_are_distinct(self):
        evidence = {}
        self.assertIn("4 of 4", ledger.sst_term_note(self.diag,evidence,"Eight native updates."))
        self.assertNotIn("formal_score", evidence["sst_k_terms"])
        last = self.raw["snapshots"][-1]
        last["first_nonfinite_observed_operation"] = {"kind":"source","other":8907632,"value":"nan"}
        self.raw["nonfinite_stages"] = [{"outer":5,"gid":8907632,"terms":["source"]}]
        self.assertIn("source", ledger.sst_term_note(self.diag,evidence,"Native stop."))
        self.assertEqual(evidence["sst_k_terms"]["complete_site_updates"][-1]["rank"],15)
        self.raw.update(status="partial_targeted_rows", snapshots=[],nonfinite_stages=[],
                        incomplete=[{"outer":o,"gid":g,"owner":15 if o==4 else None,"observed_nonfinite":[]}
                                    for o,g in self.sites])
        ledger.sst_term_note(self.diag,evidence,"Stopped.")
        self.assertEqual(len(evidence["sst_k_terms"]["partial_site_updates"]),4)
        self.assertEqual(evidence["sst_k_terms"]["complete_site_updates"],[])
        for row in self.raw["incomplete"]:
            row["owner"] = None
        self.raw["status"] = "no_targeted_rows"
        self.assertIn("0 of 4", ledger.sst_term_note(self.diag,evidence,"Stopped."))
        for status in ("unassessed","unobserved"):
            self.diag["rhs_location"]["sst_k_terms"] = {"status":status,"reason":"incomplete native capture"}
            ledger.sst_term_note(self.diag,evidence,"Stopped.")
            self.assertEqual(evidence["sst_k_terms"],{"status":status,"reason":"incomplete native capture"})

    def test_foreign_log_partial_core_coverage_and_duplicate_site_rejected(self):
        for changes in ({"raw_log_sha256":"b"*64},{"distinct_advancing_cores":367},
                        {"snapshots":[self.raw["snapshots"][0]]*4},{"status":"partial_targeted_rows"}):
            with self.subTest(changes=changes), patch.dict(self.raw,changes), self.assertRaises(ValueError):
                ledger.sst_term_note(self.diag,{}, "Solver stopped.")

    def test_sst_grant_binds_registered_row_exact_kit_and_predecessor(self):
        grant={"run_id":"one-sst", "registration_attempt":195,"registration_entry_sha256":ledger.STAGE_SST_ROW,
               "formal":False,"same_boot_stock":False,"predecessor_settlement_sha256":ledger.STAGE_TARGET_TIME_SETTLEMENT,
               "binary_sha256":"base","diagnostic_binary_sha256":"passive-observer","prebulk_upload_bytes":12_397_360,
               "prebulk_release_sha256":ledger.STAGE_SST_KIT,"qualification_sha256":"proof",
               "original_target_sha256":ledger.STAGE_RHS_CONTROL,"target_seconds":200,"case":"fine-mature-peak-sst-term-replay"}
        booking={"coordinator_public_sha256":ledger.HOLD_PUBLIC,"coarse_authority_sha256":"grant"}
        reader=Mock()
        reader.ref.return_value={"sha256":"grant"}
        ctx=(Mock(),booking,ledger.STAGE_SST_OWNER/grant["run_id"],grant)
        with patch.object(ledger,"include_diagnostic",return_value=ctx):
            self.assertEqual(ledger.include_stage_sst_term_replay(reader,None,{}),ctx)
            for key,other in (("prebulk_upload_bytes",12_391_038),("case","fine-mature-peak-rhs-location"),
                              ("prebulk_release_sha256","changed"),("predecessor_settlement_sha256",ledger.STAGE_RHS_SETTLEMENT),
                              ("registration_entry_sha256",ledger.STAGE_TARGET_TIME_ROW),("target_seconds",90)):
                with self.subTest(key=key), patch.dict(grant,{key:other}), self.assertRaises(ValueError):
                    ledger.include_stage_sst_term_replay(reader,None,{})

    def test_sst_return_grant_binds_allowance_and_separate_195_charge(self):
        grant = {"run_id":"recovery", "scope":"stage35-fine-peak-sst-return-recovery", "registration_attempt":196,
                 "registration_entry_sha256":ledger.STAGE_SST_RETURN_ROW, "formal":False, "same_boot_stock":False,
                 "predecessor_settlement_sha256":ledger.STAGE_SST_SETTLEMENT, "binary_sha256":"base",
                 "diagnostic_binary_sha256":"reporter", "prebulk_upload_bytes":12397360,
                 "prebulk_release_sha256":ledger.STAGE_SST_KIT, "qualification_sha256":"qualification",
                 "original_target_sha256":ledger.STAGE_RHS_CONTROL, "target_seconds":200,
                 "case":"fine-mature-peak-sst-return-recovery", "target_output_bytes":262144, "max_control_bytes":1048576,
                 "science_release_sha256":ledger.STAGE_SST_RETURN_SCIENCE}
        booking = {"coordinator_public_sha256":ledger.HOLD_PUBLIC, "coarse_authority_sha256":"grant"}
        r = Mock()
        r.ref.return_value = {"sha256":"grant"}
        files = {"instrumented/SU2_CFD":"reporter", **{f"input-{i}":str(i) for i in range(21)}}
        earlier = {"base_binary_sha256":"base", "diagnostic_binary_sha256":"reporter", "files":files.copy()}
        package = dict(earlier, files=files, previous_release="previous-source", previous_settlement=ledger.STAGE_SST_SETTLEMENT)
        r.doc.side_effect = lambda path,pin: package if path.parent == ledger.STAGE_SST_RETURN_OWNER.parent else earlier
        ctx = (Mock(), booking, ledger.STAGE_SST_RETURN_OWNER/grant["run_id"], grant)
        with patch.object(ledger, "include_diagnostic", return_value=ctx):
            evidence = {}
            self.assertEqual(ledger.include_stage_sst_return_recovery(r,None,evidence),ctx)
            self.assertEqual((evidence["target_output_bytes"],evidence["max_control_bytes"]),(262144,1048576))
            self.assertNotIn("target_control",evidence)
            self.assertEqual(evidence["stage_input_files_verified"],22)
            with patch.dict(files,{"input-0":"different"}), self.assertRaisesRegex(ValueError,"different SST Stage inputs"):
                ledger.include_stage_sst_return_recovery(r,None,{})
            for key, value in (("registration_entry_sha256",ledger.STAGE_SST_ROW),("case","fine-mature-peak-sst-term-replay"),
                               ("scope","stage35-fine-peak-sst-term-replay"),("target_output_bytes",12288),
                               ("max_control_bytes",1310720),("target_seconds",201),("prebulk_upload_bytes",12397361),
                               ("diagnostic_binary_sha256","different-reporter"),
                               ("predecessor_settlement_sha256",ledger.STAGE_TARGET_TIME_SETTLEMENT),
                               ("science_release_sha256","another-release")):
                with self.subTest(key=key), patch.dict(grant,{key:value}), self.assertRaises(ValueError):
                    ledger.include_stage_sst_return_recovery(r,None,{})

    def test_second_admission_keeps_both_the_zero_and_prior_paid_predecessors(self):
        grant = {"run_id":"second-admission", "scope":"stage35-fine-peak-sst-return-admission-retry",
                 "case":"fine-mature-peak-sst-return-admission-retry", "registration_attempt":196,
                 "registration_entry_sha256":ledger.STAGE_SST_RETURN_ROW, "science_release_sha256":ledger.STAGE_SST_RETURN_SCIENCE,
                 "formal":False, "same_boot_stock":False, "predecessor_settlement_sha256":ledger.STAGE_SST_RETURN_ZERO,
                 "paid_predecessor_settlement_sha256":ledger.STAGE_SST_SETTLEMENT,
                 "preceding_no_create_grant_sha256":"cb8635666426f506ebf67316b1ee888f255416a3c81cdb1853a0c9a31ef8e809",
                 "original_owner_sha256":ledger.STAGE_SST_RETURN_RELEASE, "prebulk_upload_bytes":12397360,
                 "prebulk_release_sha256":ledger.STAGE_SST_KIT, "original_target_sha256":ledger.STAGE_RHS_CONTROL,
                 "binary_sha256":"base", "diagnostic_binary_sha256":"reporter", "qualification_sha256":"qualification",
                 "target_output_bytes":262144, "max_control_bytes":1048576, "target_seconds":200}
        r = Mock()
        r.ref.return_value = {"sha256":"new-grant"}
        package = {"previous_release":"previous-science", "previous_settlement":ledger.STAGE_SST_SETTLEMENT,
                   "base_binary_sha256":"base", "diagnostic_binary_sha256":"reporter",
                   "files":{"instrumented/SU2_CFD":"reporter", **{str(i):str(i) for i in range(21)}}}
        r.doc.return_value = package
        ctx = (Mock(), {"coordinator_public_sha256":ledger.HOLD_PUBLIC,"coarse_authority_sha256":"new-grant"},
               ledger.STAGE_SST_RETRY_OWNER/grant["run_id"],grant)
        with patch.object(ledger,"include_diagnostic",return_value=ctx):
            evidence = {}
            self.assertEqual(ledger.include_stage_sst_admission_retry(r,None,evidence),ctx)
            self.assertEqual(evidence["preceding_no_create_settlement_sha256"],ledger.STAGE_SST_RETURN_ZERO)
            self.assertEqual(evidence["paid_predecessor_settlement_sha256"],ledger.STAGE_SST_SETTLEMENT)
            self.assertEqual(evidence["stage_input_files_verified"],22)
            for key,value in (("scope","stage35-fine-peak-sst-return-recovery"),("original_owner_sha256","other"),
                              ("preceding_no_create_grant_sha256","new-grant"),("paid_predecessor_settlement_sha256",ledger.STAGE_SST_RETURN_ZERO),
                              ("predecessor_settlement_sha256",ledger.STAGE_SST_SETTLEMENT)):
                with self.subTest(key=key),patch.dict(grant,{key:value}),self.assertRaises(ValueError):
                    ledger.include_stage_sst_admission_retry(r,None,{})

    def test_sst_return_transport_signals_stay_distinct_from_solver_exits(self):
        for code, text in ((122,"combined stdout and stderr exceeded 262144 bytes"),
                           (123,"bootstrap command exited nonzero")):
            target = {"status":"refused_before_stage_input", "sha256":"control", "wire":{"transport_exit":code},
                      "reason":"ValueError: Target transport: "+text}
            result = {"status":"charged_without_scientific_claim", "target_control":target}
            evidence = {}
            note = ledger.rhs_location_note(result,evidence,"",report_transport_exit=True)
            self.assertIn(text,note)
            self.assertEqual(evidence["target_control"]["transport_exit"],code)
            self.assertFalse(evidence["stage_candidate_started"])
            self.assertNotIn("guest_exit",evidence)
            self.assertNotIn("sst_k_terms",evidence)
            with patch.dict(target,{"reason":"RuntimeError: bounded guest command failed"}), self.assertRaises(ValueError):
                ledger.rhs_location_note(result,{},"",report_transport_exit=True)
            for wire in (None,{"transport_exit":True},{"transport_exit":1},{"transport_exit":str(code)},
                         {"transport_exit":code,"extra":"untrusted"}):
                with self.subTest(wire=wire), patch.dict(target,{"wire":wire}):
                    evidence = {}
                    ledger.rhs_location_note(result,evidence,"",report_transport_exit=True)
                    self.assertNotIn("transport_exit",evidence["target_control"])
                    self.assertFalse(evidence["stage_candidate_started"])

    @unittest.skipUnless((ledger.STAGE_SST_RETURN_OWNER/"release.json").is_file(), "Requires frozen #196 controls")
    def test_receipted_binary_transport_refusals_remain_pre_stage(self):
        reader = ledger.reconciler()
        directory = ledger.STAGE_SST_RETURN_OWNER
        release = reader.doc(directory/"release.json",ledger.STAGE_SST_RETURN_RELEASE)
        control = reader.doc(directory/"evidence.json",release["files"]["evidence.json"])
        path = "controls/observed-02.json"
        pin, = [entry["sha256"] for entry in control["controls"] if entry["path"] == path]
        runs = reader.doc(directory.parent/path,pin)["cases"]
        self.assertEqual(runs["complete"]["typed_operators"],36)
        for name in ("outer_overflow","outer_nonzero","budget_exhausted","missing_typed_line","wrong_signed_k","367_ranks"):
            raw = runs[name]
            code = raw["returned_transport_exit"]
            target = {"status":raw["closed_return_class"], "reason":raw["reason"], "sha256":pin,
                      "wire":None if code is None else {"transport_exit":code}}
            evidence = {}
            result = {"status":"charged_without_scientific_claim","target_control":target}
            ledger.rhs_location_note(result,evidence,"",report_transport_exit=True)
            self.assertEqual(evidence["status"],"paid_target_control_refused")
            self.assertFalse(evidence["stage_candidate_started"])
            self.assertEqual(evidence["target_control"].get("transport_exit"),code)
            self.assertIsNone(raw["typed_operators"])

    @unittest.skipUnless((ledger.BOOK/"closed-stage-sst-target-refusal-20261201/review.json").is_file(),
                         "Requires authentic closed Stage #195")
    def test_sst_return_predecessor_keeps_48_paid_and_actual_prebulk_refusal(self):
        r = ledger.reconciler()
        review, book = r.previous(ledger.SimpleNamespace(previous=ledger.BOOK/"closed-stage-sst-target-refusal-20261201/review.json",
                                                         previous_sha256=ledger.STAGE_SST_REVIEW))
        previous = review["stage_sst_term_replay"]
        self.assertEqual(book["paid_count"],48)
        self.assertEqual(book["open_reservations"],[])
        self.assertEqual(previous["settlement"]["sha256"],ledger.STAGE_SST_SETTLEMENT)
        self.assertEqual(previous["status"],"paid_target_control_refused")
        self.assertFalse(previous["stage_candidate_started"])
        self.assertNotIn("stage_sst_return_recovery",review)

    def test_prebulk_uses_its_own_receiver_and_settled_vm(self):
        with tempfile.TemporaryDirectory() as tmp:
            run=Path(tmp)
            (run/"target-control.json").write_text('{"status":"verified"}')
            owner=Mock();reader=Mock();occ={"vm_uuid":"vm","boot_id":"boot","known_hosts_sha256":"key"}
            grant={"prebulk_release_sha256":ledger.STAGE_SST_KIT,"registration_entry_sha256":ledger.STAGE_SST_ROW}
            owner.s.read.return_value=occ
            reader.readref.return_value=occ.copy()
            doc={"status":"verified","formal_score":None,"issue_sha256":"issue","wire":{"record":{
                "reference_receipt_sha256":ledger.STAGE_RHS_CONTROL,"historical_match":True,
                "healthy_reference":"archived_193","runs":{"reporter_healthy":{},"reporter_damaged":{}}}}}
            request={"grant_sha256":"grant","row":ledger.STAGE_SST_ROW,"prebulk_release_sha256":ledger.STAGE_SST_KIT}
            reader.doc.side_effect=lambda path,pin: doc if path.name=="target-control.json" else request
            reader.ref.side_effect=lambda path:{"sha256":"grant" if path.name=="grant.json" else "target"}
            terms={"active_ranks":368,"sites":[5653,5655],"outers":[0,1],"operators":{"conv":16,"visc":16,"source":4},
                   "all_inputs_and_outputs_finite":True,"tagged_lines":124,"typed_bytes":37000,
                   "typed_sha256":"b"*64,"maximum_absolute_term_error":1e-19}
            owner.s.prebulk.verify.return_value=terms
            evidence={}
            ledger.sst_control(reader,owner,run,{"verified_owner":"owner"},grant,evidence)
            owner.s.prebulk.verify.assert_called_once_with(doc["wire"],request)
            self.assertEqual(evidence["target_control"]["delft_terms"]["active_ranks"],368)
            self.assertNotIn("sst_k_terms",evidence)
            self.assertNotIn("native_rows",evidence)
            with patch.dict(grant, {"registration_entry_sha256":ledger.STAGE_SST_RETURN_ROW}):
                with self.assertRaisesRegex(ValueError, "unbound SST control"):
                    ledger.sst_control(reader,owner,run,{"verified_owner":"owner"},grant,{})
                with patch.dict(request, {"row":ledger.STAGE_SST_RETURN_ROW}):
                    recovered = {}
                    ledger.sst_control(reader,owner,run,{"verified_owner":"owner"},grant,recovered)
                    self.assertEqual(recovered["target_control"],evidence["target_control"])
            with patch.dict(terms,{"active_ranks":2}), self.assertRaisesRegex(ValueError,"368-core"):
                ledger.sst_control(reader,owner,run,{"verified_owner":"owner"},grant,{})
            with patch.dict(reader.readref.return_value,{"boot_id":"another"}), self.assertRaisesRegex(ValueError,"settled VM"):
                ledger.sst_control(reader,owner,run,{"verified_owner":"owner"},grant,{})

    @unittest.skipUnless((ledger.STAGE_SST_OWNER.parent/"compatible-control/local-arm-02.json").is_file(),
                         "Requires native Delft controls and the archived Stage 35 log")
    def test_local_native_delft_and_uninstrumented_stage_are_separate(self):
        root=ledger.STAGE_SST_OWNER.parent
        kit=root/"compatible-control"
        report=json.loads((kit/"local-arm-02.json").read_bytes())
        module=runpy.run_path(str(kit/"verify.py"))
        healthy=report["runs"]["reporter_healthy"]
        with self.assertRaisesRegex(ValueError,"physical cores"):
            module["verify_healthy_run"](healthy,368)
        self.assertEqual(module["verify_healthy_run"](healthy,2)["operators"],{"conv":16,"visc":16,"source":4})
        parent=root.parent/"owner/s35cap-7184d6bf6990421d/captured"
        archived=json.loads((parent/"verified.json").read_bytes())
        rows=module["parser"]().stage_readback((parent/"diagnostic/native.log").read_bytes(),
                active_ranks=archived["rank_advance_count"],advancing_distinct_cores=archived["unique_cpu_count"],
                native_exit=archived["child"]["rc"])
        self.assertEqual(rows["status"],"no_targeted_rows")
        self.assertEqual(rows["primary_rhs_witnesses"][0]["gid"],"8907632")

    @unittest.skipUnless((ledger.BOOK/"closed-stage-target-time-recovery-20261130/review.json").is_file(),
                         "Requires the signed 47-charge predecessor")
    def test_authentic_predecessor_keeps_194_stage_and_its_delft_check_separate(self):
        r=ledger.reconciler()
        name=ledger.BOOK/"closed-stage-target-time-recovery-20261130/review.json"
        doc,book=r.previous(ledger.SimpleNamespace(previous=name,previous_sha256=ledger.STAGE_TARGET_TIME_REVIEW))
        self.assertEqual(book["paid_count"],47)
        self.assertEqual(book["open_reservations"],[])
        before=doc["stage_target_time_recovery"]
        self.assertEqual(before["settlement"]["sha256"],ledger.STAGE_TARGET_TIME_SETTLEMENT)
        self.assertEqual(before["rhs_location"]["gid"],8907632)
        self.assertIsNone(before["formal_score"])
        self.assertNotIn("stage_sst_term_replay",doc)

    @unittest.skipUnless(any((ledger.STAGE_SST_OWNER/"book").glob("*.issued.json")), "Requires the independently issued SST reservation")
    def test_signed_sst_owner_reservation_or_charge_and_predecessors(self):
        # A signed owner requires an isolated interpreter even when pytest itself runs normally.
        if not (sys.flags.isolated and sys.dont_write_bytecode):
            runner = (
                "import sys, unittest; sys.path.insert(0, sys.argv[1]); "
                "unittest.main(module='test_refresh_campaign_ledger', argv=['unittest', sys.argv[2]])"
            )
            selected = type(self).__name__ + "." + self._testMethodName
            subprocess.run([sys.executable, "-IB", "-c", runner, str(Path(__file__).parent), selected],
                           check=True, capture_output=True, text=True)
            return
        cases = [(ledger.include_stage_sst_term_replay, ledger.STAGE_SST_ROW, 47)]
        if any((ledger.STAGE_SST_RETURN_OWNER/"book").glob("*.issued.json")):
            cases.append((ledger.include_stage_sst_return_recovery, ledger.STAGE_SST_RETURN_ROW, 48))
        if any((ledger.STAGE_SST_RETRY_OWNER/"book").glob("*.issued.json")):
            cases.append((ledger.include_stage_sst_admission_retry, ledger.STAGE_SST_RETURN_ROW, 48))
        for reader, expected_row, prior_count in cases:
            with self.subTest(prior_count=prior_count):
                r=ledger.reconciler()
                evidence={}
                context=reader(r,None,evidence)
                book,_,run,grant=context
                snapshot=book.account()
                held=[h for h in snapshot["held"] if h["occurrence_id"]==run.name]
                paid=[h for h in snapshot["closed"] if h["occurrence_id"]==run.name]
                self.assertEqual(len(snapshot["closed"])-len(paid),prior_count)
                self.assertEqual(grant["registration_entry_sha256"],expected_row)
                if held:
                    ledger.verify_fine_hold(grant,held,paid)
                elif paid:
                    self.assertEqual(len(paid),1)
                    record=r.paid_rec(paid[0],{run.name:r.sha(run/"financial-close/settled.json")},None)
                    self.assertIsNone(record["accepted_slot"])
                    self.assertEqual(evidence["status"],"paid_awaiting_assessment")
                else:
                    receipt=book.BOOK/(grant["reservation_id"]+".settled.json")
                    zero=ledger.verify_no_create(r,context,r.sha(receipt))
                    self.assertEqual(zero["status"],"no_create")
                    self.assertEqual(zero["charged_seconds"],0)
                    self.assertIsNone(zero["formal_score"])
                    if reader is ledger.include_stage_sst_return_recovery:
                        self.assertEqual(zero["reservation_settlement"]["sha256"],
                                         "18e0979a47bf6ccd57d4e4593c24bf2f071a5cf8c0e899c86cc795565b118eb6")
                        self.assertFalse(zero["target_control_started"])
                        self.assertFalse(zero["stage_candidate_started"])
                        self.assertIn("HTTP Error 429: Too Many Requests",zero["owner_error"])
                        self.assertNotIn("sst_k_terms",evidence)


class StagePressurePairLedgerTests(unittest.TestCase):
    def test_pinned_science_is_replayed_after_the_separate_financial_close(self):
        directory = Path("/fixture/owner")
        run = directory / "run"
        grant = {"run_id": "run", "formal": False, "scope": "short-pressure",
                 "registration_entry_sha256": "row", "native_rows": {"hold": 401}}
        booking = {"coordinator_public_sha256": ledger.HOLD_PUBLIC, "coarse_authority_sha256": "grant"}
        r = Mock()
        def ref(path):
            return {"sha256": {run/"grant.json": "grant", run/"financial-close/settled.json": "settlement",
                               run/"scientific-result.json": "science"}[path]}
        r.ref.side_effect = ref
        result = {"settlement": {"sha256": "settlement"}, "formal_score": None,
                  "status": "charged_without_native_comparison", "native": None, "owner_error": "preflight"}
        owner = Mock()
        owner.assess.return_value = result
        closed = {"held_vm_h": 0, "disposition": {"sha256": "disposition"}}
        disp = {"run_id": "run", "scope": "short-pressure", "official_score": None,
                "return": None, "error": "preflight"}
        options = dict(directory=directory, release="release", phase="peak", cells="100", mesh="original",
                       grant_fields={"native_rows": {"hold": 401}}, summarize=ledger.pressure_pair_summary)
        for pin, changed in ((None, False), ("science", False), ("science", True)):
            evidence = {}
            r.doc.return_value = result | {"status": "invented"} if changed else result
            with patch.object(ledger, "include_diagnostic", return_value=(Mock(), booking, run, grant)) as install:
                ledger.subsequent_stage_diagnostic(r, pin, evidence, **options)
                describe = install.call_args.kwargs["describe"]
                if changed:
                    with self.assertRaisesRegex(ValueError, "different independently replayed"):
                        describe(r, owner, run, closed, disp, "settlement")
                else:
                    describe(r, owner, run, closed, disp, "settlement")
                    self.assertEqual(evidence["status"], "charged_without_native_comparison")
                    self.assertEqual("assessment" in evidence, bool(pin))
            self.assertEqual(owner.assess.call_count, int(bool(pin)))
            owner.assess.reset_mock()

    def test_pressure_reservation_binds_case_scope_parent_and_windows(self):
        fields = {}
        with patch.object(ledger, "subsequent_stage_diagnostic",
                          side_effect=lambda *a, **kw: fields.update(kw)):
            ledger.include_stage_peak_pressure_pair(Mock(), None, {})
        grant = dict(fields["grant_fields"], run_id="run", formal=False)
        booking = dict(coordinator_public_sha256=ledger.HOLD_PUBLIC, coarse_authority_sha256="grant")
        context = (Mock(), booking, fields["directory"] / "run", grant)
        r = Mock()
        r.ref.return_value = {"sha256": "grant"}
        with patch.object(ledger, "include_diagnostic", return_value=context):
            self.assertEqual(ledger.include_stage_peak_pressure_pair(r, None, {}), context)
            for key, bad in (("registration_attempt", 196), ("scope", "unrelated"), ("formal", True),
                             ("predecessor_settlement_sha256", "another charge"), ("max_vm_seconds", 2201),
                             ("native_rows", {"hold": 400, "rise_only_if_qualified": 401}),
                             ("post_ramp_outer_windows", [[300, 349], [350, 399]])):
                with self.subTest(key=key), patch.dict(grant, {key: bad}), self.assertRaises(ValueError):
                    ledger.include_stage_peak_pressure_pair(r, None, {})

    def summary(self, status, roles, code, native):
        ret = {"roles": roles, "native_exit": code, "native_bytes": 180}
        result = {"status": status, "roles": roles, "native_exit": code, "native": native,
                  "native_return_bytes": 180}
        evidence = {}
        note = ledger.pressure_pair_summary(result, {"error": None, "return": ret}, evidence)
        self.assertIsNone(evidence["formal_score"])
        return evidence, note

    def test_technical_incomplete_and_preserved_stock_are_separate(self):
        status = "charged_without_native_comparison"
        out = {}
        ledger.pressure_pair_summary({"status": status, "native": None, "owner_error": "preflight"},
                                     {"return": None}, out)
        self.assertEqual(out["owner_error"], "preflight")
        self.assertNotIn("stock", out)
        short = {"status": "no_completed_stock", "paired": False, "formal_score": None}
        empty, _ = self.summary(short["status"], [], 1, short)
        self.assertEqual(empty["roles"], [])
        with self.assertRaises(ValueError):
            self.summary(short["status"], ["hold"], 1, short)
        stock = {"status": "completed_stock_only", "paired": False, "formal_score": None,
                 "stock_gate": {"stock_pressure_admits_rise": False}, "whole_annulus_kg_s": 20.8,
                 "stock_tips": {}, "stock_receipt_sha256": "stock", "stock_ordinary_target_flow": True}
        for rc in (1, None):
            result, _ = self.summary(stock["status"], ["hold"], rc, stock)
            self.assertEqual(result["stock"]["whole_annulus_kg_s"], 20.8)
            self.assertNotIn("pressure_response", result)
        unjoined, _ = self.summary(stock["status"], ["hold", "rise"], 0, stock)
        self.assertEqual(unjoined["verified_roles"], ["hold"])
        self.assertNotIn("pressure_response", unjoined)
        with self.assertRaises(ValueError):
            self.summary(stock["status"], ["hold"], 1, {**stock, "comparison": {}})

    def test_paired_science_requires_the_gate_both_roles_and_both_windows(self):
        pair = {"outer_indices": [[301, 350], [351, 400]], "means": {"hold": [], "rise": []},
                "paired": {}, "pressure_command_resolved": True, "terminal_flow_within_ordinary_band":
                {"hold": True, "rise": False}, "controller_band_by_window": {"hold": [True, True], "rise": [True, False]},
                "stations": {"hold": [], "rise": []}, "production_qualified": False}
        native = {"status": "paired_pressure_diagnostic", "paired": True, "formal_score": None,
                  "stock_gate": {"stock_pressure_admits_rise": True}, "whole_annulus_kg_s": 20.8,
                  "stock_tips": {}, "stock_receipt_sha256": "stock", "stock_ordinary_target_flow": True}
        for flag, status in ((False, "short_signal_inconclusive"), (True, "measured_short_load_response")):
            observed = {**pair, "short_load_response_resolved": flag, "status": status}
            native["comparison"] = observed
            out, _ = self.summary(native["status"], ["hold", "rise"], 0, native)
            self.assertEqual(out["pressure_response"]["status"], status)
            for roles, rc, changed in ((["hold"], 0, {}), (["hold", "rise"], 1, {}),
                                       (["hold", "rise"], 0, {"production_qualified": True}),
                                       (["hold", "rise"], 0, {"outer_indices": [[300, 349], [350, 399]]})):
                with self.subTest(roles=roles, rc=rc, changed=changed), self.assertRaises(ValueError):
                    self.summary(native["status"], roles, rc, {**native, "comparison": observed | changed})

    @unittest.skipUnless(any((ledger.STAGE_PRESSURE_OWNER / "book").glob("*.issued.json")),
                         "Requires the signed 401-update pressure reservation and primary archive")
    def test_actual_pressure_reservation_preserves_all_49_predecessors(self):
        r = ledger.reconciler()
        evidence = {}
        context = ledger.include_stage_peak_pressure_pair(r, None, evidence)
        book, _, run, grant = context
        acct = book.account()
        paid = [s for s in acct["closed"] if s["occurrence_id"] == run.name]
        held = [s for s in acct["held"] if s["occurrence_id"] == run.name]
        self.assertEqual(len(acct["closed"]) - len(paid), 49)
        self.assertEqual(grant["predecessor_settlement_sha256"], ledger.STAGE_SST_RETRY_SETTLEMENT)
        if held:
            ledger.verify_fine_hold(grant, held, paid)
        elif paid:
            record = r.paid_rec(paid[0], {run.name: r.sha(run / "financial-close/settled.json")}, None)
            self.assertIsNone(record["accepted_slot"])
            self.assertIn(evidence["status"], ("paid_awaiting_assessment", "charged_without_native_comparison"))
        else:
            closed = book.BOOK / (grant["reservation_id"] + ".settled.json")
            self.assertEqual(ledger.verify_no_create(r, context, r.sha(closed))["status"], "no_create")


class StageFifthGasLedgerTests(unittest.TestCase):
    @unittest.skipUnless(any((ledger.STAGE_FIFTH_GAS_OWNER/"book").glob("*.issued.json")),
                         "Requires the independently signed fine fifth-update occurrence and historical book")
    def test_signed_fifth_gas_book_preserves_the_settled_pressure_result(self):
        r=ledger.reconciler()
        prior=r.doc(ledger.BOOK/"closed-stage-pressure-pair-20261201/review.json",ledger.STAGE_PRESSURE_REVIEW)
        self.assertEqual(prior["stage_peak_pressure_pair"]["status"],"completed_stock_only")
        self.assertEqual(prior["stage_peak_pressure_pair"]["settlement"]["sha256"],ledger.STAGE_PRESSURE_SETTLEMENT)
        self.assertEqual(prior["stage35_interface_checks"]["passed_all"],6)
        evidence={}
        context=ledger.include_stage_fifth_gas_row(r,None,evidence)
        book,_,run,grant=context
        account=book.account()
        paid=[v for v in account["closed"] if v["occurrence_id"]==run.name]
        held=[v for v in account["held"] if v["occurrence_id"]==run.name]
        self.assertEqual(len(account["closed"])-len(paid),50)
        self.assertEqual(grant["predecessor_settlement_sha256"],ledger.STAGE_PRESSURE_SETTLEMENT)
        if held:
            ledger.verify_fine_hold(grant,held,paid)
        elif paid:
            rec=r.paid_rec(paid[0],{run.name:r.sha(run/"financial-close/settled.json")},None)
            self.assertIsNone(rec["accepted_slot"])
            self.assertIn(evidence["status"],("paid_awaiting_assessment","charged_without_native_comparison"))
        else:
            settled=book.BOOK/(grant["reservation_id"]+".settled.json")
            self.assertEqual(ledger.verify_no_create(r,context,r.sha(settled))["status"],"no_create")

    def test_gas_candidate_budget_cannot_inherit_the_old_eight_update_case_or_wrong_charge(self):
        fields={}
        with patch.object(ledger,"subsequent_stage_diagnostic",side_effect=lambda *a,**kw:fields.update(kw)):
            ledger.include_stage_fifth_gas_row(Mock(),None,{})
        g=dict(fields["grant_fields"],run_id="gas",formal=False)
        b={"coordinator_public_sha256":ledger.HOLD_PUBLIC,"coarse_authority_sha256":"grant"}
        r=Mock();r.ref.return_value={"sha256":"grant"}
        ctx=(Mock(),b,fields["directory"]/"gas",g)
        with patch.object(ledger,"include_diagnostic",return_value=ctx):
            self.assertEqual(ledger.include_stage_fifth_gas_row(r,None,{}),ctx)
            for key,bad in (("native_rows",{"candidate":8}),("predecessor_settlement_sha256","older-prior"),
                            ("diagnostic_binary_sha256","old"),("target_control_sha256","Delft-only"),
                            ("max_vm_seconds",1500),("registration_entry_sha256",ledger.STAGE_PRESSURE_ROW)):
                with self.subTest(key=key), patch.dict(g,{key:bad}), self.assertRaises(ValueError):
                    ledger.include_stage_fifth_gas_row(r,None,{})

    def summary(self, native, reader=ledger.fifth_gas_summary):
        returned = {"target_sha256": "target", "native_exit": native["native_exit"], "native_bytes": 3100}
        result = {"native": native, "status": native["status"], "native_exit": native["native_exit"],
                  "target_control_sha256": "target", "native_bytes": 3100}
        out = {}
        reader(result, {"return": returned}, out)
        return out

    def complete_native(self, enrollment):
        def site(name):
            return {"physical_role": name, "historical_post_U5_edge": {"matched": True}, "row_owner": 350,
                    "wall_grid_velocity_matches": True, "wall_compatible_gas": {}, "signed_available_energy": {}}
        native = {"status": "matched_fifth_gas_rows", "native_exit": 0, "qualified_local_row_comparison": True,
                  "formal_score": None, "whole_zone_thermal_verdict": None, "enrollment": enrollment,
                  "source_196_science": ledger.STAGE_FIFTH_GAS_REFERENCE, "diagnostic_elf_sha256": ledger.STAGE_FIFTH_GAS_ELF,
                  "five_histories_agree": True, "rank_identity": {"advancing_ranks": 368, "physical_cores": 368,
                  "rank_executables": 368, "live_rank0": True},
                  "history": {name: {"observed_rows": 5, "compared_values": 5*n, "match": True, "different": []}
                              for name,n in (("run.csv",63),("history_0.csv",25),("history_1.csv",15))},
                  "gas_rows": {"status": "complete_accounting", "matched": True, "pressure_or_shaft_work_measured": False,
                               "sites": {"8898380": site("original failing wall"), "6660469": site("independent warm wall")}}}
        return native

    def test_two_local_rows_cannot_qualify_the_field_and_require_a_complete_independent_control(self):
        native = self.complete_native(ledger.STAGE_FIFTH_GAS_ROW)
        evidence = self.summary(native)
        self.assertIsNone(evidence["whole_zone_thermal_verdict"])
        self.assertFalse(evidence["same_boot_stock"])
        self.assertEqual(len(evidence["gas_sites"]), 2)
        for path, bad in ((("gas_rows","matched"),False), (("gas_rows","pressure_or_shaft_work_measured"),True),
                          (("history","run.csv","compared_values"),314), (("rank_identity","physical_cores"),367),
                          (("whole_zone_thermal_verdict",),"pass"), (("gas_rows","sites","6660469","wall_grid_velocity_matches"),False)):
            trial=copy.deepcopy(native); item=trial
            for k in path[:-1]: item=item[k]
            item[path[-1]]=bad
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.summary(trial)
        refusal = {"status": "charged_without_native_comparison", "native": None, "reason": "unverified child exit"}
        out = {}
        ledger.fifth_gas_summary(refusal, {"return": None}, out)
        self.assertEqual(out["reason"], refusal["reason"])
        self.assertNotIn("gas_sites", out)


    def test_gas_stream_complete_partial_and_missing_evidence(self):
        native = self.complete_native(ledger.STAGE_GAS_STREAM_ROW)
        wire = {"bytes": 2100, "files": 368, "sha256": "b"*64, "stdout_before_projection_sha256": "c"*64}
        for bad in (None, dict(wire, files=367), dict(wire, bytes=3200), dict(wire, sha256="invalid")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.summary(dict(native, rank_stderr=bad), ledger.gas_stream_summary)
        native["rank_stderr"] = wire
        complete = self.summary(native, ledger.gas_stream_summary)
        self.assertEqual(complete["verified_fresh_target_roles"], ["reporter_healthy"])
        self.assertEqual(complete["rank_stderr"], wire)
        self.assertIsNone(complete["whole_zone_thermal_verdict"])
        self.assertEqual(len(complete["gas_sites"]), 2)
        with self.assertRaises(ValueError):
            self.summary(dict(native, enrollment=ledger.STAGE_FIFTH_GAS_ROW), ledger.gas_stream_summary)
        partial = dict(native, status="incomplete_observation", qualified_local_row_comparison=False,
                       gas_rows={}, history={}, rank_stderr=dict(wire, files=18), reason="missing native files")
        evidence = self.summary(partial, ledger.gas_stream_summary)
        self.assertEqual(evidence["rank_stderr"]["files"], 18)
        self.assertNotIn("gas_sites", evidence)
        refused = {}
        result = {"native": None, "status": "charged_without_native_comparison", "target_control": {"status": "refused"}}
        ledger.gas_stream_summary(result, {"return": None}, refused)
        self.assertEqual(refused["target_control"], {"status": "refused"})
        self.assertNotIn("rank_stderr", refused)
        self.assertNotIn("verified_fresh_target_roles", refused)

    def test_settled_gas_read_replays_numeric_cell_keys_without_losing_changes(self):
        owner = Mock()
        authority, grant, settlement = object(), {}, "close"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"receipt.json"
            original = b'{"neighbors":{"6702244":1.0},"note":[3,4]}'
            path.write_bytes(original)
            digest = hashlib.sha256(original).hexdigest()
            def replay(raw, pin=digest):
                owner.post.review.return_value = raw
                return ledger.read_settled_gas_stream(owner, authority, grant, settlement, path, pin)
            self.assertEqual(replay({"neighbors": {6702244: 1.0}, "note": (3, 4)}), json.loads(original))
            self.assertEqual(path.read_bytes(), original)
            owner.assess.assert_not_called()
            self.assertEqual(owner.post.review.call_args.args[1:], (authority, grant, settlement))
            for wrong in ({6702244: 1.0000000000000002}, {6702244: True}, {6702244: 1},
                          {6702244: 1.0, "6702244": 1.0}):
                with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                    replay({"neighbors": wrong, "note": (3, 4)})
            with self.assertRaisesRegex(ValueError, "different archived"):
                replay({}, "a"*64)
            duplicate = b'{"x":1,"x":1}'
            path.write_bytes(duplicate)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                replay({"x":1}, hashlib.sha256(duplicate).hexdigest())

    def test_separate_stream_binding_limits_and_prior_settlement(self):
        fields = {}
        with patch.object(ledger, "subsequent_stage_diagnostic", side_effect=lambda *a, **kw: fields.update(kw)):
            ledger.include_stage_gas_stream(Mock(), None, {})
        grant = dict(fields["grant_fields"], run_id="gas-stream", formal=False)
        booking = {"coordinator_public_sha256": ledger.HOLD_PUBLIC, "coarse_authority_sha256": "authority"}
        r = Mock()
        r.ref.return_value = {"sha256": "authority"}
        context = (Mock(), booking, fields["directory"]/"gas-stream", grant)
        with patch.object(ledger, "include_diagnostic", return_value=context):
            self.assertEqual(ledger.include_stage_gas_stream(r, None, {}), context)
            for k, v in (("predecessor_settlement_sha256", ledger.STAGE_PRESSURE_SETTLEMENT),
                         ("registration_entry_sha256", ledger.STAGE_FIFTH_GAS_ROW), ("max_vm_seconds", 1499),
                         ("target_max_seconds", 100), ("live_target_roles", ["reporter_healthy", "reporter_damaged"])):
                with self.subTest(k=k), patch.dict(grant, {k: v}), self.assertRaises(ValueError):
                    ledger.include_stage_gas_stream(r, None, {})

    @unittest.skipUnless(any((ledger.STAGE_GAS_STREAM_OWNER/"book").glob("*.issued.json")),
                         "Requires the independently signed separate-stream grant")
    def test_actual_separate_stream_book_and_charge_keep_prior_unknowns(self):
        r = ledger.reconciler()
        prior = r.doc(ledger.BOOK/"closed-stage-gas-row-preflight-20261201/review.json", ledger.STAGE_FIFTH_GAS_REVIEW)
        self.assertIsNone(prior["stage_fifth_gas_row"]["formal_score"])
        self.assertEqual(prior["stage_fifth_gas_row"]["status"], "charged_without_native_comparison")
        self.assertEqual(prior["stage_peak_pressure_pair"]["status"], "completed_stock_only")
        self.assertEqual(prior["stage35_interface_checks"]["passed_all"], 6)
        receipts = list(ledger.STAGE_GAS_STREAM_OWNER.glob("s35short-*/scientific-result.json"))
        self.assertLessEqual(len(receipts), 1)
        evidence = {}
        context = ledger.include_stage_gas_stream(r, r.sha(receipts[0]) if receipts else None, evidence)
        book, _, run, grant = context
        account = book.account()
        paid = [x for x in account["closed"] if x["occurrence_id"] == run.name]
        held = [x for x in account["held"] if x["occurrence_id"] == run.name]
        self.assertEqual(len(account["closed"])-len(paid), 51)
        if held:
            ledger.verify_fine_hold(grant, held, paid)
        elif paid:
            rec = r.paid_rec(paid[0], {run.name: r.sha(run/"financial-close/settled.json")}, None)
            self.assertIsNone(rec["accepted_slot"])
            self.assertIsNone(evidence["formal_score"])
            if receipts:
                self.assertEqual(evidence["status"], r.doc(receipts[0], r.sha(receipts[0]))["status"])
        else:
            settled = book.BOOK/(grant["reservation_id"] + ".settled.json")
            self.assertEqual(ledger.verify_no_create(r, context, r.sha(settled))["status"], "no_create")

    @unittest.skipUnless((ledger.STAGE_FIFTH_GAS_OWNER.parent/"handback/custody_test.py").is_file(),
                         "Requires the original five-row native failure and bounded transport fixture")
    def test_real_historical_histories_without_gas_packets_remain_partial(self):
        folder = ledger.STAGE_FIFTH_GAS_OWNER.parent / "handback"
        r=ledger.reconciler()
        results=[]
        with ledger.capture_reader_imports(folder):
            rb=r.module("ledger_test_fifth_gas",folder/"readback.py",
                        "73f013f4e2a025e94160a49cbd556ba4ab39e49485f1d57d8c462c955046938a")
            fixture=r.module("ledger_test_fifth_custody",folder/"custody_test.py",
                             "a2e99ebb2e92e3019c4f8c31defffd291398fb32f3fb8ed0eb35d6411ed13c2e")
            assess=rb.assess
            def capture(*args,**kwargs):
                result=assess(*args,**kwargs)
                results.append(result)
                return result
            with patch.object(rb,"assess",side_effect=capture):
                fixture.exercise(rb)
        self.assertEqual(len(results),2)
        for raw in results:
            with self.assertRaises(ValueError):
                self.summary(raw)  # This fixture has a manufactured enrollment.
        with patch.object(ledger,"STAGE_FIFTH_GAS_ROW","e"*64):
            measured,interrupted=map(self.summary,results)
        self.assertEqual(sum(v["compared_values"] for v in measured["histories"].values()),515)
        self.assertEqual(measured["gas_rows_status"],"rows_absent")
        self.assertEqual(interrupted["gas_rows_status"],"unobserved")
        self.assertNotIn("gas_sites", measured)
        self.assertNotIn("gas_sites", interrupted)


class StageWarm21LedgerTests(unittest.TestCase):
    def summary(self, native, rc=0):
        status = native["classification"]
        result = {"native": native, "status": status, "native_exit": rc, "native_bytes": 7300}
        out = {}
        ledger.warm21_summary(result, {"return": {"native_exit": rc, "native_bytes": 7300}, "error": None}, out)
        return out

    def test_complete_warm_and_cold_are_both_measurements(self):
        zones = [{"points": n, "minimum_K": 260, "invalid_rows": 0, "below_floor": 0}
                 for n in (9397683, 7645869)]
        sites = {n: {"history_K": [260.] * 21} for n in ("AP1_T", "AP2_T", "AP3_T", "GUARD1_T", "GUARD2_T")}
        data = dict(classification="measured_observation", scientific_endpoint=True, ranks=368, updates=21,
                    terminal_whole_zones_at_or_above_100K=True, terminal_whole_zones=zones, first_crossing=None,
                    wall_sites=sites, stations={"updates": [{"update": u} for u in range(202, 223)],
                                               "max_absolute_delta_by_native_column": {"m": 0.01}})
        result = self.summary(data)
        self.assertTrue(result["terminal_whole_zones_at_or_above_100K"])
        self.assertEqual(result["final_station"]["update"], 222)
        self.assertIsNone(result["formal_score"])
        zones[0].update(minimum_K=89., below_floor=2)
        with self.assertRaises(ValueError):
            self.summary(data)
        data.update(terminal_whole_zones_at_or_above_100K=False, first_crossing=217)
        result = self.summary(data)
        self.assertFalse(result["terminal_whole_zones_at_or_above_100K"])
        self.assertEqual(result["first_probe_crossing"], 217)
        for bad in (dict(ranks=367), dict(updates=20), dict(scientific_endpoint=False)):
            with self.assertRaises(ValueError):
                self.summary(dict(data, **bad))
        with self.assertRaises(ValueError):
            self.summary(data, 1)

    def test_interruption_and_paid_preflight_keep_thermal_state_unknown(self):
        p = dict(classification="technical_or_partial", scientific_endpoint=False, guest_phase="partial",
                 native_reason="startup_no_first_row", rows_at_exit=0, partial_probe_histories={}, retained=["start.json"])
        result = self.summary(p, 19)
        self.assertFalse(result["scientific_endpoint"])
        self.assertEqual(result["rows_at_exit"], 0)
        self.assertNotIn("terminal_whole_zones", result)
        p.update(native_reason="inter_update_stall", rows_at_exit=4, partial_probe_histories={"AP1_T": {"history_K": [257]*4}})
        self.assertEqual(len(self.summary(p, None)["partial_probe_histories"]["AP1_T"]["history_K"]), 4)
        with self.assertRaises(ValueError):
            self.summary(dict(p, scientific_endpoint=True))
        refusal = dict(status="charged_without_native_comparison", native=None, owner_error="unavailable",
                       prebulk_refusal={"stage":"prebulk_all_core_platform"})
        result = {}
        ledger.warm21_summary(refusal, {"return": None}, result)
        self.assertEqual(result["prebulk_refusal"], refusal["prebulk_refusal"])
        self.assertNotIn("wall_sites", result)

    def test_identical_scope_and_funding_required(self):
        fields = {}
        with patch.object(ledger, "subsequent_stage_diagnostic", side_effect=lambda *a, **kw: fields.update(kw)):
            ledger.include_stage_warm21(Mock(), None, {})
        grant = dict(fields["grant_fields"], run_id="fixture", formal=False)
        booking = {"coordinator_public_sha256": ledger.HOLD_PUBLIC, "coarse_authority_sha256": "signed"}
        r = Mock()
        r.ref.return_value = {"sha256": "signed"}
        ctx = (Mock(), booking, fields["directory"] / "fixture", grant)
        with patch.object(ledger, "include_diagnostic", return_value=ctx):
            self.assertEqual(ledger.include_stage_warm21(r, None, {}), ctx)
            for k, v in (("registration_entry_sha256", ledger.STAGE_GAS_STREAM_ROW), ("max_nodes", 2),
                         ("native_rows", {"candidate":5}), ("maximum_guest_seconds", 361),
                         ("stage_upload_bytes", 4169297884), ("predecessor_settlement_sha256", "unknown")):
                with self.subTest(key=k), patch.dict(grant, {k:v}), self.assertRaises(ValueError):
                    ledger.include_stage_warm21(r, None, {})

    def test_zero_create_forbids_a_stage_start(self):
        for scope in (ledger.STAGE_WARM21_SCOPE, ledger.STAGE_HALF_CAP_SCOPE):
            with self.subTest(scope=scope):
                self.check_warm_no_create(scope)

    def check_warm_no_create(self, scope):
        with tempfile.TemporaryDirectory() as td:
            run = Path(td) / "run";run.mkdir()
            book = Mock(); book.BOOK = Path(td)
            grant = dict(reservation_id="once", run_id=run.name, scope=scope)
            ctx = (book, {"coarse_authority_sha256":"a"}, run, grant)
            r = Mock()
            r.doc.return_value = {"charge":{"sha256":"z"}}
            r.ref.side_effect = lambda p: {"path":str(p), "sha256":"z"}
            r.readref.return_value = dict(scope=grant["scope"],run_id=run.name,no_create=True,charge={"sha256":"z"},
                                          error="unavailable",official_score=None,**{"return":None})
            book.charged.return_value = (run/"charge.json", None,
                {"no_create":True,"create_sent":False,"inclusive_s":0,"actual_usd":0}, None,None)
            with self.assertRaises(ValueError):
                ledger.verify_no_create(r, ctx, "z")
            (run/"disposition.json").touch()
            zero = ledger.verify_no_create(r, ctx, "z")
            self.assertFalse(zero["warm_continuation_started"])
            self.assertEqual(zero["charged_seconds"], 0)
            (run/"native-issue.json").touch()
            with self.assertRaises(ValueError):
                ledger.verify_no_create(r, ctx, "z")

    @unittest.skipUnless(any((ledger.STAGE_WARM21_OWNER/"book").glob("*.issued.json")),
                         "Requires the independently signed U201 warm-restart booking")
    def test_actual_reservation_or_close_with_52_paid_predecessors(self):
        r = ledger.reconciler()
        prior = r.doc(ledger.BOOK/"closed-stage-separated-gas-row-20261201/review.json", ledger.STAGE_GAS_STREAM_REVIEW)
        self.assertEqual(prior["stage_gas_stream"]["settlement"]["sha256"], ledger.STAGE_GAS_STREAM_SETTLEMENT)
        self.assertEqual(prior["stage35_interface_checks"]["passed_all"], 6)
        self.assertIsNone(prior["stage_gas_stream"]["formal_score"])
        self.check_actual_warm_account(r, ledger.STAGE_WARM21_OWNER, ledger.include_stage_warm21, 52)

    @unittest.skipUnless(any((ledger.STAGE_HALF_CAP_OWNER/"book").glob("*.issued.json")),
                         "Requires the independently signed half-cap reservation")
    def test_actual_half_cap_uses_53_paid_predecessors(self):
        r = ledger.reconciler()
        prev = r.doc(ledger.BOOK/"closed-stage-warm21-20261201/review.json", ledger.STAGE_WARM21_REVIEW)
        seen = prev["stage_warm21"]
        self.assertEqual((seen["settlement"]["sha256"], seen["assessment"]["sha256"]),
                         (ledger.STAGE_WARM21_SETTLEMENT, ledger.STAGE_WARM21_ASSESSMENT))
        self.assertEqual(prev["stage35_interface_checks"]["passed_all"], 6)
        self.check_actual_warm_account(r, ledger.STAGE_HALF_CAP_OWNER, ledger.include_stage_half_cap, 53)

    @unittest.skipUnless(any((ledger.STAGE_U202_OWNER / "book").glob("*.issued.json")),
                         "Requires the independently signed U202 booking")
    def test_actual_u202_has_54_closed_predecessors(self):
        r = ledger.reconciler()
        prior = r.doc(ledger.BOOK / "closed-stage-half-cap-20261201/review.json", ledger.STAGE_HALF_CAP_REVIEW)
        self.assertEqual(prior["stage_half_cap"]["settlement"]["sha256"], ledger.STAGE_HALF_CAP_SETTLEMENT)
        self.assertEqual(prior["stage_half_cap"]["assessment"]["sha256"], ledger.STAGE_HALF_CAP_ASSESSMENT)
        self.assertEqual(r.readref(prior["inventory"])["paid_count"], 54)
        self.check_actual_warm_account(r, ledger.STAGE_U202_OWNER, ledger.include_stage_u202_row, 54)

    @unittest.skipUnless((ledger.BOOK / "reconcile.py").is_file()
                         and any((ledger.STAGE_U202_BOX_OWNER / "book").glob("*.issued.json")),
                         "Requires the registered bounded U202 occurrence")
    def test_bounded_u202_has_independent_55_charge_predecessor(self):
        r = ledger.reconciler()
        prior = r.doc(ledger.BOOK / "closed-stage-u202-row-20261201/review.json", ledger.STAGE_U202_REVIEW)
        self.assertEqual(r.readref(prior["inventory"])["paid_count"], 55)
        evidence = self.check_actual_warm_account(r, ledger.STAGE_U202_BOX_OWNER, ledger.include_stage_u202_box, 55)
        if evidence.get("assessment", {}).get("sha256") == "fcad493a4369d9c299ce55b1d198d1c3f451d40ca0918a208c042eed7c64d98a":
            self.assertTrue(evidence["preliminary_box"]["passed"])
            self.assertEqual(evidence["partial_gas_rows"]["rank_clocks"], 368)
            self.assertEqual(evidence["partial_gas_rows"]["density_and_energy_matrix_rows"], 50)
            self.assertEqual(len(evidence["partial_gas_rows"]["sites"]), 4)
            self.assertEqual(evidence["native_attempt"]["process_exit"], 137)
            self.assertEqual(set(evidence["native_attempt"]["history_data_rows"].values()), {0})
            self.assertNotIn("native_rows", evidence)

    @unittest.skipUnless((ledger.BOOK / "reconcile.py").is_file()
                         and any((ledger.ROTOR_COMMON_OWNER / "book").glob("*.issued.json")),
                         "Requires the independently issued Rotor common-pressure occurrence")
    def test_rotor_common_account_follows_the_56_closed_occurrences(self):
        r = ledger.reconciler()
        self.check_actual_warm_account(r, ledger.ROTOR_COMMON_OWNER, ledger.include_rotor_common_pressure, 56,
                                       run_prefix="r37peak-")

    @unittest.skipUnless((ledger.BOOK / "reconcile.py").is_file()
                         and any((ledger.ROTOR_PROTECTED_OWNER / "book").glob("*.issued.json")),
                         "Requires the independently issued protected Rotor pressure occurrence")
    def test_rotor_protected_account_preserves_all_57_predecessors(self):
        r = ledger.reconciler()
        prior = r.doc(ledger.BOOK / "closed-rotor-common-pressure-20261201/review.json", ledger.ROTOR_COMMON_REVIEW)
        self.assertEqual(r.readref(prior["inventory"])["paid_count"], 57)
        self.assertEqual(prior["rotor_common_pressure"]["settlement"]["sha256"], ledger.ROTOR_COMMON_SETTLEMENT)
        self.assertEqual(prior["rotor_common_pressure"]["assessment"]["sha256"], ledger.ROTOR_COMMON_ASSESSMENT)
        evidence = self.check_actual_warm_account(r, ledger.ROTOR_PROTECTED_OWNER,
                                                  ledger.include_rotor_protected_pressure, 57, run_prefix="r37peak-")
        self.assertEqual(evidence["run_id"], ledger.ROTOR_PROTECTED_RUN)
        self.assertEqual(evidence["grant"]["sha256"], ledger.ROTOR_PROTECTED_GRANT)
        if evidence.get("assessment", {}).get("sha256") == "2232b13ffa8b4d62d5b9e985c3127da4b81bd8bf2ad32510a014eec1521f9f10":
            self.assertFalse(evidence["verified_setup"]["pre_upload_platform_returned"])
            self.assertEqual(evidence["status"], "charged_without_native_measurement")
            self.assertNotIn("native_issue", evidence)
            self.assertNotIn("native_rows", evidence)

    def check_actual_warm_account(self, r, directory, reader, prior_count, run_prefix="s35short-"):
        results = list(directory.glob(run_prefix + "*/scientific-result.json"))
        self.assertLessEqual(len(results), 1)
        evidence = {}
        ctx = reader(r, r.sha(results[0]) if results else None, evidence)
        book, _, run, grant = ctx
        account = book.account()
        paid = [row for row in account["closed"] if row["occurrence_id"] == run.name]
        held = [row for row in account["held"] if row["occurrence_id"] == run.name]
        self.assertEqual(len(account["closed"]) - len(paid), prior_count)
        if held:
            ledger.verify_fine_hold(grant, held, paid)
        elif paid:
            row = r.paid_rec(paid[0], {run.name:r.sha(run/"financial-close/settled.json")}, None)
            self.assertIsNone(row["accepted_slot"])
            self.assertIsNone(evidence["formal_score"])
            if results:
                self.assertEqual(evidence["status"], r.doc(results[0], r.sha(results[0]))["status"])
        else:
            cap = book.BOOK / (grant["reservation_id"]+".settled.json")
            self.assertEqual(ledger.verify_no_create(r, ctx, r.sha(cap))["charged_seconds"], 0)
        return evidence

    @unittest.skipUnless((ledger.BOOK / "reconcile.py").is_file()
                         and any((ledger.ROTOR_RANK_FILE_OWNER / "book").glob("*.issued.json")),
                         "Requires the independently issued Rotor pressure study with per-rank preflight")
    def test_rotor_rank_file_account_preserves_the_58_charge_predecessor(self):
        r = ledger.reconciler()
        prior = r.doc(ledger.BOOK / "closed-rotor-protected-pressure-20261201/review.json",
                      ledger.ROTOR_PROTECTED_REVIEW)
        self.assertEqual(r.readref(prior["inventory"])["paid_count"], 58)
        previous = prior["rotor_protected_pressure"]
        self.assertEqual(previous["settlement"]["sha256"], ledger.ROTOR_PROTECTED_SETTLEMENT)
        self.assertEqual(previous["assessment"]["sha256"], ledger.ROTOR_PROTECTED_ASSESSMENT)
        evidence = self.check_actual_warm_account(r, ledger.ROTOR_RANK_FILE_OWNER,
                                                  ledger.include_rotor_rank_file_pressure, 58, run_prefix="r37peak-")
        self.assertEqual(evidence["run_id"], ledger.ROTOR_RANK_FILE_RUN)
        self.assertEqual(evidence["grant"]["sha256"], ledger.ROTOR_RANK_FILE_GRANT)
        if "settlement" in evidence and "assessment" in evidence:
            assessment = r.readref(evidence["assessment"])
            self.assertEqual(evidence.get("pre_upload_controls"), assessment.get("pre_upload_controls"))
            self.assertEqual("native_rows" in evidence, "comparison" in assessment)
            self.assertEqual(set(evidence.get("native_handbacks", {})), set(evidence.get("native_rows", {})))
            self.assertEqual(evidence["assessment"]["sha256"],
                             "1fe5589f79890e2fa537f574cc3282e196683ae1a0429fad955ec7d7951e7e24")
            self.assertEqual(evidence["settlement"]["sha256"],
                             "5d983b30ef6751f751858f42360a2643a80785f4511a4877cf74c5020526ba2e")
            self.assertEqual(evidence["status"], "complete_short_observation")
            self.assertEqual(evidence["native_rows"], {"stock": 51, "common": 200})
            self.assertIsNone(evidence["formal_score"])


class RotorCommonPressureLedgerTests(unittest.TestCase):
    def test_reservation_cannot_cross_machine_budgets(self):
        grant = {"machine": "rotor-37", "reservation_id": "held", "max_vm_seconds": 1200}
        ledger.verify_fine_hold(grant, [grant], [])
        with self.assertRaisesRegex(ValueError, "reservation"):
            ledger.verify_fine_hold(grant, [{**grant, "machine": "stage-35"}], [])
        with self.assertRaisesRegex(ValueError, "reservation"):
            ledger.verify_fine_hold(grant, [grant], [], machine="stage-35")

    def test_charge_with_partial_handback_only_credits_observed_work(self):
        raw = {"status": "charged_without_native_measurement", "owner_error": "native return unavailable"}
        evidence = {}
        ledger.rotor_common_pressure_summary(raw, {}, evidence)
        self.assertNotIn("native_rows", evidence)
        stock = {"role": "stock", "official_score": None, "settled": False, "completed": 51,
                 "changed_updates": 0, "scientific_measurements": {"pressure_ratio": 2.0}}
        for n, status in ((0, "stock_observation_only"), (50, "partial_short_observation"),
                          (200, "complete_short_observation")):
            roles = {"stock": stock}
            if n:
                roles["common"] = {**stock, "role": "common", "completed": 51 + n, "changed_updates": n}
            result = {"status": status, "comparison": {"eligible_for_score": False, "stage_measurements": roles}}
            out = {}
            ledger.rotor_common_pressure_summary(result, {}, out)
            self.assertEqual(sum(out["native_rows"].values()), 51 + n)
            with self.assertRaises(ValueError):
                ledger.rotor_common_pressure_summary({**result, "status": "charged_without_native_measurement"}, {}, {})


class U202RowLedgerTests(unittest.TestCase):
    def test_new_diagnostic_charge_cannot_relabel_an_earlier_row(self):
        prior = {"source_26": "original", "typed_base_26": "typed", "fine_handback": "physical",
                 "paid_count": 55, "subsequent_charges": [{"occurrence_id": "earlier", "ledger_cells": ["old"]}]}
        next_row = {"occurrence_id": "new"}
        current = {**prior, "paid_count": 56, "subsequent_charges": [*prior["subsequent_charges"], next_row]}
        ledger.verify_appended_charge(prior, current, "new")
        for bad in ({**current, "paid_count": 57}, {**current, "fine_handback": None},
                    {**current, "subsequent_charges": [{"occurrence_id": "earlier", "ledger_cells": []}, next_row]},
                    {**current, "subsequent_charges": [*current["subsequent_charges"], next_row]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ledger.verify_appended_charge(prior, bad, "new")

    def test_bounded_preflight_failure_is_separate_from_fine_row(self):
        box = {"expected_ranks": 368, "ordinary_box_passed": False, "last_started_arm": "stock",
               "failure": "stock exit", "arms": {"stock": {"started": True, "native_exit": 19},
                                                 "probe": {"started": False}}}
        result = {"status": "charged_without_native_measurement", "owner_error": "bounded box failure",
                  "box_outcome": box}
        disposition = {"error": result["owner_error"], "return": None}
        evidence = {}
        ledger.u202_box_summary(result, disposition, evidence)
        self.assertEqual(evidence["preliminary_box"]["arms"], box["arms"])
        self.assertNotIn("native_rows", evidence)
        self.assertIsNone(evidence["formal_score"])
        for changes in ({"expected_ranks": 8}, {"arms": {"other": {}}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                ledger.u202_box_summary({**result, "box_outcome": {**box, **changes}}, disposition, {})

    def test_native_measurement_or_technical_close(self):
        nodes = {site: {"native_gas_temperature_K": 321.0} for site in ("8898380", "8898784", "6660469", "8899592")}
        measured = {"status": "measured_observation", "rank_count": 368, "native_bytes": 124,
                    "fine": {"nodes": nodes, "reference_fields_compared": 88}}
        disposition = {"error": None, "return": {"native_exit": 0, "native_bytes": 124}}
        evidence = {}
        ledger.u202_row_summary(measured, disposition, evidence)
        self.assertEqual(evidence["native_rows"], {"u202_observer": 1})
        self.assertIsNone(evidence["formal_score"])
        for field, bad in (("rank_count", 367), ("native_bytes", 123),
                           ("status", "charged_without_native_measurement")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                ledger.u202_row_summary({**measured, field: bad}, disposition, {})
        with self.assertRaisesRegex(ValueError, "station fields"):
            ledger.u202_row_summary({**measured, "fine": {"nodes": {}, "reference_fields_compared": 88}},
                                    disposition, {})
        refused = {"status": "charged_without_native_measurement", "reason": "incomplete native output"}
        evidence = {}
        ledger.u202_row_summary(refused, disposition, evidence)
        self.assertEqual(evidence["reason"], refused["reason"])
        self.assertNotIn("native_rows", evidence)

    @unittest.skipUnless((ledger.HOLD_OWNER / "science.py").is_file(), "Requires the authentic #90 owner")
    def test_historical_registration_only_sees_its_issued_log(self):
        source = ledger.HOLD_OWNER / "science.py"
        original = runpy.run_path(str(source))["reg"]
        grant = json.loads((ledger.HOLD_OWNER / ledger.HOLD_RUN / "grant.json").read_bytes())["grant"]
        log = ledger.ROOT / "truth/calibration-log.yaml"
        current = log.read_bytes()
        with ledger.historical_station_view(ledger.ROOT, ledger.STAGE_FINE_OWNER.parent):
            self.assertEqual(original(), (90, grant["registration_entry_sha256"]))
            self.assertEqual(log.read_bytes(), current)
        read = Path.read_bytes
        def changed(path):
            return b"!" + current[1:] if path == log else read(path)
        with patch.object(Path, "read_bytes", changed), ledger.historical_station_view(ledger.ROOT, ledger.STAGE_FINE_OWNER.parent):
            with self.assertRaisesRegex(ValueError, "registration prefix"):
                original()

    def test_distinct_signed_grant_and_half_cap_predecessor(self):
        fields = {}
        def capture(*_, **kwargs):
            fields.update(kwargs["grant_fields"])
            return (None, {"coarse_authority_sha256": ledger.STAGE_U202_GRANT}, None, None)
        with patch.object(ledger, "subsequent_stage_diagnostic", side_effect=capture):
            ledger.include_stage_u202_row(Mock(), None, {})
        grant = {**fields, "formal": False}
        run = ledger.STAGE_U202_OWNER / ledger.STAGE_U202_RUN
        book = {"coordinator_public_sha256": ledger.HOLD_PUBLIC, "coarse_authority_sha256": ledger.STAGE_U202_GRANT}
        reconciler = Mock()
        reconciler.ref.side_effect = lambda path: {"sha256": book["coarse_authority_sha256"]}
        with patch.object(ledger, "include_diagnostic", return_value=(None, book, run, grant)):
            ledger.include_stage_u202_row(reconciler, None, {})
            for key, wrong in (("run_id", ledger.STAGE_HALF_CAP_RUN), ("native_rows", {"u202_observer": 2}),
                               ("max_vm_seconds", 1401), ("rate_usd_per_vm_hour", 20),
                               ("predecessor_review_sha256", ledger.STAGE_WARM21_REVIEW),
                               ("predecessor_settlement_sha256", ledger.STAGE_WARM21_SETTLEMENT),
                               ("preceding_assessment_sha256", ledger.STAGE_WARM21_ASSESSMENT)):
                with self.subTest(field=key), patch.dict(grant, {key: wrong}), self.assertRaises(ValueError):
                    ledger.include_stage_u202_row(reconciler, None, {})
            with patch.dict(book, {"coarse_authority_sha256": ledger.STAGE_HALF_CAP_GRANT}), self.assertRaisesRegex(ValueError, "grant"):
                ledger.include_stage_u202_row(reconciler, None, {})


class HalfCapWarmLedgerTests(unittest.TestCase):
    def endpoint(self):
        # Both inputs are the released stock packet for this zero-difference control.
        from zipfile import ZipFile
        folder = Path(__file__).parent / "reproductions/stage35_startup"
        analyze = runpy.run_path(str(folder / "wall_oscillation.py"))["run"]
        with tempfile.TemporaryDirectory() as scratch, ZipFile(folder / "warm21-native.zip") as source:
            for name in ("observation.json", "native.log", "history_0.csv"):
                (Path(scratch) / name).write_bytes(source.read(name))
            paired = analyze(Path(scratch))
            raw = json.loads(source.read("observation.json"))
        return dict(classification="measured_observation", scientific_endpoint=True, updates=21, ranks=368,
                    terminal_whole_zones_at_or_above_100K=True, first_crossing=None,
                    terminal_whole_zones=raw["terminal_whole_zones"], wall_sites=raw["sites"],
                    stations=raw["stations"], wall_oscillation=paired, bulk_comparison={"control":"identical"})

    def summary(self, native):
        evidence = {}
        result = dict(status=native["classification"], native=native, native_exit=0, native_bytes=117)
        note = ledger.half_cap_summary(result, dict(error=None, **{"return":{"native_exit":0,"native_bytes":117}}), evidence)
        return evidence, note

    def test_paired_replay_preserves_unrounded_phase_and_terminal_measurements(self):
        native = self.endpoint()
        evidence, _ = self.summary(native)
        self.assertTrue(all(v == 0 for m in evidence["wall_oscillation"]["candidate_minus_baseline_K"].values()
                            for v in m.values()))
        self.assertIsNone(evidence["formal_score"])
        phase = native["wall_oscillation"]
        key = "mean_absolute_odd_even_gap_K"
        phase["candidate"]["sites"]["AP1_T"][key] -= 0.00003
        phase["candidate_minus_baseline_K"]["AP1_T"][key] = round(
            phase["candidate"]["sites"]["AP1_T"][key] - phase["baseline"]["sites"]["AP1_T"][key], 3)
        with self.assertRaisesRegex(ValueError, "unrounded"):
            self.summary(native)
        phase["candidate_minus_baseline_K"]["AP1_T"][key] = (
            phase["candidate"]["sites"]["AP1_T"][key] - phase["baseline"]["sites"]["AP1_T"][key])
        native["terminal_whole_zones"][0].update(minimum_K=99.99997, below_floor=1)
        native["terminal_whole_zones_at_or_above_100K"] = False
        with self.assertRaisesRegex(ValueError, "census"):
            self.summary(native)
        phase["candidate"]["terminal_whole_zones"][0].update(minimum_K=99.99997, below_100K=1)
        evidence, note = self.summary(native)
        self.assertIn("99.99997 K", note)
        self.assertFalse(evidence["terminal_whole_zones_at_or_above_100K"])
        self.assertLess(evidence["wall_oscillation"]["candidate_minus_baseline_K"]["AP1_T"][key], 0)

    def test_allowlisted_run_and_signed_grant_are_both_required(self):
        fields = {}
        def setup(*_, **kw):
            fields.update(kw)
            return (None, {"coarse_authority_sha256":ledger.STAGE_HALF_CAP_GRANT}, None, None)
        with patch.object(ledger, "subsequent_stage_diagnostic", side_effect=setup):
            ledger.include_stage_half_cap(Mock(), None, {})
        grant = dict(fields["grant_fields"], formal=False)
        run = fields["directory"] / grant["run_id"]
        book = {"coordinator_public_sha256":ledger.HOLD_PUBLIC, "coarse_authority_sha256":ledger.STAGE_HALF_CAP_GRANT}
        r = Mock()
        r.ref.side_effect = lambda path: {"sha256":book["coarse_authority_sha256"]}
        with patch.object(ledger, "include_diagnostic", return_value=(None, book, run, grant)):
            ledger.include_stage_half_cap(r, None, {})
            for key in ("preceding_assessment_sha256", "prepared_input_sha256", "run_id", "native_rows", "descriptor_sha256"):
                with self.subTest(key=key), patch.dict(grant, {key:"foreign"}), self.assertRaises(ValueError):
                    ledger.include_stage_half_cap(r, None, {})
            with patch.dict(book, {"coarse_authority_sha256":"foreign"}), self.assertRaisesRegex(ValueError, "grant"):
                ledger.include_stage_half_cap(r, None, {})

    def test_partial_or_setup_failure_has_no_paired_claim(self):
        partial = dict(classification="technical_or_partial", scientific_endpoint=False, guest_phase="partial",
                       native_reason="stop", rows_at_exit=3, partial_probe_histories={}, retained=["progress.json"])
        evidence, _ = self.summary(partial)
        self.assertEqual(evidence["rows_at_exit"], 3)
        self.assertNotIn("wall_oscillation", evidence)
        with self.assertRaisesRegex(ValueError, "interrupted"):
            self.summary(dict(partial, bulk_comparison={}))
        evidence = {}
        ledger.half_cap_summary(dict(status="charged_without_native_comparison", native=None,
                                    owner_error="preflight"), {"return":None}, evidence)
        self.assertEqual(evidence["owner_error"], "preflight")
        self.assertNotIn("terminal_whole_zones", evidence)


class CandidateCaptureLedgerTests(unittest.TestCase):
    def test_target_time_preliminary_reference_and_actual_roles(self):
        wire = {"reference_receipt_sha256": ledger.STAGE_RHS_CONTROL, "historical_match": True,
                "healthy_reference": "archived_193", "runs": {"reporter_healthy": {}, "reporter_damaged": {}}}
        target = {"status": "verified", "formal_score": None, "wire": {"record": wire}}
        note = ledger.target_time_control(target)
        self.assertEqual(note["native_roles"], ["reporter_damaged", "reporter_healthy"])
        self.assertNotIn("native_rows", note)
        wire["healthy_reference"] = "same_boot_fallback"
        with self.assertRaisesRegex(ValueError, "preliminary native roles"):
            ledger.target_time_control(target)
        wire["historical_match"] = False
        with self.assertRaisesRegex(ValueError, "preliminary native roles"):
            ledger.target_time_control(target)
        wire["runs"]["stock_healthy"] = {}
        self.assertEqual(ledger.target_time_control(target)["healthy_reference"], "same_boot_fallback")
        wire["reference_receipt_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "different original target"):
            ledger.target_time_control(target)

    def test_target_time_claim_binds_the_closed_control_and_new_allowance(self):
        grant = {"run_id": "diagnostic", "registration_attempt": 194, "registration_entry_sha256": ledger.STAGE_TARGET_TIME_ROW,
                 "formal": False, "same_boot_stock": False, "predecessor_settlement_sha256": ledger.STAGE_RHS_SETTLEMENT,
                 "binary_sha256": "base", "diagnostic_binary_sha256": "reporter", "prebulk_upload_bytes": 12_391_038,
                 "prebulk_release_sha256": "payload", "qualification_sha256": "proof",
                 "original_target_sha256": ledger.STAGE_RHS_CONTROL, "target_seconds": 200}
        booking = {"coordinator_public_sha256": ledger.HOLD_PUBLIC, "coarse_authority_sha256": "grant"}
        r = Mock()
        r.ref.return_value = {"sha256": "grant"}
        ctx = (Mock(), booking, ledger.STAGE_TARGET_TIME_OWNER / grant["run_id"], grant)
        with patch.object(ledger, "include_diagnostic", return_value=ctx) as include:
            evidence = {}
            self.assertEqual(ledger.include_stage_target_time_recovery(r, None, evidence), ctx)
            self.assertEqual(include.call_args.args[1:4], (ledger.STAGE_TARGET_TIME_OWNER, ledger.STAGE_TARGET_TIME_RELEASE, {"candidate": 8}))
            self.assertEqual(evidence["target_control_max_seconds"], 200)
            self.assertNotIn("status", evidence)
            for key, invalid in (("registration_attempt", 193), ("registration_entry_sha256", ledger.STAGE_RHS_ROW),
                                 ("predecessor_settlement_sha256", ledger.STAGE_FIXED_SETTLEMENT),
                                 ("prebulk_upload_bytes", 12_390_409), ("target_seconds", 90),
                                 ("original_target_sha256", ledger.STAGE_RHS_SETTLEMENT)):
                with self.subTest(key=key), patch.dict(grant, {key: invalid}), self.assertRaises(ValueError):
                    ledger.include_stage_target_time_recovery(r, None, {})

    def test_target_time_and_earlier_owner_imports_remain_separate(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(sys.modules):
            original = sys.modules["predecessor"] = object()
            path = list(sys.path)
            for name in ("rhs193", "target194"):
                p = Path(root)/name
                p.mkdir()
                (p/"predecessor.py").write_text(f"edition = {name!r}\n")
            with ledger.capture_reader_imports(Path(root)/"target194"):
                import predecessor as successor
                with ledger.capture_reader_imports(Path(root)/"rhs193"):
                    import predecessor as earlier
                    self.assertEqual(earlier.edition, "rhs193")
                self.assertIs(sys.modules["predecessor"], successor)
                self.assertEqual(successor.edition, "target194")
            self.assertIs(sys.modules["predecessor"], original)
            self.assertEqual(sys.path, path)

    @unittest.skipUnless((ledger.BOOK/"closed-stage-rhs-prebulk-timeout-20261130/review.json").is_file(),
                         "Requires the published 46-charge Stage 35 predecessor")
    def test_target_time_reopens_actual_46_charge_predecessor(self):
        r = ledger.reconciler()
        previous = ledger.BOOK/"closed-stage-rhs-prebulk-timeout-20261130/review.json"
        report, book = r.previous(ledger.SimpleNamespace(previous=previous, previous_sha256=ledger.STAGE_RHS_REVIEW))
        before = report["stage_rhs_location"]
        self.assertEqual(book["paid_count"], 46)
        self.assertEqual(book["open_reservations"], [])
        self.assertEqual(before["settlement"]["sha256"], ledger.STAGE_RHS_SETTLEMENT)
        self.assertEqual(before["target_control"]["sha256"], ledger.STAGE_RHS_CONTROL)
        self.assertFalse(before["stage_candidate_started"])
        self.assertIsNone(before["formal_score"])
        self.assertNotIn("stage_target_time_recovery", report)
        evidence = {}
        owner, _, run, _ = ledger.include_stage_rhs_location(r, before["assessment"]["sha256"], evidence)
        closed = [row for row in owner.account()["closed"] if row["occurrence_id"] == run.name]
        self.assertEqual(len(closed), 1)
        paid = r.paid_rec(closed[0], {run.name: ledger.STAGE_RHS_SETTLEMENT}, None)
        self.assertIsNone(paid["accepted_slot"])
        self.assertEqual(evidence, before)

    def test_rhs_control_refusal_and_unassessed_capture_are_separate(self):
        refusal = {"status": "refused_before_stage_input", "sha256": "receipt", "reason": "insufficient native slots"}
        result = {"status": "charged_without_scientific_claim", "target_control": refusal}
        evidence = {"formal_score": None}
        note = ledger.rhs_location_note(result, evidence, "old note")
        self.assertIn("before the Stage 35 inputs", note)
        self.assertEqual(evidence["status"], "paid_target_control_refused")
        self.assertFalse(evidence["stage_candidate_started"])
        self.assertNotIn("rhs_location", evidence)
        self.assertNotIn("native_rows", evidence)
        self.assertIsNone(evidence["formal_score"])
        self.assertEqual(ledger.rhs_location_note({"status": result["status"]}, {}, "no verified child"), "no verified child")
        with self.assertRaisesRegex(ValueError, "inconsistent pre-bulk refusal"):
            ledger.rhs_location_note({**result,"candidate_diagnostic": {}}, {}, "")

    def test_rhs_owned_absent_and_invalid_evidence(self):
        raw = dict(status="located", ranks_with_observed_executable=368, advancing_unique_ranks=368,
                   same_boot_stock=False, formal_score=None, zone=1, solver="SST", equation="omega",
                   component=1, outer=4, inner=0, owned_nan_count=1, same_failure_window_as_191=False,
                   gid=5791, owner_rank=1)
        step = dict(historical_189_rows=4, observed_complete_master_and_zone_updates=4, fifth_update_completed=False,
                    effective_fixed10_through_last_complete_update=True, native_endpoint_available=False,
                    same_boot_stock=False, formal_score=None)
        diag = {"status":"native_nonzero_with_diagnostic","fixed_cfl10":step,"rhs_location":raw}
        receipt = {"candidate_diagnostic":diag, "status":"charged_without_scientific_claim"}
        evidence = {}
        self.assertIn("point 5791", ledger.rhs_location_note(receipt,evidence,""))
        self.assertEqual(evidence["rhs_location"]["owner_rank"],1)
        raw["status"] = "no_owned_rhs_witness"
        raw["owned_nan_count"] = 0
        with self.assertRaisesRegex(ValueError, "empty RHS witness"):
            ledger.rhs_location_note(receipt,{}, "")
        del raw["gid"]
        self.assertIn("no owned", ledger.rhs_location_note(receipt,evidence,""))
        self.assertNotIn("owner_rank",evidence["rhs_location"])
        raw["advancing_unique_ranks"] -= 1
        with self.assertRaisesRegex(ValueError, "core proof"):
            ledger.rhs_location_note(receipt,{}, "")
        for status in ("invalid", "unobserved"):
            diag["rhs_location"] = {"status":status,"reason":"no verified point","parsed_but_unattributed":{"gid":5791}}
            ledger.rhs_location_note(receipt,evidence,"incomplete result")
            self.assertEqual(evidence["rhs_location"], {"status":status, "reason":"no verified point"})

    @unittest.skipUnless((ledger.STAGE_RHS_OWNER.parent/"validated-final/failed/received/verified.json").is_file(),
                         "Requires the Stage 35 native-receiver controls")
    def test_rhs_emitted_controls_and_settled_predecessor(self):
        checks = ledger.STAGE_RHS_OWNER.parent/"validated-final"
        for role, rc, count, expected in (("failed",1,4,"located"),("healthy",0,8,"unobserved"),("hard-empty",124,0,"unobserved")):
            state = json.loads((checks/role/"received/verified.json").read_bytes())
            evidence = {}
            self.assertEqual(state["native_exit"],rc)
            ledger.rhs_location_note({"candidate_diagnostic":state},evidence,"control")
            self.assertEqual(evidence["rhs_location"]["status"],expected)
            self.assertEqual(evidence["fixed_step"]["observed_complete_updates"],count)
        previous = ledger.BOOK/"closed-stage-fine-fixed-cfl10-20261130/review.json"
        review, inventory = ledger.reconciler().previous(ledger.SimpleNamespace(previous=previous,previous_sha256=ledger.STAGE_FIXED_REVIEW))
        self.assertEqual(review["stage_fixed_cfl"]["settlement"]["sha256"],ledger.STAGE_FIXED_SETTLEMENT)
        self.assertEqual(inventory["paid_count"],45)
        self.assertEqual(review["stage35_interface_checks"]["passed_both"],6)

    @unittest.skipUnless(any((ledger.STAGE_RHS_OWNER/"book").glob("*.issued.json")), "Requires an issued RHS registration")
    def test_rhs_signed_account_preserves_historical_charges(self):
        reader = ledger.reconciler()
        evidence = {}
        book, booking, run, grant = ledger.include_stage_rhs_location(reader,None,evidence)
        self.assertEqual(grant["registration_entry_sha256"],ledger.STAGE_RHS_ROW)
        self.assertNotEqual(evidence["base_binary_sha256"],evidence["diagnostic_binary_sha256"])
        account = book.account()
        self.assertEqual(len([v for v in account["closed"] if v["occurrence_id"]!=run.name]),45)
        if not (run/"financial-close/settled.json").exists():
            held = [v for v in account["held"] if v["occurrence_id"]==run.name]
            if held:
                ledger.verify_fine_hold(grant,held,[])
            else:
                zero=book.BOOK/(grant["reservation_id"]+".settled.json")
                self.assertEqual(ledger.verify_no_create(reader,(book,booking,run,grant),reader.sha(zero))["charged_seconds"],0)
        else:
            charge, = (v for v in account["closed"] if v["occurrence_id"]==run.name)
            self.assertIsNone(reader.paid_rec(charge,{run.name:reader.sha(run/"financial-close/settled.json")},None)["accepted_slot"])
            self.assertEqual(evidence["status"],"paid_awaiting_assessment")

    @unittest.skipUnless(any((ledger.STAGE_FIXED_OWNER / "book").glob("*.issued.json")),
                         "Requires the signed fixed-CFL occurrence and its independently closed predecessor")
    def test_fixed_account_reopens_issued_station_after_import_scope(self):
        r = ledger.reconciler()
        book, _, run, grant = ledger.include_stage_fixed_cfl(r, None, {})
        # This delayed account read occurs after both owner import scopes have exited.
        account = book.account()
        prior = (ledger.STAGE_FIXED_OWNER / "predecessor-check.json").read_bytes()
        self.assertEqual(hashlib.sha256(prior).hexdigest(),
                         "6354c45ddd48deaa0c0217837d61048417c6cd668a672b0128ed257a2d800d34")
        historical = json.loads(prior)["closed"]
        self.assertEqual(len(historical), 44)
        self.assertEqual({x["occurrence_id"]: x for x in account["closed"] if x["occurrence_id"] != run.name},
                         {x["occurrence_id"]: x for x in historical})
        self.assertEqual(grant["registration_entry_sha256"], ledger.STAGE_FIXED_ROW)
        self.assertEqual(ledger.MOMENTUM_LIMITS, runpy.run_path(str(ledger.STATION_CHECK))["MOMENTUM_LIMITS"])

    close = {"sha256": "closed", "path": "settled.json"}

    def result(self, status, *, separate_status="charged_without_scientific_claim", rc=1):
        return {"status": separate_status, "formal_score": None, "same_boot_stock": False, "settlement": self.close,
                "capture_sha256": "capture", "capture": {"status": status, "same_boot_stock": False, "formal_score": None,
                "wire_bytes": 3000, "capture_verified": True, "native_exit": rc}, "candidate_diagnostic": {"status": status}}

    def test_partial_interruption_and_native_refusal_keep_prefix_without_an_endpoint(self):
        for status, rc in (("native_nonzero_with_diagnostic", 1), ("technical_interruption_with_live_child_prefix_only", 124)):
            result = self.result(status, rc=rc)
            rows = {"run.csv": {"rows": [0, 1, 2]}}
            if rc == 124:
                result["candidate_diagnostic"]["live_prefix"] = {"rows": rows}
            else:
                result["candidate_diagnostic"].update(child={"rc": 19}, readings=rows, rank_advance_count=368)
            evidence = {"settlement": self.close}
            ledger.capture_outcome(result, evidence)
            self.assertEqual(evidence["printed_rows"], {"run.csv": 3})
            self.assertNotIn("native_rows", evidence)
            self.assertNotIn("candidate_zone_minima_K", evidence)
            self.assertEqual(evidence["guest_exit"], rc)
        with self.assertRaisesRegex(ValueError, "another settlement"):
            ledger.capture_outcome(result, {"settlement": {"sha256": "different"}})

    def test_endpoint_only_on_verified_whole_zones_and_zero_exit(self):
        status = "completed_candidate_only"
        result = self.result(status, separate_status=status, rc=0)
        result["full_geometry"] = StageFineLimiterLedgerTests.arm([99., 125., 111.], [1, 0])
        evidence = {"settlement": self.close}
        ledger.capture_outcome(result, evidence)
        self.assertEqual(evidence["native_rows"], {"candidate": 8})
        self.assertFalse(evidence["full_thermal_recovery"])
        self.assertNotIn("stock", evidence["original_tip_endpoint_K"])
        result["capture"]["native_exit"] = 1
        with self.assertRaisesRegex(ValueError, "without successful native"):
            ledger.capture_outcome(result, evidence)
        result["capture"]["native_exit"] = 0
        result["status"] = "charged_without_scientific_claim"
        with self.assertRaisesRegex(ValueError, "incomplete capture"):
            ledger.capture_outcome(result, evidence)

    def test_fixed_step_partial_and_full_status_follow_native_updates(self):
        for n, endpoint in [(0, False), (4, False), (5, False), (8, True)]:
            step = {"observed_complete_master_and_zone_updates": n, "effective_fixed10_through_last_complete_update": n > 0,
                    "fifth_update_completed": n >= 5, "native_endpoint_available": endpoint, "historical_189_rows": 4,
                    "same_boot_stock": False, "formal_score": None}
            diagnostic = {"status": "completed_candidate_only" if endpoint else "native_nonzero_with_diagnostic", "fixed_cfl10": step}
            self.assertEqual(ledger.fixed_step_summary(diagnostic)["passed_prior_abort_update"], n >= 5)
            step["native_endpoint_available"] = not endpoint
            with self.assertRaisesRegex(ValueError, "native endpoint"):
                ledger.fixed_step_summary(diagnostic)

    def test_no_captured_evidence_preserves_paid_unassessed(self):
        evidence = {"settlement": self.close}
        result = {"settlement": self.close, "formal_score": None, "status": "charged_without_scientific_claim"}
        ledger.capture_outcome(result, evidence)
        self.assertEqual(evidence["status"], "paid_without_scientific_result")
        self.assertNotIn("native_rows", evidence)

    @unittest.skipUnless(any((ledger.STAGE_CAPTURE_OWNER / "book").glob("*.issued.json")),
                         "Requires the actual signed candidate-only account")
    def test_new_owner_after_historical_fine_owner_preserves_imports_and_signed_account(self):
        # Both frozen science packages import distinct bare 'job' modules.
        reconciler = ledger.reconciler()
        ledger.include_stage_fine_limiter(reconciler, None, {})
        original_job = sys.modules.get("job")
        ctx = ledger.include_stage_candidate_capture(reconciler, None, {})
        book, booking, run, grant = ctx
        self.assertIs(sys.modules.get("job"), original_job)
        self.assertEqual(grant["native_rows"], {"candidate": 8})
        self.assertEqual(grant["registration_entry_sha256"], ledger.STAGE_CAPTURE_ROW)
        self.assertEqual(booking["coordinator_public_sha256"], ledger.HOLD_PUBLIC)
        snapshot = book.account()
        held = [v for v in snapshot["held"] if v["occurrence_id"] == run.name]
        paid = [v for v in snapshot["closed"] if v["occurrence_id"] == run.name]
        if held:
            ledger.verify_fine_hold(grant, held, paid)
        elif paid:
            self.assertEqual(len(paid), 1)
            self.assertGreater(paid[0]["charged_seconds"], 0)
        else:
            zero = book.BOOK / (grant["reservation_id"] + ".settled.json")
            self.assertEqual(ledger.verify_no_create(reconciler, ctx, reconciler.sha(zero))["charged_seconds"], 0)

    @unittest.skipUnless((ledger.BOOK / "closed-stage-fine-limiter-20261130/review.json").is_file(),
                         "Requires published 43-charge predecessor")
    def test_real_43_charge_predecessor(self):
        path = ledger.BOOK / "closed-stage-fine-limiter-20261130/review.json"
        review, inv = ledger.reconciler().previous(ledger.SimpleNamespace(previous=path, previous_sha256=ledger.STAGE_FINE_REVIEW))
        self.assertEqual(inv["paid_count"], 43)
        self.assertEqual(review["stage_fine_limiter"]["settlement"]["sha256"], ledger.STAGE_FINE_SETTLEMENT)
        self.assertEqual(review["stage_fine_limiter"]["native_rows"], {"stock": 8})


if __name__ == "__main__":
    unittest.main()
