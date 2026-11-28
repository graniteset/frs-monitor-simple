import tempfile
import threading
import time
import unittest
from pathlib import Path

from analysis_poc.core import (
    AnalysisResult,
    FusionState,
    IdentityLinker,
    ModalityEvidence,
    TransmissionEvent,
)
from analysis_poc.store import AnalysisResultStore
from analysis_poc.worker import BoundedAnalysisWorker


def evidence(cluster, confidence=0.95):
    return ModalityEvidence(cluster_id=cluster, confidence=confidence,
                            model="fixture-v1")


def event(name):
    return TransmissionEvent(name, 3, 462_612_500, 1.0, 2.0, None)


class ContractAndFusionTests(unittest.TestCase):
    def test_event_rejects_bad_channel_and_time(self):
        with self.assertRaises(ValueError):
            TransmissionEvent("x", 23, 462_612_500, 1.0, 2.0, None)
        with self.assertRaises(ValueError):
            TransmissionEvent("x", 3, 462_612_500, 2.0, 1.0, None)

    def test_anonymous_radio_and_voice_pair_becomes_corroborated(self):
        linker = IdentityLinker(minimum_repeated_pairs=3)
        results = [linker.observe(f"event-{n}", evidence("voice_01"),
                                  evidence("radio_01")) for n in range(3)]
        self.assertEqual([r.fusion for r in results], [
            FusionState.PROVISIONAL,
            FusionState.PROVISIONAL,
            FusionState.CORROBORATED,
        ])
        self.assertEqual(results[0].operator_cluster, None)
        self.assertEqual(results[2].operator_cluster, "operator_001")

    def test_shared_radio_or_voice_is_reported_as_conflict(self):
        linker = IdentityLinker(minimum_repeated_pairs=2)
        linker.observe("1", evidence("voice_01"), evidence("radio_01"))
        result = linker.observe("2", evidence("voice_02"), evidence("radio_01"))
        self.assertEqual(result.fusion, FusionState.CONFLICT)
        self.assertIsNone(result.operator_cluster)

        result = linker.observe("3", evidence("voice_01"), evidence("radio_02"))
        self.assertEqual(result.fusion, FusionState.CONFLICT)

    def test_only_one_good_modality_is_provisional(self):
        linker = IdentityLinker()
        result = linker.observe("x", evidence("voice_01"), ModalityEvidence())
        self.assertEqual(result.fusion, FusionState.PROVISIONAL)
        self.assertIsNone(result.operator_cluster)


class WorkerTests(unittest.TestCase):
    def test_worker_persists_result_and_is_bounded(self):
        entered = threading.Event()
        release = threading.Event()

        def analyze(item):
            if item.event_id == "first":
                entered.set()
                release.wait(2)
            return AnalysisResult(item.event_id, ModalityEvidence(),
                                  ModalityEvidence(), FusionState.UNKNOWN)

        with tempfile.TemporaryDirectory() as directory:
            store = AnalysisResultStore(Path(directory) / "analysis.sqlite3")
            worker = BoundedAnalysisWorker(analyze, store, max_pending=1)
            worker.start()
            try:
                self.assertTrue(worker.submit(event("first")))
                self.assertTrue(entered.wait(1))
                self.assertTrue(worker.submit(event("second")))
                start = time.monotonic()
                self.assertFalse(worker.submit(event("third")))
                self.assertLess(time.monotonic() - start, 0.1)
                self.assertEqual(worker.stats()["rejected"], 1)
            finally:
                release.set()
                self.assertTrue(worker.stop(drain=True))
                store.close()

            store = AnalysisResultStore(Path(directory) / "analysis.sqlite3")
            self.assertEqual(store.get("second")["status"], "complete")
            self.assertEqual(store.get("third"), None)
            store.close()

    def test_worker_records_failure_without_stopping(self):
        def analyze(item):
            if item.event_id == "bad":
                raise RuntimeError("fixture failure")
            return AnalysisResult(item.event_id, ModalityEvidence(),
                                  ModalityEvidence(), FusionState.UNKNOWN)

        with tempfile.TemporaryDirectory() as directory:
            store = AnalysisResultStore(Path(directory) / "analysis.sqlite3")
            worker = BoundedAnalysisWorker(analyze, store)
            worker.start()
            self.assertTrue(worker.submit(event("bad")))
            self.assertTrue(worker.submit(event("good")))
            self.assertTrue(worker.stop(drain=True))
            self.assertEqual(store.get("bad")["status"], "failed")
            self.assertEqual(store.get("good")["status"], "complete")
            self.assertEqual(worker.stats()["failed"], 1)
            store.close()


if __name__ == "__main__":
    unittest.main()
