# PR 1 · Local MOSS MLX ASR Proof of Concept

This experiment tested whether MOSS-Transcribe-Diarize 0.9B on an Apple M1 Pro with 16 GiB of memory could transcribe real Chinese conversations with multiple speakers and output JSON containing the text, anonymous speaker labels, and timestamps in seconds.

The experiment selected MOSS 0.9B on MLX as the local ASR backend for PR 2. All four real meeting samples completed, including a 27-minute, 28-second recording. Acceptance criteria for accuracy and duration require benchmarks on authorized recordings from the target workflow. Those benchmarks should cover frequent interruptions, brief utterances, and processing time at the target recording length.

## Environment

- Apple M1 Pro with 16 GiB of memory, macOS 26.6.2, Python 3.13.11, and MLX 0.33.0.
- The MLX port was pinned to commit `d254631`. The checkpoint quantizes the text decoder to 8 bits. The SHA-256 of `model.safetensors` is `a7ed3c83a357347472ea35f7266c916c15a59b6700c5f4e861db532743fe7c86`. [MLX port source](https://github.com/vanch007/mlx-MOSS-Transcribe-Diarize/tree/d2546316f76e93947e8d99a17fb88652f8ad6ab2) · [8-bit checkpoint](https://huggingface.co/vanch007/mlx-MOSS-Transcribe-Diarize-8bit/tree/7210aef739be6b9e068fba9b1d60369ec053655b)
- The upstream shared module imports PyTorch at startup, so the lockfile includes it. Inference uses MLX and Metal.
- The experiment used the upstream Chinese transcription prompt, greedy decoding, full WAV inputs, and the original segment parser. The smoke test and two short samples allowed up to 2,048 output tokens. The 8-minute and 27-minute samples allowed 8,192 and 32,768 tokens, respectively.

## Reproduce the experiment

Run the following commands from the repository root. The initial checkpoint download is about 1.26 GB. Audio and generated files are stored in the Git-ignored `.local/` directory.

```sh
experiment_dir=experiments/moss-mlx
uv --native-tls sync --project "$experiment_dir" --locked --python 3.13
uv run --project "$experiment_dir" --locked hf download vanch007/mlx-MOSS-Transcribe-Diarize-8bit \
  --revision 7210aef739be6b9e068fba9b1d60369ec053655b \
  --local-dir .local/models/moss-8bit
uv run --project "$experiment_dir" --locked python "$experiment_dir/make_smoke.py" --out-dir .local/smoke
HF_HUB_OFFLINE=1 uv run --project "$experiment_dir" --locked python "$experiment_dir/run.py" .local/smoke/smoke.wav \
  --model .local/models/moss-8bit --out-dir .local/runs/smoke-8bit
uv run --project "$experiment_dir" --locked python "$experiment_dir/score.py" \
  .local/smoke/smoke.reference.json .local/runs/smoke-8bit/segments.json \
  --output .local/runs/smoke-8bit/score.json
uv run --project "$experiment_dir" --locked python -m unittest discover -s "$experiment_dir"
```

Inference writes `raw_transcript.txt`, `segments.json`, and `run.json`. Use a new output directory for each inference run. The synthetic sample uses built-in macOS voices. Voice versions can change the waveform and reference timestamps across machines.

### Real recordings

The real samples come from the AISHELL-4 test set, which Beijing Shell Shell Technology Co., Ltd. released under CC BY-SA 4.0. The experiment uses the FLAC and TextGrid files from a pinned snapshot of the publisher's mirror. Preprocessing extracts microphone channel 0 as 16 kHz mono PCM, keeps complete word-bearing intervals, removes angle-bracket tags, and shifts annotations to start relative to the clip. Overlap percentages use time containing speech as the denominator. [AISHELL-4 dataset](https://openslr.org/111/) · [Pinned test set](https://huggingface.co/datasets/AISHELL/AISHELL-4/tree/aada72727856313b19d4a030383c426364931dbf/test)

| Sample | Meeting ID | Start (s) | End (s) | Reference speakers | Overlap |
| --- | --- | ---: | ---: | ---: | ---: |
| Short, orderly turn-taking | `S_R004S03C01` | 0 | 72.32773 | 5 | 0% |
| Short, frequent overlapping speech | `M_R003S04C01` | 136.32397 | 172.8505312434858 | 3 | 21.0% |
| 8-minute sample | `L_R003S01C02` | 0 | 481.62182 | 6 | 2.9% |
| 27-minute stress test | `S_R003S04C01` | 0 | 1648.10609 | 5 | 13.2% |

The following commands reproduce the first real sample. For the others, replace the meeting ID, clip interval, and output paths. Add `--max-tokens 8192` for the 8-minute recording and `--max-tokens 32768` for the 27-minute recording.

```sh
mkdir -p .local/samples/source
experiment_dir=experiments/moss-mlx
meeting_id=S_R004S03C01
dataset_url=https://huggingface.co/datasets/AISHELL/AISHELL-4/resolve/aada72727856313b19d4a030383c426364931dbf/test
curl -fLsS "$dataset_url/TextGrid/$meeting_id.TextGrid" \
  -o ".local/samples/source/$meeting_id.TextGrid"
curl -fLsS "$dataset_url/wav/$meeting_id.flac" \
  -o ".local/samples/source/$meeting_id.flac"
uv run --project "$experiment_dir" --locked python "$experiment_dir/prepare_aishell4.py" \
  ".local/samples/source/$meeting_id.flac" ".local/samples/source/$meeting_id.TextGrid" \
  .local/samples/aishell4_clear --start 0 --end 72.32773
HF_HUB_OFFLINE=1 uv run --project "$experiment_dir" --locked python "$experiment_dir/run.py" .local/samples/aishell4_clear.wav \
  --model .local/models/moss-8bit --out-dir .local/runs/aishell4_clear-8bit
uv run --project "$experiment_dir" --locked python "$experiment_dir/score.py" \
  .local/samples/aishell4_clear.json .local/runs/aishell4_clear-8bit/segments.json \
  --output .local/runs/aishell4_clear-8bit/score.json
```

## Benchmark results

| Sample | Duration | CER | cpCER | DER | Speakers (reference → output) | Inference time | RTF | Peak RSS | Peak MLX |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Synthetic smoke test | 44.06 s | 0.59% | 0.59% | 3.09% | 3 → 3 | 5.52 s | 0.125 | 1.78 GiB | 1.96 GiB |
| Orderly turn-taking | 72.33 s | 6.52% | 6.52% | 8.18% | 5 → 5 | 4.47 s | 0.062 | 1.78 GiB | 2.09 GiB |
| Frequent overlapping speech | 36.53 s | 29.53% | 25.91% | 17.22% | 3 → 3 | 3.46 s | 0.095 | 1.77 GiB | 1.96 GiB |
| 8-minute sample | 481.62 s | 12.50% | 9.97% | 7.91% | 6 → 7 | 37.95 s | 0.079 | 2.17 GiB | 2.57 GiB |
| 27-minute stress test | 1,648.11 s | 15.34% | 11.96% | 10.59% | 5 → 5 | 434.24 s | 0.263 | 3.30 GiB | 5.45 GiB |

- Character error rate (CER) concatenates all segments in start-time order before scoring. Concatenated minimum-permutation CER (cpCER) joins segments by speaker, then finds the speaker pairing that minimizes total edit distance. Both apply NFKC normalization, normalize case, and remove punctuation and whitespace. The order of overlapping segments across speakers can affect CER.
- Diarization error rate (DER) finds the optimal speaker mapping across the recording and counts missed speech, false alarms, and speaker confusion. Scoring includes overlapping speech and uses a zero-second collar.
- Inference time starts after the model loads and includes audio processing and generation. Real-time factor (RTF) is inference time divided by audio duration. Peak process RSS and peak MLX allocator usage measure different aspects of memory use and are reported in GiB. Each sample ran once.

### Observations

- The overlapping-speech sample scored 29.53% CER and 25.91% cpCER. False alarms and missed speech accounted for most diarization error time. The 8-minute recording had six reference speakers and produced seven labels, three of which covered less than one second each.
- The longest sample covered the end of the recording and generated 13,915 tokens. The final segment ended about 4 ms past the audio duration. The benchmark retained the raw timestamp and called for validating timestamps against the audio duration in the inference API. All samples completed within their output limits.
- The 27-minute recording had an RTF of 0.263, up from 0.079 on the 8-minute recording. Use recordings near the target length when estimating processing time. These results cover four public recordings and a single 8-bit checkpoint. The MOSS public evaluation also uses AISHELL-4. [MOSS public evaluation](https://github.com/OpenMOSS/MOSS-Transcribe-Diarize/tree/79c675f0670cc2f824bcbcdd98263704f40f1f7e#evaluation)
