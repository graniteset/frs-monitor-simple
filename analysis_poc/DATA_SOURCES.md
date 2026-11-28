# Desktop FRS analytics POC: data-source findings

Research checked 2026-10-03. For the current desktop pilot, only the official
LibriSpeech `dev-clean` and `test-clean` subsets were downloaded, into
`/tmp/frs-analysis-data` (outside Git); official MD5 checksums were verified.
Model weights were also fetched into that temporary directory for local
benchmarking. No audio, transcripts, weights, or per-clip outputs are checked
into this repository.

## Short recommendation

Use public speech corpora for initial ASR/audio-pipeline and cautious anonymous voice-clustering experiments; use existing synthetic IQ only for plumbing. I found no public dataset that is a close substitute for labeled raw-IQ captures of ordinary FRS handheld NBFM transmissions with key-up transients. For meaningful FRS RF-fingerprint results, plan a small controlled capture set from consenting radio operators and actual radios. Do not treat success on Wi-Fi, LoRa, UAV, or RSS/localization datasets as validation for FRS.

## Candidate sources

| Source | What it offers | Useful for this POC | Important limits / handling |
|---|---|---|---|
| [Mozilla Common Voice Spontaneous Speech 5.0 — English](https://mozilladatacollective.com/datasets/cmu5nqn1h00vwmi07b4dbk085) | 18.6 hours / 5,898 clips from 642 speakers; 8.39 hours are validated. Free-form answers to prompts include fillers, repairs, and less scripted wording. | ASR evaluation on its validated train/dev/test partitions; transform a held-out subset through the synthetic NFM path and score against validated transcripts. | This is prompted single-speaker response speech, not radio dialogue. The exact downloaded README forbids determining identities but explicitly allows voice-verification tasks. Current Common Voice POC uses it for ASR only; TidyVoiceX2_ASV is the separate verification benchmark. Do not resolve labels to people or re-host the archive. |
| [TidyVoiceX2_ASV](https://mozilladatacollective.com/datasets/cmkv32i5e02tumg07j79d3c35) | Mozilla Common Voice-derived corpus curated specifically for cross-lingual speaker verification. 287.67 hours, 2,183 speakers overall; English has 1,560 speakers / 49,995 utterances. Includes pseudonymous speaker IDs and official verification trials. | Candidate for a strictly within-dataset, same/different **verification** benchmark (not identifying or naming anyone), subject to the dataset's verification-only restriction. Use a per-run keyed hash for labels, volatile embeddings, and aggregate-only results. | Read speech, not natural FRS conversation. Dataset is 23 GB and verification is explicitly the only permitted task; speaker identification or identity recovery is prohibited. Do not combine it with Common Voice spontaneous ASR, LibriSpeech, external enrollment, or outside identity data. |
| [Fisher English Training Part 2](https://catalog.ldc.upenn.edu/LDC2005S13) | 975 hours of topic-prompted conversational telephone speech, 8-kHz μ-law, with separate transcript release. Two people converse on assigned topics. | Strong conversational-language ASR comparison and narrowband audio reference if a non-member LDC license/access is acceptable. | LDC access agreement and fee may apply; conversational telephone speech is not radio and the corpus was designed for ASR, not FRS talk groups. Avoid any attempt to identify participants; inspect the exact license and transcript metadata before use. |
| [Switchboard-1 Release 2](https://catalog.ldc.upenn.edu/LDC97S62) | About 260 hours of casual, topic-based two-sided telephone conversation from 543 speakers, 8-kHz μ-law. The LDC catalog lists speech recognition and speaker identification applications. | A closer conversational benchmark than read audiobooks; perhaps useful for language/ASR evaluation if its controlled-access terms fit. | LDC agreement/access costs apply. It is telephone audio, not radio; use only opaque within-corpus labels if separately approved, and never map them to real people. |
| [LibriSpeech (OpenSLR SLR12)](https://www.openslr.org/12) | Approximately 1,000 hours of 16-kHz read English audiobook speech, carefully segmented/aligned; CC BY 4.0. | Small subsets for ASR reference transcripts, resampling/filtering tests, and controllable FRS-like audio degradation. | Read audiobooks are out-of-domain: not short push-to-talk speech, radio-channel audio, or a basis for claims about FRS recognition accuracy or voice-cluster quality. Attribute per CC BY 4.0. |
| [ORACLE RF fingerprint dataset](https://genesys-lab.org/oracle) | Raw over-the-air IQ from 16 USRP X310 radios transmitting IEEE 802.11a Wi-Fi at 2.45 GHz, recorded by a USRP B210 receiver; includes distance/run variation and metadata. A second dataset is equalized/cabled IQ-symbol data. | Test SigMF/IQ ingestion and basic device-classification feature code against a well-described labeled RF dataset. | Not FRS, NBFM, handheld walkie-talkies, or speech/key-up behavior. Its results cannot validate FRS radio fingerprinting. Note the page warns binary samples are complex128 despite metadata specifying complex64. Inspect dataset terms before any use. |
| [LoRa RF fingerprint dataset paper/data pointer](https://arxiv.org/abs/2201.02213) | Describes 25 LoRa IoT transmitters with IQ captures and variation in environment, distance, and receiver. | Another non-FRS source for testing generic RF capture parsing or experimental feature extraction. | Different modulation, protocol, transmitters, and burst structure; only an engineering smoke test, not evidence of FRS transfer. Verify the linked repository/data license and format before use. |
| [WIDEFT on Zenodo](https://zenodo.org/records/4116383) | 2.1-GB corpus of bursts from Bluetooth, Wi-Fi, and other wireless devices, released for device-fingerprint research. | Potential additional IQ/burst-format test material after inspecting its manifest and license. | Broad and heterogeneous; it is not an FRS dataset. Avoid downloading the full 2.1 GB unless a specific subset demonstrably helps. |
| [EchoLink FAQ](https://secure.echolink.org/faq.htm) | Amateur-radio voice QSOs connected over the Internet; can be accessed using a radio gateway or directly from a computer. | At most, study conversational turn-taking or inspect audio codecs/voice-activity patterns if an appropriately sourced recording is available. | EchoLink is VoIP / a gateway system, not a public corpus of raw handheld IQ. When RF passes through a repeater/link, the receiving RF may be from that infrastructure transmitter, not the original operator's handheld. Do not use it for FRS key-up fingerprint evaluation. |
| [WebSDR FAQ](https://websdr.org/faq.html) | Public browser access to remote SDR stations; clients generally receive demodulated audio, and the FAQ describes feeding page audio to another decoder. | Possible informal listening to understand real-world signal/traffic variability, subject to station terms and local rules. | Not a dependable labeled corpus or raw-IQ download interface. Audio alone loses transmitter hardware details needed for RF fingerprinting. Station tuning/band coverage may not include FRS; public reception is not permission to redistribute recordings. |
| [FRS/GMRS walkie-talkie RSS localization dataset card](https://huggingface.co/datasets/mumtahin-uofu/test-wireless-device-localization-dataset) | Describes Baofeng BF-F8HP signals at 462.7 MHz and receiver RSS measurements derived from IQ, for multi-receiver localization. | Could provide context for received-power / propagation variability if the actual files and usage terms are verified. | This is an RSS/localization data product, not a labeled per-radio fingerprint corpus or labeled voice set; the card currently reports an empty dataset repository. Do not rely on it without locating and validating the actual files. |

## Identity-linkage and retention boundary

The downloaded Common Voice Spontaneous Speech README forbids attempting to determine speaker identities and explicitly allows voice-verification tasks. This POC assigns that corpus to ASR experiments and uses TidyVoiceX2_ASV as the separate, purpose-built verification set. For TidyVoice, score only its supplied within-dataset verification trials, do not produce a roster or cross-dataset links, and do not compare to real names or outside enrollment data. Before any run, re-check the exact release terms.

For every permitted fingerprint test, derive a per-run HMAC pseudonym from the dataset's opaque speaker label using a secret key that is never saved with results. Keep waveform and fingerprint vectors in memory only; delete them at the end of the run. Retain only aggregate metrics, model/transform configuration, and a coarse trial count. Do not save pair-level scores, per-speaker metrics, pseudonyms, keys, utterance paths, or audio. This limits retained linkage, but does not make source speech intrinsically anonymous; no claim of guaranteed de-identification should be made.

## Data needed for a meaningful FRS validation

For each consented test transmission, capture the same event's (1) raw IQ including a pre-key-up noise window, key-up onset and steady transmission, (2) demodulated 12.5-kHz audio, and (3) labels for radio unit, consenting speaker's random pseudonym, session, channel/frequency, receiver gain, and approximate distance/conditions. Have each speaker use their usual radio repeatedly across sessions, with a few controlled radio swaps to test disagreement handling. Split evaluation by session/day, not random clips. Preserve speech/audio and identity mappings locally, separate from public CI. Synthetic IQ can verify event capture, queue, and UI paths, but not real transmitter or human voice variability.

## Minimal reproducible NFM-voice benchmark recommendation

For a bounded first benchmark, use the official [LibriSpeech `dev-clean`](https://www.openslr.org/resources/12/dev-clean.tar.gz) and [`test-clean`](https://www.openslr.org/resources/12/test-clean.tar.gz) archives from OpenSLR SLR12. The official listing identifies CC BY 4.0, read English speech at 16 kHz, transcripts, and archive sizes of 337 MB and 346 MB respectively (683 MB total compressed). No account or click-through dataset agreement is listed; still preserve attribution and the license link in any report or redistributed derived artifact. Check the exact dataset page at use time.

The archive paths encode stable corpus speaker and chapter IDs (`speaker/chapter/utterance.flac`) and chapter transcript files. The canonical partitions are speaker-disjoint; keep `dev-clean` exclusively for development/threshold selection and `test-clean` exclusively for final evaluation, and assert the speaker-ID sets do not overlap before running. Within each partition, generate same-speaker trials from distinct chapters and duration-match different-speaker trials. For speaker matching, report performance by duration (for example, 2–3 s, 3–5 s, >5 s) and include an unknown/reject threshold. For ASR, use transcript references from the matching subset and do not tune on test transcripts. `test-clean` alone (346 MB) can smoke-test the pipeline, but is insufficient for independent threshold calibration plus final testing.

Example download/verify/extract commands (already run for the temporary pilot
copy; shown here for independent reproduction):

```sh
mkdir -p "$HOME/Datasets/frs-librispeech-poc"
cd "$HOME/Datasets/frs-librispeech-poc"
curl -fL https://www.openslr.org/resources/12/dev-clean.tar.gz -o dev-clean.tar.gz
curl -fL https://www.openslr.org/resources/12/test-clean.tar.gz -o test-clean.tar.gz
curl -fL https://www.openslr.org/resources/12/md5sum.txt -o md5sum.txt
grep -E '^(42e2234ba48799c1f50f24a7926300a1  dev-clean.tar.gz|32fa31d27d2e1cad72775fee3f4849a9  test-clean.tar.gz)$' md5sum.txt | md5sum -c -
tar -xzf dev-clean.tar.gz
tar -xzf test-clean.tar.gz
```

The archive download is bounded to 683 MB; extraction requires additional free disk space. Apply a proper low-pass/band-pass + anti-alias resampler from 16 kHz to 12.5 kHz (not sample dropping), then a documented narrowband voice conditioning chain. Compare clean and processed versions on the *same* utterances. This measures robustness to a controlled NFM-like bandwidth/resampling transform—not actual handheld microphone, FM modulation/demodulation, RF multipath, squelch clipping, or FRS conversational behavior. LibriSpeech reads audiobooks and does not provide radio IDs; it cannot validate RF-to-operator fusion. Use a separate consenting capture set for that.

## Sources

- Mozilla Common Voice terms and current dataset catalog: https://commonvoice.mozilla.org/terms ; https://commonvoice.mozilla.org/datasets
- Mozilla Common Voice Spontaneous Speech 5.0 — English datasheet: https://mozilladatacollective.com/datasets/cmu5nqn1h00vwmi07b4dbk085
- TidyVoiceX2_ASV datasheet and verification-only restrictions: https://mozilladatacollective.com/datasets/cmkv32i5e02tumg07j79d3c35
- Fisher English Training Part 2 (LDC2005S13): https://catalog.ldc.upenn.edu/LDC2005S13
- Switchboard-1 Release 2 (LDC97S62): https://catalog.ldc.upenn.edu/LDC97S62
- Mozilla Data Collective sample datasheet (the exact release's datasheet should be checked again before download): https://datacollective.mozillafoundation.org/datasets/cmj8u3pec00flnxxbntvfb4as
- Zhang et al., *Quantifying and Reducing Speaker Heterogeneity within the Common Voice Corpus for Phonetic Analysis*: https://arxiv.org/abs/2506.00733
- OpenSLR LibriSpeech SLR12: https://www.openslr.org/12
- GENESYS ORACLE dataset: https://genesys-lab.org/oracle
- LoRa RF dataset description: https://arxiv.org/abs/2201.02213
- WIDEFT Zenodo record: https://zenodo.org/records/4116383
- EchoLink FAQ: https://secure.echolink.org/faq.htm
- WebSDR FAQ: https://websdr.org/faq.html
- Walkie-talkie RSS/localization dataset card: https://huggingface.co/datasets/mumtahin-uofu/test-wireless-device-localization-dataset
- LibriSpeech official subset files and checksums: https://www.openslr.org/resources/12/dev-clean.tar.gz ; https://www.openslr.org/resources/12/test-clean.tar.gz ; https://www.openslr.org/resources/12/md5sum.txt
