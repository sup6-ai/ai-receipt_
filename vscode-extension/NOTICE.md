AI Receipt v3: routing score implementation adapted from RouteLLM BERTRouter (LMSYS), Apache-2.0.
Upstream: https://github.com/lm-sys/RouteLLM/blob/main/routellm/routers/routers.py
Checkpoint: https://huggingface.co/routellm/bert_gpt4_augmented (86237e3df400762178ea98379477b8296e66d5e4), Apache-2.0.
Changes: server-side lifecycle, no provider API, safetensors-only offline loading, bounded concurrency, skip truncation, three-tier external policy.
Existing TraceRoost attribution is retained in TRACE_ROOST_LICENSE.txt.
