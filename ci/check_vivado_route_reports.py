#!/usr/bin/env python3
"""Fail-closed parser/gate for Vivado routed timing and DRC reports."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

try:  # Support both `python -m ci.check_vivado_route_reports` and script execution.
    from .route_evidence import EvidenceError, verify_manifest
except ImportError:  # pragma: no cover - exercised by the workflow entry point.
    from route_evidence import EvidenceError, verify_manifest


TIMING_COLUMNS = re.compile(
    r"WNS\(ns\)\s+TNS\(ns\)\s+TNS Failing Endpoints\s+TNS Total Endpoints\s+"
    r"WHS\(ns\)\s+THS\(ns\)\s+THS Failing Endpoints\s+THS Total Endpoints"
)
NUMBERS = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
EXPECTED_NO_OUTPUT_DELAY_CONTROLS = {"enable", "txnrx"}
EXPECTED_CLOCK_OUTPUT = "tx_clk_out_p"
EXPECTED_FEEDBACK_CLOCK = "tx_fb_clk"
MINIMUM_HOLD_SLACK_NS = 0.150
# These are the only methodology findings currently allowed by the strict gate.
# Each allowance is deliberately narrow and its rationale is emitted into the
# acceptance summary. XDCC clock-override warnings are conditional on matching
# the reviewed FRS profile constraint; they are not blanket rule waivers.
NON_BLOCKING_METHODOLOGY_RULES = {
    "DPIR-1": "asynchronous-reset input flops are not packed into DSP registers; optimization/resource/power concern, not a functional or timing violation by itself",
    "XDCB-5": "Vivado Tcl object lookup efficiency warning only; no implemented timing or functional effect",
}
CONDITIONAL_METHODOLOGY_RULES = {"XDCC-4", "XDCC-8"}
METHODOLOGY_ROW = re.compile(
    r"^\|\s*([A-Z][A-Z0-9-]*)\s*\|\s*(Critical Warning|Warning|Advisory|Error)\s*\|\s*([^|]*?)\s*\|\s*(\d+)\s*\|$"
)


def _verified_rx_clock_override(constraints_path: Path | None) -> bool:
    """Check that the provisional FRS XDC documents and applies its RX clock override."""
    if constraints_path is None or not constraints_path.is_file():
        return False
    text = constraints_path.read_text(errors="replace")
    text_without_comments = re.sub(r"(?m)#.*$", "", text).replace("\\\n", " ")
    expected = re.compile(
        r"(?m)^\s*create_clock\s+-name\s+rx_clk\s+-period\s+39\.063\s+"
        r"\[get_ports\s+rx_clk_in_p\]\s*$"
    )
    documented = "intentionally replaces" in text and "250 MHz" in text
    return documented and len(expected.findall(text_without_comments)) == 1


def _section(text: str, heading: str) -> tuple[int, str] | None:
    """Return a numbered check_timing section's count and body, fail-closed."""
    matches = list(
        re.finditer(
            rf"(?m)^\s*\d+\.\s+checking {re.escape(heading)}\s*\((\d+)\)\s*$",
            text,
        )
    )
    # Vivado prints each result once in the table of contents and once with details.
    if len(matches) != 2:
        return None
    toc_count, detail_count = (int(match.group(1)) for match in matches)
    if toc_count != detail_count:
        return None
    next_section = re.search(r"(?m)^\s*\d+\.\s+checking ", text[matches[1].end():])
    end = matches[1].end() + next_section.start() if next_section else len(text)
    return detail_count, text[matches[1].end():end]


def _listed_ports(section: str, category: str) -> tuple[int, set[str]] | None:
    """Parse a Vivado check_timing category and the port names below it."""
    header = re.compile(
        rf"(?m)^\s*There (?:are|is) (\d+) ports? {re.escape(category)}[^\n]*\n"
    )
    matches = list(header.finditer(section))
    if len(matches) != 1:
        return None
    count = int(matches[0].group(1))
    ports: set[str] = set()
    for line in section[matches[0].end():].splitlines():
        value = line.strip()
        if not value:
            if ports:
                break
            continue
        # Port names in this section are bare identifiers, one per line.
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\[[0-9]+\])?", value):
            break
        ports.add(value)
    return count, ports


