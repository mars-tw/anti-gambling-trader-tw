"""Offline audit controls. No market downloads or research tree required."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = (Path(__file__).resolve().parents[1] / ".agents/skills/ai-strategy-discovery/scripts/review_run.py")
spec = importlib.util.spec_from_file_location("review_run", SCRIPT)
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)


def paired_metrics():
    def outcome(result, *, benchmark=False):
        data = {"initial_equity":100, "final_equity":100 * (1+result), "currency":"USD",
                "net_total_return":result, "max_drawdown":-.2 if benchmark else -.1,
                "closed_trades":1 if benchmark else 20, "fees_paid":1, "taxes_paid":0, "exposure":.8}
        if benchmark:
            data.update(benchmark_funding_sessions=20, benchmark_funding_floor=.90,
                        benchmark_funding_fraction=.95, benchmark_funding_principal_committed=95)
        return data

    return {
        "metrics":outcome(.12), "stress_metrics":outcome(.09),
        "baseline_metrics":outcome(.1, benchmark=True), "stress_baseline_metrics":outcome(.07, benchmark=True),
        "development_metrics":outcome(.06), "mean_daily_excess":.003, "stress_mean_daily_excess":.001,
        "blockers":[], "p_raw":.001, "p_holm_cumulative":.003,
        "bootstrap":{"available":True,"mean_excess":.003,"ci_low":.001,"ci_high":.004,"p_one_sided":.001},
    }


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.asset = {"asset_id":"us_D", "symbol":"D", "market":"us",
                      "config":{"currency":"USD","initial_equity":100}, "required_blockers":set(),
                      "development":["2014-01-01","2015-12-31"],"validation":["2016-01-01","2023-12-31"]}
        self.candidates = [{"id":name, "window":i, "family":"pair"} for i,name in enumerate(("a","b"), start=2)]
        self.plan = {"run_id":"packet","candidates":self.candidates,
                     "statistics":{"family_size":3,"prior_actual_search_trials":1,"bootstrap_replicates":49999},
                     "cumulative_tests":{"prior_tests":1,"declared_new_tests":2,"family_size":3}}
        self.armed = {"data_sha256":{"us_D":"a"*64}}
        self.choice = {"asset_id":"us_D", "candidate":self.candidates[0]}
        self.selected = {"us":self.choice,"tw":None,"crypto":None}
        self.rows = [
            dict(paired_metrics(),trial_id=f"packet:us_D:{candidate['id']}",asset_id="us_D",symbol="D",
                 market="us",candidate=candidate,hashes=self.armed,eligible=True,status="ELIGIBLE_VALIDATION",
                 gate_reasons=[],data_rejected_before_performance=False,
                 windows={k:self.asset[k] for k in ("development","validation")})
            for candidate in self.candidates
        ]
        self.validation = {
            "trial_id":"packet","trials":self.rows,"selected":self.selected,
            "cumulative_holm":{"prior_raw_p":[.50], "prior_holm_cumulative":[.50], "new_data_rejected_p1_slots":0,
                               "prior_trial_count":1,"new_trial_count":2,"family_size":3},
        }

    def verify_rows(self, packet):
        return review.verify_rows(self.plan, {"us_D":self.asset}, self.armed, packet, [.50])

    def test_exact_holm_family_and_original_trial_fields(self):
        self.assertEqual(self.verify_rows(self.validation), {"us_D":self.rows})
        for key, value in (("trial_id","wrong"),("eligible",1),("windows",{}),("hashes",{}),("status","PENDING"),
                           ("p_raw",.0012),("p_holm_cumulative",.001),("bootstrap",{"available":False}),
                           ("stress_mean_daily_excess",float("nan"))):
            with self.subTest(key=key):
                altered = copy.deepcopy(self.validation)
                altered["trials"][0][key] = value
                with self.assertRaises(review.Invalid):
                    self.verify_rows(altered)

    def test_cumulative_and_arithmetic_daily_excess_can_disagree(self):
        self.rows[0]["metrics"].update(net_total_return=.05, final_equity=105)
        result = review.summarize(self.rows,{"run_id":"packet","orders":0,"entries":[],"status":"EMPTY"},
                                  {"us_D":self.asset},1,25,self.selected)
        self.assertEqual(result["counts"]["daily_wins_both"],2)
        self.assertEqual(result["counts"]["cumulative_wins_both"],1)
        self.assertEqual(result["counts"]["prospective_pass"],1)
        self.assertEqual(len(result["comparisons"]),2)
        self.assertFalse(result["comparisons"][0]["eligible_with_extra_checks"])
        self.assertTrue(result["comparisons"][1]["eligible_with_extra_checks"])
        self.assertEqual(result["daily_compound_disagreements"][0]["candidate"],"a")
        self.assertIn("日均 +0.30000，累計 -5.00", review.human(result))

    def test_no_rounding_down_to_impossible_bootstrap_p_value(self):
        self.rows[0]["bootstrap"]["p_one_sided"] = self.rows[0]["p_raw"] = 1e-15
        with self.assertRaises(review.Invalid):
            review.check_evidence(self.rows[0], self.asset, 49999)

    def test_final_requires_eligible_validation_and_both_costs(self):
        blank = {"selected":None,"evaluated":False,"verdict":None,"p_raw":1,"p_holm":1}
        row = dict(paired_metrics(), selected=self.choice,asset_id="us_D", evaluated=True, verdict="PAPER_CANDIDATE",
                   gate_failures=[],passed_point_gates=True,p_holm=.003)
        final = {"status":"completed","selected":self.selected,"holm_family_size":3,
                 "markets":{"us":row,"tw":blank,"crypto":blank}}

        def checked():
            return review.final_entries(final,{"us_D":self.rows},{"us_D":self.asset},self.armed)

        self.assertEqual(checked()[0]["symbol"],"D")
        for target in (self.rows[0], row):
            target["stress_metrics"]["closed_trades"] = 19
            with self.assertRaises(review.Invalid):
                checked()
            target["stress_metrics"]["closed_trades"] = 20
        row["stress_metrics"].update(net_total_return=-.2,final_equity=80)
        with self.assertRaises(review.Invalid):
            checked()

    def test_old_schema_or_missing_basket_does_not_look_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/"runner.py").write_text("raise RuntimeError('NEVER IMPORT ME')",encoding="utf-8")
            process = subprocess.run([sys.executable,"-B",str(SCRIPT),tmp,"--json"],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
            self.assertEqual(process.returncode,2)
            self.assertEqual(json.loads(process.stdout)["status"],"BLOCKED")
            self.assertEqual(process.stderr,b"")
            self.assertEqual([p.name for p in folder.iterdir()], ["runner.py"])

    def test_manifest_pin_and_sibling_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Match review_run's resolved root. Windows hosted runners may
            # supply a short path or a junction for the system temp folder.
            root = Path(tmp).resolve(strict=True) / "run"
            root.mkdir()
            evidence = root / "abc"
            evidence.write_bytes(b"ABC")
            manifest = {"file_count":1,"bytes":3,
                        "files":[{"path":"abc","bytes":3,"sha256":review.sha(evidence)}]}
            path = root/"artifact-manifest.json"
            path.write_text(json.dumps(manifest),encoding="utf-8")
            verified = {"artifact_manifest":{"file_count":1,"bytes":3,"sha256":review.sha(path)}}
            self.assertEqual(review.verify_manifest(root,verified,review.sha(path))["abc"],review.sha(evidence))
            with self.assertRaises(review.Invalid):
                review.verify_manifest(root,verified,"0"*64)
            evidence.write_bytes(b"ABD")
            with self.assertRaises(review.Invalid):
                review.verify_manifest(root,verified,None)
            with self.assertRaises(review.Invalid):
                review.resolve_file(root,"../../outside.json",sibling=True)

    def test_duplicate_keys_and_nonfinite_json_block_review(self):
        for raw in ('{"orders":1,"orders":0}','{"p_raw":1e999}','{"p_raw":NaN}'):
            with self.assertRaises(review.Invalid):
                review.parse(raw)


if __name__ == "__main__":
    unittest.main()
