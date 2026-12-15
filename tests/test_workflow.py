import json
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # BaseLoader preserves the GitHub "on" key instead of treating it as YAML 1.1 true.
        cls.workflow = yaml.load((ROOT / ".github/workflows/build.yml").read_text(), Loader=yaml.BaseLoader)
        cls.stage = yaml.load((ROOT / ".github/workflows/stage.yml").read_text(), Loader=yaml.BaseLoader)
        cls.config = json.loads((ROOT / "config/build.json").read_text())

    def test_build_can_only_be_started_manually(self):
        self.assertEqual(set(self.workflow["on"]), {"workflow_dispatch"})
        self.assertEqual(set(self.stage["on"]), {"workflow_call"})

    def test_pipeline_failures_are_not_hidden_by_tee(self):
        for document in (self.workflow, self.stage):
            default = document.get("defaults", {}).get("run", {}).get("shell")
            for job in document["jobs"].values():
                job_default = job.get("defaults", {}).get("run", {}).get("shell", default)
                for step in job.get("steps", []):
                    if "run" in step:
                        self.assertEqual(step.get("shell", job_default), "bash", step.get("name", step["run"]))

    def test_sdk_transfer_chain_is_connected(self):
        jobs = self.workflow["jobs"]
        previous_job = None
        previous_artifact = None
        for name in ("dependencies", *self.config["stages"]):
            job = jobs[name]
            self.assertEqual(job["uses"], "./.github/workflows/stage.yml")
            self.assertEqual(job["with"]["stage"], name)
            if previous_job:
                self.assertIn(previous_job, job["needs"])
                self.assertEqual(job["with"]["input-artifact"], previous_artifact)
            previous_job = name
            previous_artifact = job["with"]["output-artifact"]
        self.assertEqual(jobs[previous_job]["with"]["package"], "true")
        self.assertIn(previous_job, jobs["relocation"]["needs"])
        downloads = [s for s in jobs["relocation"]["steps"]
                     if s.get("uses", "").startswith("actions/download-artifact@")]
        self.assertEqual([s["with"]["name"] for s in downloads], [previous_artifact])

    def test_build_and_relocation_use_declared_architectures(self):
        self.assertEqual(self.stage["jobs"]["build"]["runs-on"], self.config["runner"])
        targets = self.workflow["jobs"]["relocation"]["strategy"]["matrix"]["include"]
        self.assertEqual({t["arch"] for t in targets}, set(self.config["architectures"]))
        self.assertEqual(len({t["runner"] for t in targets}), len(targets))


if __name__ == "__main__":
    unittest.main()