def _has_generated_feedback_clock(timing_text: str, constraints_path: Path | None) -> bool:
    """Require agreement between checked-in XDC and Vivado's routed clock report."""
    if constraints_path is None or not constraints_path.is_file():
        return False
    constraints = constraints_path.read_text(errors="replace")
    # Strip comments and Tcl line continuations before matching the exact intended
    # generated-clock relation. A different source, target, clock name, or edge
    # relationship must not be silently classified as this exception.
    constraints = re.sub(r"(?m)#.*$", "", constraints).replace("\\\n", " ")
    expected = re.compile(
        r"(?m)^\s*create_generated_clock\s+-name\s+tx_fb_clk\s+"
        r"-source\s+\[get_ports\s+rx_clk_in_p\]\s+-divide_by\s+1\s+"
        r"-invert\s+\[get_ports\s+tx_clk_out_p\]\s*$"
    )
    if len(expected.findall(constraints)) != 1:
        return False

    clock_summary = re.search(
        r"(?ms)^\| Clock Summary\s*\n.*?^\| Intra Clock Table", timing_text
    )
    if not clock_summary:
        return False
    lines = clock_summary.group(0).splitlines()
    parent_rows = [line for line in lines if re.match(r"^rx_clk\s+\{", line)]
    child_rows = [line for line in lines if re.match(r"^\s+tx_fb_clk\s+\{", line)]
    if len(parent_rows) != 1 or len(child_rows) != 1:
        return False

    parent = re.match(
        r"^rx_clk\s+\{([\d.]+)\s+([\d.]+)\}\s+([\d.]+)", parent_rows[0]
    )
    child = re.match(
        r"^\s+tx_fb_clk\s+\{([\d.]+)\s+([\d.]+)\}\s+([\d.]+)", child_rows[0]
    )
    if not parent or not child:
        return False
    p_rise, p_fall, p_period = map(float, parent.groups())
    c_rise, c_fall, c_period = map(float, child.groups())
    tolerance = 0.002  # Vivado XDC/report time values are quantized to 1 ps.
    return (
        abs(c_period - p_period) <= tolerance
        and abs(c_rise - (p_fall - p_rise)) <= tolerance
        and abs(c_fall - p_period) <= tolerance
    )


def check_output_delay_exceptions(
    timing_text: str, constraints_path: Path | None = None
) -> tuple[list[str], list[str]]:
    """Gate the only approved no-output-delay cases; return errors and notes."""
    errors: list[str] = []
    notes: list[str] = []
    section_result = _section(timing_text, "no_output_delay")
    if section_result is None:
        return ["timing report does not include a parseable check_timing result for no_output_delay"], notes
    count, section = section_result
    plain = _listed_ports(section, "with no output delay specified")
    clocked = _listed_ports(section, "with no output delay but with a timing clock defined on it or propagating through it")
    false_path = _listed_ports(section, r"with no output delay but user has a false path constraint")
    if plain is None or clocked is None or false_path is None:
        return ["could not parse all no_output_delay port categories; refusing undocumented exceptions"], notes

    plain_count, plain_ports = plain
    clocked_count, clocked_ports = clocked
    false_count, false_ports = false_path
    for label, declared, ports in (
        ("plain output", plain_count, plain_ports),
        ("clocked output", clocked_count, clocked_ports),
        ("false-path output", false_count, false_ports),
    ):
        if declared != len(ports):
            errors.append(
                f"no_output_delay {label} count does not match its listed ports: "
                f"count={declared}, listed={len(ports)}"
            )
    if count != plain_count + clocked_count + false_count:
        errors.append(
            f"no_output_delay count mismatch: check_timing={count}, listed={plain_count + clocked_count + false_count}"
        )
    if count == 0 and not errors:
        return errors, notes
    if plain_ports != EXPECTED_NO_OUTPUT_DELAY_CONTROLS:
        errors.append(
            "unreviewed outputs without output delay: "
            + (", ".join(sorted(plain_ports)) or "none")
            + "; expected only enable and txnrx"
        )
    if false_count or false_ports:
        errors.append("no_output_delay includes ports accepted only because of false-path constraints")
    if clocked_ports != {EXPECTED_CLOCK_OUTPUT}:
        errors.append(
            "unreviewed outputs with a timing clock but no output delay: "
            + (", ".join(sorted(clocked_ports)) or "none")
            + f"; expected only {EXPECTED_CLOCK_OUTPUT}"
        )
    elif not _has_generated_feedback_clock(timing_text, constraints_path):
        errors.append(
            f"{EXPECTED_CLOCK_OUTPUT} is not verified as the generated inverted {EXPECTED_FEEDBACK_CLOCK} from rx_clk_in_p"
        )
    elif not errors:
        notes.append(
            f"documented no-output-delay exceptions: enable and txnrx (non-data controls); "
            f"{EXPECTED_CLOCK_OUTPUT} (generated inverted {EXPECTED_FEEDBACK_CLOCK})"
        )
    return errors, notes


