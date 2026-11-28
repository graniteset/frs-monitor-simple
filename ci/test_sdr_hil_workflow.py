from pathlib import Path
import unittest

from ci.validate_sdr_hil_dispatch import validate_dispatch


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/sdr-hil.yml"


class SDRHILDispatchTests(unittest.TestCase):
    def setUp(self):
        self.values = {
            "SDR_HIL_REF": "refs/heads/main",
            "SDR_HIL_REF_TYPE": "branch",
            "SDR_HIL_DEFAULT_BRANCH": "main",
            "SDR_HIL_REF_PROTECTED": "true",
            "SDR_HIL_SHA": "a" * 40,
            "SDR_HIL_CONFIRM_SHA": "a" * 40,
            "SDR_HIL_PROBE_BOARD": "true",
            "SDR_HIL_CONFIRM_BOARD_ACCESS": "true",
        }

    def test_accepts_only_explicit_confirmation_for_default_branch_commit(self):
        validate_dispatch(self.values)

    def test_rejects_missing_boolean_confirmations(self):
        for key in ("SDR_HIL_PROBE_BOARD", "SDR_HIL_CONFIRM_BOARD_ACCESS"):
            with self.subTest(key=key):
                values = dict(self.values)
                values[key] = "false"
                with self.assertRaisesRegex(ValueError, "explicitly enabled"):
                    validate_dispatch(values)

    def test_rejects_non_default_branch_tag_or_mismatched_sha(self):
        cases = (
            ({"SDR_HIL_REF": "refs/heads/feature/test"}, "default branch"),
            ({"SDR_HIL_REF_TYPE": "tag"}, "default branch"),
            ({"SDR_HIL_REF_PROTECTED": "false"}, "branch protection"),
            ({"SDR_HIL_SHA": "not-a-sha"}, "missing or malformed"),
            ({"SDR_HIL_CONFIRM_SHA": "b" * 40}, "does not match"),
            ({"SDR_HIL_CONFIRM_SHA": "abc"}, "full 40-character"),
            ({"SDR_HIL_DEFAULT_BRANCH": ""}, "default branch"),
        )
        for updates, message in cases:
            with self.subTest(updates=updates):
                values = {**self.values, **updates}
                with self.assertRaisesRegex(ValueError, message):
                    validate_dispatch(values)

    def test_board_job_is_dispatch_only_protected_and_conditioned_on_confirmation(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        triggers = workflow.split("permissions:", 1)[0]
        board_job = workflow.split("  board-inventory:", 1)[1].split("  hardware-cycle:", 1)[0]
        self.assertIn("workflow_dispatch:", triggers)
        self.assertNotIn("push:", triggers)
        self.assertNotIn("pull_request:", triggers)
        self.assertIn("confirm_board_access:", triggers)
        self.assertIn("type: boolean", triggers)
        self.assertIn("default: false", triggers)
        self.assertIn("confirm_sha:", triggers)
        self.assertIn("type: string", triggers)
        self.assertIn("required: true", triggers)
        for required_gate in (
            "inputs.probe_board == true",
            "inputs.confirm_board_access == true",
            "inputs.confirm_sha == github.sha",
            "github.ref_protected == true",
            "github.ref_type == 'branch'",
            "github.event.repository.default_branch",
        ):
            with self.subTest(gate=required_gate):
                self.assertIn(required_gate, board_job)
        self.assertIn("environment: sdr-hardware", board_job)
        self.assertIn("python3 ci/validate_sdr_hil_dispatch.py", board_job)
        hardware_cycle = workflow.split("  hardware-cycle:", 1)[1]
        self.assertIn("if: ${{ false }}", hardware_cycle)


if __name__ == "__main__":
    unittest.main()
