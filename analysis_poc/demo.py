"""Demonstrate the event/fusion path with fixture labels, not ML predictions."""

import json
import tempfile
from pathlib import Path

from analysis_poc.core import (
    IdentityLinker,
    ModalityEvidence,
    TransmissionEvent,
)
from analysis_poc.store import AnalysisResultStore
from analysis_poc.worker import BoundedAnalysisWorker


def main() -> None:
    linker = IdentityLinker()
    examples = (
        ("tx-001", "voice_cluster_A", "radio_cluster_1"),
        ("tx-002", "voice_cluster_A", "radio_cluster_1"),
        ("tx-003", "voice_cluster_A", "radio_cluster_1"),
        # Deliberate conflict fixture: same radio cluster, different voice.
        ("tx-004", "voice_cluster_B", "radio_cluster_1"),
    )

    def analyze(event):
        _event_id, voice_id, radio_id = next(
            sample for sample in examples if sample[0] == event.event_id)
        return linker.observe(
            event.event_id,
            ModalityEvidence(voice_id, 0.95, "fixture-voice", "synthetic label"),
            ModalityEvidence(radio_id, 0.95, "fixture-radio", "synthetic label"),
        )

    with tempfile.TemporaryDirectory(prefix="frs-analysis-demo-") as directory:
        store = AnalysisResultStore(Path(directory) / "analysis.sqlite3")
        worker = BoundedAnalysisWorker(analyze, store, max_pending=8)
        worker.start()
        try:
            for event_id, _voice, _radio in examples:
                if not worker.submit(TransmissionEvent(
                    event_id, 3, 462_612_500, 1.0, 2.0, None,
                    session_id="synthetic-demo",
                )):
                    raise RuntimeError("demo queue unexpectedly full")
            worker.join()
            for saved in store.list():
                print(json.dumps(saved["result"], sort_keys=True))
        finally:
            worker.stop(drain=True)
            store.close()


if __name__ == "__main__":
    main()