def check_timing(path: Path, constraints_path: Path | None = None) -> list[str]:
    text = path.read_text(errors="replace")
    errors: list[str] = []
    constraints_met = re.search(
        r"(?mi)^\s*(?:All user specified )?timing constraints are met\.$", text
    )
    if "Design Timing Summary" not in text or not constraints_met:
        errors.append("Vivado did not report that timing constraints are met")

    section_start = text.find("Design Timing Summary")
    summary = text[section_start:] if section_start >= 0 else ""
    header = TIMING_COLUMNS.search(summary)
    if not header:
        errors.append("could not parse the Design Timing Summary WNS/TNS/WHS/THS columns")
    else:
        tail = summary[header.end():]
        for line in tail.splitlines():
            values = NUMBERS.findall(line)
            # Expected 12 numeric cells: eight setup/hold values then pulse-width cells.
            if len(values) >= 12:
                try:
                    wns, tns = float(values[0]), float(values[1])
                    tns_failing = int(values[2])
                    whs, ths = float(values[4]), float(values[5])
                    ths_failing = int(values[6])
                except ValueError:
                    continue
                if wns < 0:
                    errors.append(f"routed worst setup slack is negative: {wns:.3f} ns")
                if whs < MINIMUM_HOLD_SLACK_NS:
                    errors.append(
                        f"routed worst hold slack is below the required {MINIMUM_HOLD_SLACK_NS:.3f} ns margin: {whs:.3f} ns"
                    )
                if abs(tns) > 1e-12 or tns_failing != 0:
                    errors.append(f"routed setup violations remain: TNS={tns:g} ns, endpoints={tns_failing}")
                if abs(ths) > 1e-12 or ths_failing != 0:
                    errors.append(f"routed hold violations remain: THS={ths:g} ns, endpoints={ths_failing}")
                break
        else:
            errors.append("could not parse the Design Timing Summary data row")

    # Do not silently accept partially/unconstrained I/O or unconstrained internal paths.
    checks = (
        "no_clock",
        "unconstrained_internal_endpoints",
        "no_input_delay",
        "partial_input_delay",
        "partial_output_delay",
    )
    for check in checks:
        match = re.search(rf"checking {re.escape(check)}\s*\((\d+)\)", text)
        if not match:
            errors.append(f"timing report does not include check_timing result for {check}")
        elif int(match.group(1)) != 0:
            errors.append(f"unreviewed/unconstrained timing paths: {check}={match.group(1)}")
    output_errors, _ = check_output_delay_exceptions(text, constraints_path)
    errors.extend(output_errors)
    return errors


def check_drc(path: Path) -> list[str]:
    text = path.read_text(errors="replace")
    if "Report DRC" not in text or "REPORT SUMMARY" not in text:
        return ["Vivado DRC report is missing its report summary"]
    errors: list[str] = []
    for line in text.splitlines():
        if not re.search(r"\|\s*(?:Critical Warning|Error)\s*\|", line, re.IGNORECASE):
            continue
        if re.search(r"\|\s*(?:Critical Warning|Error)\s*\|\s*[^|]+\|\s*(\d+)", line, re.IGNORECASE):
            count = int(re.search(r"\|\s*(?:Critical Warning|Error)\s*\|\s*[^|]+\|\s*(\d+)", line, re.IGNORECASE).group(1))
            if count:
                errors.append(f"critical DRC/error severity remains: {line.strip()}")
        elif re.search(r"\|\s*(?:Critical Warning|Error)\s*\|", line, re.IGNORECASE):
            errors.append(f"unparseable critical DRC/error row: {line.strip()}")
    return errors


def check_bus_skew(path: Path) -> list[str]:
    """Require a parseable, nonnegative result for every configured bus-skew constraint."""
    text = path.read_text(errors="replace")
    summaries = list(re.finditer(r"(?m)^1\. Bus Skew Report Summary\s*$", text))
    if "Bus Skew Report" not in text or len(summaries) < 2:
        return ["Vivado bus-skew report is missing its parseable summary"]
    summary_start = summaries[-1].start()
    following_sections = list(re.finditer(r"(?m)^2\. Bus Skew Report Per Constraint\s*$", text[summary_start:]))
    if not following_sections:
        return ["Vivado bus-skew report is missing its per-constraint section"]
    summary_end = summary_start + following_sections[0].start()
    summary = text[summary_start:summary_end]
    if not re.search(r"(?m)^Id\s+Position\s+From\s+To\s+Corner\s+Requirement\(ns\)\s+Actual\(ns\)\s+Slack\(ns\)", summary):
        return ["Vivado bus-skew report summary header is unrecognized"]
    rows = re.findall(
        r"(?m)^\s+(?:Slow|Fast|Typical)\s+([-+]?\d+(?:\.\d+)?)\s+"
        r"([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)\s*$",
        summary,
    )
    if not rows:
        return ["Vivado bus-skew report has no parseable constrained paths"]
    errors: list[str] = []
    for index, (requirement_text, actual_text, slack_text) in enumerate(rows, start=1):
        requirement, actual, slack = map(float, (requirement_text, actual_text, slack_text))
        if requirement <= 0 or actual < 0:
            errors.append(f"bus-skew row {index} has invalid requirement/actual values")
        if slack < 0:
            errors.append(f"bus-skew row {index} violates its constraint by {-slack:.3f} ns")
    return errors


def check_methodology(
    path: Path, constraints_path: Path | None = None
) -> tuple[list[str], list[str]]:
    """Fail on actionable methodology issues; return failures and explicit waivers.

    The methodology report is separate from report_drc and can contain
    TIMING-54 critical warnings while the default DRC report has no critical
    violations. Only individually justified rules in the allowlist below are
    accepted; unknown rules and unexpected severities fail closed.
    """
    text = path.read_text(errors="replace")
    if "Report Methodology" not in text or "REPORT SUMMARY" not in text:
        return ["Vivado methodology report is missing its report summary"], []

    rows = [METHODOLOGY_ROW.match(line.strip()) for line in text.splitlines()]
    parsed = [match for match in rows if match]
    if not parsed:
        return ["Vivado methodology report has no parseable rule rows"], []

    errors: list[str] = []
    notes: list[str] = []
    for match in parsed:
        rule, severity, description, raw_count = match.groups()
        count = int(raw_count)
        description = description.strip()
        if count == 0:
            continue
        if rule in NON_BLOCKING_METHODOLOGY_RULES:
            expected_description = {
                "DPIR-1": "asynchronous driver check",
                "XDCB-5": "runtime inefficient way to find pin objects",
            }[rule]
            if severity != "Warning" or description.lower() != expected_description:
                errors.append(
                    f"methodology allowlist mismatch for {rule}: "
                    f"severity={severity!r}, description={description!r}"
                )
            else:
                notes.append(
                    f"allowed {rule} ({count}): {NON_BLOCKING_METHODOLOGY_RULES[rule]}"
                )
            continue
        if rule in CONDITIONAL_METHODOLOGY_RULES:
            expected_description = "user clock constraint overwritten with the same name" if rule == "XDCC-4" else "user clock constraint overwritten on the same source"
            if severity != "Warning" or description.lower() != expected_description:
                errors.append(
                    f"methodology allowlist mismatch for {rule}: "
                    f"severity={severity!r}, description={description!r}"
                )
            elif not _verified_rx_clock_override(constraints_path):
                errors.append(
                    f"{rule} clock override is not verified against the documented "
                    "39.063 ns FRS rx_clk constraint"
                )
            else:
                notes.append(
                    f"allowed {rule} ({count}): documented FRS 39.063 ns rx_clk "
                    "profile intentionally replaces the inherited 250 MHz clock"
                )
            continue
        if severity in {"Critical Warning", "Error"}:
            errors.append(f"methodology {severity.lower()} {rule}: {count} finding(s)")
        elif severity in {"Warning", "Advisory"}:
            errors.append(f"actionable methodology {severity.lower()} {rule}: {count} finding(s)")
    return errors, notes


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--timing", required=True, type=Path)
    parser.add_argument("--drc", required=True, type=Path)
    parser.add_argument("--methodology", required=True, type=Path)
    parser.add_argument("--constraints", required=True, type=Path)
    parser.add_argument("--evidence-manifest", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-attempt", required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--test-mode", required=True, type=int)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--build-started-ns", required=True, type=int)
    parser.add_argument("--vendor-input-sha256", required=True)
    parser.add_argument("--adi-input-sha256", required=True)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--summary", required=True, type=Path)
    args = parser.parse_args()
    failures: list[str] = []
    manifest = None
    try:
        manifest = verify_manifest(
            args.evidence_manifest,
            run_id=args.run_id,
            run_attempt=args.run_attempt,
            source_sha=args.source_sha,
            test_mode=args.test_mode,
            profile=args.profile,
            build_started_ns=args.build_started_ns,
            vendor_input_sha256=args.vendor_input_sha256,
            adi_input_sha256=args.adi_input_sha256,
            timing=args.timing,
            drc=args.drc,
            methodology=args.methodology,
            constraints=args.constraints,
            checkpoint=args.checkpoint,
        )
    except (EvidenceError, OSError) as exc:
        failures.append(f"route evidence rejected: {exc}")

    # Parse reports only after proving they and the final checkpoint are the
    # exact files captured by this run's manifest. Never gate one route and
    # accidentally bitgen from a newer or otherwise mismatched checkpoint.
    if manifest is not None:
        for label, path in (
            ("timing", args.timing),
            ("DRC", args.drc),
            ("methodology", args.methodology),
        ):
            if not path.is_file() or path.stat().st_size == 0:
                failures.append(f"required {label} report missing or empty: {path}")
        if not failures:
            failures.extend(check_timing(args.timing, args.constraints))
            failures.extend(check_drc(args.drc))
        bus_skew = args.evidence_manifest.parent / manifest["artifacts"]["bus_skew"]["path"]
        if not bus_skew.is_file() or bus_skew.stat().st_size == 0:
            failures.append(f"required bus-skew report missing or empty: {bus_skew}")
        else:
            failures.extend(check_bus_skew(bus_skew))
    methodology_notes: list[str] = []
    if manifest is not None and args.methodology.is_file():
        method_errors, methodology_notes = check_methodology(
            args.methodology, args.constraints
        )
        failures.extend(method_errors)
    timing_notes: list[str] = []
    if manifest is not None and args.timing.is_file():
        _, timing_notes = check_output_delay_exceptions(
            args.timing.read_text(errors="replace"), args.constraints
        )

    args.summary.parent.mkdir(parents=True, exist_ok=True)
    lines = ["FRS routed build acceptance gate", "", "PASS" if not failures else "FAIL"]
    if manifest is not None:
        lines.append(
            f"- Evidence: run {manifest['run_id']}.{manifest['run_attempt']} "
            f"source {manifest['source_sha']} profile {manifest['profile']}"
        )
    lines.extend(f"- {failure}" for failure in failures)
    lines.extend(f"- {note}" for note in timing_notes)
    lines.extend(f"- {note}" for note in methodology_notes)
    args.summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
