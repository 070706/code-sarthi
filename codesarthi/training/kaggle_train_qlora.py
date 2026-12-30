"""Decoupled QLoRA fine-tuning runner for Kaggle FREE GPU notebooks (T4 / T4 x2, 16 GB VRAM).

This script is intentionally decoupled from the CodeSarthi web application so the app never
requires paid GPU services, cloud training subscriptions, or a permanent vLLM server.

Supported Kaggle accelerator settings:
  - Accelerator: GPU T4 x2 (16 GB VRAM per card) or GPU T4
  - Internet: ON (required to download Qwen/Qwen2.5-Coder-7B-Instruct and optional pip packages)
  - Quota note: Kaggle free tier provides ~30 GPU hrs/week (phone-verified account, 12 hr max session).

Multi-GPU note for Kaggle T4 x2:
  - Standard single-process execution defaults to a single T4 (`CUDA_VISIBLE_DEVICES=0`) to avoid
    PyTorch DataParallel crashes with 4-bit bitsandbytes weights and `device_map="auto"` tensor
    placement mismatches.
  - To train across both T4 GPUs with DDP instead, launch with:
      torchrun --nproc_per_node=2 training/kaggle_train_qlora.py --use-ddp ...

Optional private Hugging Face storage (never required):
  - Store `HF_TOKEN` in Kaggle Secrets (or env var) and pass `--hf-repo <user>/<repo>`.
  - Uploads only the final LoRA adapter + tokenizer directory (`final_adapter/`), never large
    intermediate `checkpoint-*` folders.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import os
import re
import shutil
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

DEFAULT_BASE_MODEL = "Qwen/Qwen2.5-Coder-7B-Instruct"
DEFAULT_OUTPUT_DIR = "/kaggle/working/codesarthi-qlora"
EXPECTED_JSON_FIELDS = {"file", "line", "issue", "reason", "severity", "confidence", "evidence"}
VALID_ROLES = {"system", "user", "assistant"}


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _hash_text(text: str) -> str:
    return hashlib.sha256(_normalize_text(text).encode("utf-8")).hexdigest()


def _extract_group_key(record: dict[str, Any]) -> str:
    """Derive a leak-resistant group key so identical diffs/files stay in the same split."""
    messages = record.get("messages") or []
    user_text = next((str(m.get("content", "")) for m in messages if m.get("role") == "user"), "")
    if user_text:
        return f"user:{_hash_text(user_text[:2000])}"
    meta = record.get("metadata") or {}
    if meta.get("file"):
        return f"file:{_normalize_text(str(meta['file']))}"
    return f"raw:{_hash_text(json.dumps(record, sort_keys=True, ensure_ascii=False))}"


def _extract_prompt_hash(record: dict[str, Any]) -> str:
    messages = record.get("messages") or []
    user_text = next((str(m.get("content", "")) for m in messages if m.get("role") == "user"), "")
    return _hash_text(user_text)


def _extract_assistant_text(record: dict[str, Any]) -> str:
    messages = record.get("messages") or []
    return next((str(m.get("content", "")).strip() for m in messages if m.get("role") == "assistant"), "")


def _is_valid_json_findings(assistant_text: str) -> bool:
    try:
        parsed = json.loads(assistant_text)
    except json.JSONDecodeError:
        return False
    if not isinstance(parsed, list):
        return False
    for item in parsed:
        if not isinstance(item, dict):
            return False
        if not EXPECTED_JSON_FIELDS.issubset(item.keys()):
            return False
    return True


def load_and_validate_jsonl(
    path: str | Path,
    require_valid_json_output: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Load chat-format JSONL records and reject malformed rows before GPU allocation."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Dataset file not found: {p}")

    records: list[dict[str, Any]] = []
    stats = {
        "total_lines": 0,
        "kept": 0,
        "invalid_json_line": 0,
        "missing_messages": 0,
        "invalid_role_or_empty": 0,
        "invalid_assistant_schema": 0,
        "exact_duplicates_removed": 0,
    }
    seen_full_hashes: set[str] = set()

    with p.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            stats["total_lines"] += 1
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                stats["invalid_json_line"] += 1
                continue

            messages = obj.get("messages") if isinstance(obj, dict) else None
            if not isinstance(messages, list) or len(messages) < 2:
                stats["missing_messages"] += 1
                continue

            bad_msg = False
            roles_seen: set[str] = set()
            for msg in messages:
                if not isinstance(msg, dict):
                    bad_msg = True
                    break
                role = str(msg.get("role", "")).strip()
                content = str(msg.get("content", "")).strip()
                if role not in VALID_ROLES or not content:
                    bad_msg = True
                    break
                roles_seen.add(role)

            if bad_msg or "user" not in roles_seen or "assistant" not in roles_seen:
                stats["invalid_role_or_empty"] += 1
                continue

            if require_valid_json_output and not _is_valid_json_findings(_extract_assistant_text(obj)):
                stats["invalid_assistant_schema"] += 1
                continue

            full_hash = _hash_text(json.dumps(messages, sort_keys=True, ensure_ascii=False))
            if full_hash in seen_full_hashes:
                stats["exact_duplicates_removed"] += 1
                continue
            seen_full_hashes.add(full_hash)

            records.append({"messages": messages, "metadata": obj.get("metadata") or {}})
            stats["kept"] += 1

    return records, stats


def build_train_eval_splits(
    train_records: list[dict[str, Any]],
    eval_records: list[dict[str, Any]] | None,
    val_ratio: float = 0.1,
    seed: int = 42,
    drop_overlap: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Build leak-free train and validation splits with explicit overlap verification."""
    if not train_records:
        raise ValueError("Training dataset contains zero valid records after validation.")

    if eval_records is not None:
        if not eval_records:
            raise ValueError("Validation dataset (--eval-dataset) contains zero valid records.")

        train_prompt_hashes = {_extract_prompt_hash(r) for r in train_records}
        overlap_indices = [
            i for i, r in enumerate(eval_records) if _extract_prompt_hash(r) in train_prompt_hashes
        ]
        if overlap_indices:
            if not drop_overlap:
                raise ValueError(
                    f"Train/validation leakage detected: {len(overlap_indices)} overlapping user prompts "
                    "between --dataset and --eval-dataset. Clean the split or pass --drop-overlap."
                )
            overlap_set = set(overlap_indices)
            eval_records = [r for i, r in enumerate(eval_records) if i not in overlap_set]
            if not eval_records:
                raise ValueError("All validation records overlapped with training data after filtering.")

        manifest = {
            "split_mode": "explicit_eval_file",
            "train_count": len(train_records),
            "eval_count": len(eval_records),
            "overlap_found": len(overlap_indices),
            "overlap_dropped": len(overlap_indices) if drop_overlap else 0,
            "seed": seed,
        }
        return train_records, eval_records, manifest

    # Group-aware split from a single cleaned dataset so identical diffs never cross splits.
    if len(train_records) < 2:
        raise ValueError(
            "Need at least 2 valid unique records to build separate train/validation splits "
            "(or provide --eval-dataset explicitly)."
        )
    if not (0.0 < val_ratio < 0.5):
        raise ValueError(f"--val-ratio must be between 0 and 0.5, got {val_ratio}.")

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in train_records:
        groups[_extract_group_key(rec)].append(rec)

    if len(groups) < 2:
        raise ValueError(
            "All records share the same prompt/group key; cannot construct a leak-free validation split."
        )

    import random

    rng = random.Random(seed)
    group_keys = sorted(groups.keys())
    rng.shuffle(group_keys)

    target_eval = max(1, round(len(train_records) * val_ratio))
    val_out: list[dict[str, Any]] = []
    train_out: list[dict[str, Any]] = []

    for idx, key in enumerate(group_keys):
        bucket = groups[key]
        remaining_groups = len(group_keys) - idx - 1
        if len(val_out) < target_eval and (len(train_out) > 0 or remaining_groups > 0):
            # Ensure training split never ends up empty
            if len(train_out) == 0 and remaining_groups == 0:
                train_out.extend(bucket)
            else:
                val_out.extend(bucket)
        else:
            train_out.extend(bucket)

    if not train_out or not val_out:
        # Defensive fallback when one huge group exceeds target_eval
        val_out = groups[group_keys[0]]
        train_out = [r for k in group_keys[1:] for r in groups[k]]

    # Final hard assertion verifying zero prompt hash leakage
    overlap = {_extract_prompt_hash(r) for r in train_out} & {_extract_prompt_hash(r) for r in val_out}
    if overlap:
        raise RuntimeError(f"Internal error: {len(overlap)} prompt hash(es) leaked across split.")

    manifest = {
        "split_mode": "group_aware_single_file",
        "val_ratio": val_ratio,
        "seed": seed,
        "num_groups": len(groups),
        "train_count": len(train_out),
        "eval_count": len(val_out),
        "overlap_found": 0,
    }
    return train_out, val_out, manifest


def find_latest_checkpoint(search_dir: str | Path) -> Path | None:
    """Locate the highest-step valid Hugging Face Trainer checkpoint directory."""
    root = Path(search_dir)
    if not root.exists():
        return None
    if root.name.startswith("checkpoint-") and (root / "trainer_state.json").exists():
        return root

    candidates: list[tuple[int, Path]] = []
    for child in root.iterdir():
        if not child.is_dir() or not child.name.startswith("checkpoint-"):
            continue
        if not (child / "trainer_state.json").exists():
            continue
        match = re.search(r"checkpoint-(\d+)$", child.name)
        if match:
            candidates.append((int(match.group(1)), child))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[-1][1]


def resolve_resume_checkpoint(resume_arg: str, output_dir: Path) -> str | None:
    """Resolve --resume-from-checkpoint ('none', 'auto', or explicit path)."""
    val = (resume_arg or "none").strip()
    if not val or val.lower() == "none":
        return None
    if val.lower() == "auto":
        found = find_latest_checkpoint(output_dir)
        return str(found) if found else None

    target = Path(val)
    if not target.exists():
        raise FileNotFoundError(f"Resume checkpoint path does not exist: {target}")
    if (target / "trainer_state.json").exists():
        return str(target)
    nested = find_latest_checkpoint(target)
    if nested:
        return str(nested)
    raise ValueError(
        f"No valid checkpoint (containing trainer_state.json) found at: {target}"
    )


def format_chat_messages(messages: list[dict[str, str]], tokenizer: Any) -> str:
    """Render messages using Qwen2.5 chat template with a safe ChatML fallback."""
    if hasattr(tokenizer, "apply_chat_template") and getattr(tokenizer, "chat_template", None):
        return str(tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=False))
    parts = [f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>" for m in messages]
    return "\n".join(parts) + "\n"


def _filter_kwargs(cls_or_fn: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Filter keyword arguments to those accepted by the installed transformers/trl version."""
    sig = inspect.signature(cls_or_fn)
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
        return kwargs
    return {k: v for k, v in kwargs.items() if k in sig.parameters}


def _verify_saved_adapter(adapter_dir: Path) -> dict[str, int]:
    """Verify final LoRA adapter and tokenizer artifacts are present and non-empty."""
    required = ["adapter_config.json", "tokenizer_config.json"]
    sizes: dict[str, int] = {}
    for name in required:
        p = adapter_dir / name
        if not p.exists() or p.stat().st_size == 0:
            raise RuntimeError(f"Expected saved artifact missing or empty: {p}")
        sizes[name] = p.stat().st_size

    weight_files = [
        adapter_dir / "adapter_model.safetensors",
        adapter_dir / "adapter_model.bin",
    ]
    present_weights = [p for p in weight_files if p.exists() and p.stat().st_size > 0]
    if not present_weights:
        raise RuntimeError(
            f"No adapter weights file (adapter_model.safetensors / .bin) found in {adapter_dir}"
        )
    for wf in present_weights:
        sizes[wf.name] = wf.stat().st_size

    tok_candidates = [
        adapter_dir / "tokenizer.json",
        adapter_dir / "vocab.json",
    ]
    present_tok = [p for p in tok_candidates if p.exists() and p.stat().st_size > 0]
    if not present_tok:
        raise RuntimeError(f"No tokenizer vocabulary file found in {adapter_dir}")
    for tf in present_tok:
        sizes[tf.name] = tf.stat().st_size
    return sizes


def _validate_hf_token(token: str | None) -> str | None:
    """Validate HF_TOKEN via whoami() before attempting any Hub upload."""
    if not token:
        return None
    from huggingface_hub import HfApi

    api = HfApi(token=token)
    info = api.whoami()
    username = info.get("name") or info.get("fullname") or "authenticated-user"
    return str(username)


def _check_disk_space(target_dir: Path, min_gb: float = 2.0) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    free_bytes = shutil.disk_usage(target_dir).free
    free_gb = free_bytes / (1024**3)
    print(f"Free disk space at {target_dir}: {free_gb:.2f} GB")
    if free_gb < min_gb:
        print(
            f"WARNING: Low disk space ({free_gb:.2f} GB free). "
            "Kaggle /kaggle/working typically allows ~20 GB; reduce --save-total-limit if needed.",
            file=sys.stderr,
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train CodeSarthi Qwen2.5-Coder-7B QLoRA adapter on Kaggle free T4 GPUs."
    )
    parser.add_argument(
        "--dataset",
        required=True,
        help="Path to cleaned training JSONL (e.g. /kaggle/input/.../cleaned_reviews.jsonl)",
    )
    parser.add_argument(
        "--eval-dataset",
        default="",
        help="Optional separate held-out validation JSONL (recommended to avoid any split leakage).",
    )
    parser.add_argument(
        "--val-ratio",
        type=float,
        default=0.1,
        help="Validation ratio used only when --eval-dataset is omitted (group-aware split).",
    )
    parser.add_argument(
        "--drop-overlap",
        action="store_true",
        help="Drop overlapping prompts from --eval-dataset instead of aborting.",
    )
    parser.add_argument(
        "--require-valid-json-output",
        action="store_true",
        help="Reject training rows whose assistant response is not a valid 7-field CodeSarthi JSON array.",
    )
    parser.add_argument("--base-model", default=DEFAULT_BASE_MODEL)
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--epochs", type=float, default=2.0)
    parser.add_argument("--max-seq-length", type=int, default=2048)
    parser.add_argument("--per-device-batch-size", type=int, default=1)
    parser.add_argument("--grad-accum", type=int, default=16)
    parser.add_argument("--learning-rate", type=float, default=2e-4)
    parser.add_argument("--lora-r", type=int, default=16)
    parser.add_argument("--lora-alpha", type=int, default=32)
    parser.add_argument("--lora-dropout", type=float, default=0.05)
    parser.add_argument("--save-steps", type=int, default=50)
    parser.add_argument("--eval-steps", type=int, default=50)
    parser.add_argument("--save-total-limit", type=int, default=2)
    parser.add_argument("--logging-steps", type=int, default=10)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--resume-from-checkpoint",
        default="none",
        help="'none', 'auto' (latest checkpoint inside --output-dir), or explicit checkpoint path (e.g. /kaggle/input/.../checkpoint-50).",
    )
    parser.add_argument(
        "--use-ddp",
        action="store_true",
        help="Allow multi-GPU launch via torchrun/accelerate. Leave off for single-process T4 (prevents DataParallel crash).",
    )
    parser.add_argument(
        "--hf-repo",
        default="",
        help="Optional private Hugging Face model repo ID to upload final_adapter/ only (requires valid HF_TOKEN).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate dataset, train/val split, leakage checks, and config without loading the model or allocating GPU memory.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    # Prevent PyTorch DataParallel from wrapping 4-bit bitsandbytes weights when running
    # single-process on Kaggle T4 x2 (must be set BEFORE importing torch).
    if not args.use_ddp and "LOCAL_RANK" not in os.environ:
        os.environ.setdefault("CUDA_VISIBLE_DEVICES", "0")

    print("=== CodeSarthi Kaggle QLoRA Runner ===")
    print(f"Base model     : {args.base_model}")
    print(f"Train dataset  : {args.dataset}")
    print(f"Eval dataset   : {args.eval_dataset or '(group-aware split from --dataset)'}")
    print(f"Output dir     : {args.output_dir}")
    print(f"Max seq length : {args.max_seq_length}")
    print(f"LoRA config    : r={args.lora_r}, alpha={args.lora_alpha}, dropout={args.lora_dropout}")
    print(
        f"Batch / accum  : {args.per_device_batch_size} x {args.grad_accum} "
        f"(effective {args.per_device_batch_size * args.grad_accum}) | epochs={args.epochs}"
    )

    if args.save_steps <= 0 or args.eval_steps <= 0:
        raise ValueError("--save-steps and --eval-steps must be positive integers.")
    if args.save_steps % args.eval_steps != 0:
        raise ValueError(
            f"--save-steps ({args.save_steps}) must be a multiple of --eval-steps ({args.eval_steps}) "
            "for load_best_model_at_end=True."
        )

    out_dir = Path(args.output_dir)
    final_adapter_dir = out_dir / "final_adapter"
    train_raw, train_stats = load_and_validate_jsonl(
        args.dataset,
        require_valid_json_output=args.require_valid_json_output,
    )
    print(f"Train validation stats: {train_stats}")

    eval_raw = None
    if args.eval_dataset:
        eval_raw, eval_stats = load_and_validate_jsonl(
            args.eval_dataset,
            require_valid_json_output=args.require_valid_json_output,
        )
        print(f"Eval validation stats : {eval_stats}")

    train_records, eval_records, split_manifest = build_train_eval_splits(
        train_records=train_raw,
        eval_records=eval_raw,
        val_ratio=args.val_ratio,
        seed=args.seed,
        drop_overlap=args.drop_overlap,
    )
    print(f"Split manifest        : {split_manifest}")

    resume_ckpt = resolve_resume_checkpoint(args.resume_from_checkpoint, out_dir)
    if args.resume_from_checkpoint.lower() == "auto":
        print(f"Auto-resume checkpoint: {resume_ckpt or 'none found (starting fresh)'}")
    elif resume_ckpt:
        print(f"Resuming from         : {resume_ckpt}")

    hf_token = (os.getenv("HF_TOKEN") or "").strip() or None
    if args.hf_repo and not hf_token:
        print(
            "WARNING: --hf-repo was provided, but HF_TOKEN is empty. "
            "Training will save locally; upload will be skipped unless HF_TOKEN is set.",
            file=sys.stderr,
        )

    if args.dry_run:
        print("Dry-run complete: dataset, split, leakage checks, and CLI arguments are valid. No GPU training executed.")
        return

    import torch
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, TrainingArguments
    from trl import SFTTrainer

    try:
        from trl import SFTConfig
    except ImportError:
        SFTConfig = None  # type: ignore[assignment,misc]

    if not torch.cuda.is_available():
        raise RuntimeError(
            "No CUDA GPU detected. Enable Accelerator 'GPU T4 x2' (or 'GPU T4') in Kaggle notebook settings."
        )

    local_rank = int(os.environ.get("LOCAL_RANK", "0"))
    torch.cuda.set_device(local_rank)
    props = torch.cuda.get_device_properties(local_rank)
    vram_gb = props.total_memory / (1024**3)
    print(f"CUDA device    : cuda:{local_rank} ({props.name}, {vram_gb:.1f} GB VRAM, cc {props.major}.{props.minor})")
    if vram_gb < 12.0:
        raise RuntimeError(f"Detected GPU has only {vram_gb:.1f} GB VRAM; Qwen2.5-Coder-7B 4-bit QLoRA requires ~15-16 GB.")

    # T4 (compute capability 7.5) does not support native bf16 or FlashAttention-2.
    use_bf16 = props.major >= 8 and torch.cuda.is_bf16_supported()
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16
    print(f"Compute dtype  : {compute_dtype} (fp16={not use_bf16}, bf16={use_bf16}) | attn=sdpa")

    _check_disk_space(out_dir, min_gb=2.0)

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=compute_dtype,
    )

    tokenizer = AutoTokenizer.from_pretrained(args.base_model, token=hf_token)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"

    # Pre-format using the model's chat template into a plain "text" column so formatting
    # works consistently across TRL 0.9.x through TRL 0.2x+.
    train_texts = [format_chat_messages(r["messages"], tokenizer) for r in train_records]
    eval_texts = [format_chat_messages(r["messages"], tokenizer) for r in eval_records]

    sample_lens = [len(tokenizer.encode(t, add_special_tokens=False)) for t in train_texts]
    sample_lens.sort()
    truncated = sum(1 for n in sample_lens if n > args.max_seq_length)
    p95 = sample_lens[min(len(sample_lens) - 1, int(len(sample_lens) * 0.95))]
    print(
        f"Token lengths  : min={sample_lens[0]}, median={sample_lens[len(sample_lens)//2]}, "
        f"p95={p95}, max={sample_lens[-1]}, truncated_at_{args.max_seq_length}={truncated}/{len(sample_lens)}"
    )

    train_ds = Dataset.from_dict({"text": train_texts})
    eval_ds = Dataset.from_dict({"text": eval_texts})

    model_kwargs: dict[str, Any] = {
        "quantization_config": bnb_config,
        "device_map": {"": local_rank},
        "attn_implementation": "sdpa",
        "token": hf_token,
    }
    load_params = inspect.signature(AutoModelForCausalLM.from_pretrained).parameters
    if "dtype" in load_params:
        model_kwargs["dtype"] = compute_dtype
    else:
        model_kwargs["torch_dtype"] = compute_dtype

    model = AutoModelForCausalLM.from_pretrained(args.base_model, **model_kwargs)
    model.config.use_cache = False
    model = prepare_model_for_kbit_training(
        model,
        use_gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
    )

    lora_config = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=args.lora_dropout,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_config)
    model.print_trainable_parameters()

    trainable_params = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total_params = sum(p.numel() for p in model.parameters())
    if trainable_params == 0:
        raise RuntimeError("No trainable LoRA parameters found after get_peft_model().")
    if trainable_params == total_params:
        raise RuntimeError("Safety check failed: all model parameters are trainable instead of LoRA adapters only.")

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "split_manifest.json").write_text(json.dumps(split_manifest, indent=2), encoding="utf-8")

    # Build TrainingArguments / SFTConfig compatibly across transformers & trl versions.
    config_cls = SFTConfig if SFTConfig is not None else TrainingArguments
    raw_train_args: dict[str, Any] = {
        "output_dir": str(out_dir),
        "num_train_epochs": args.epochs,
        "per_device_train_batch_size": args.per_device_batch_size,
        "per_device_eval_batch_size": 1,
        "gradient_accumulation_steps": args.grad_accum,
        "eval_accumulation_steps": 4,
        "learning_rate": args.learning_rate,
        "lr_scheduler_type": "cosine",
        "warmup_ratio": 0.05,
        "max_grad_norm": 0.3,
        "weight_decay": 0.01,
        "optim": "paged_adamw_8bit",
        "fp16": not use_bf16,
        "bf16": use_bf16,
        "group_by_length": True,
        "logging_steps": args.logging_steps,
        "save_strategy": "steps",
        "save_steps": args.save_steps,
        "eval_strategy": "steps",
        "evaluation_strategy": "steps",
        "eval_steps": args.eval_steps,
        "save_total_limit": args.save_total_limit,
        "load_best_model_at_end": True,
        "metric_for_best_model": "eval_loss",
        "greater_is_better": False,
        "gradient_checkpointing": True,
        "gradient_checkpointing_kwargs": {"use_reentrant": False},
        "report_to": "none",
        "seed": args.seed,
        "data_seed": args.seed,
        "ddp_find_unused_parameters": False if args.use_ddp else None,
        # Modern TRL SFTConfig fields (filtered cleanly if unsupported)
        "dataset_text_field": "text",
        "max_seq_length": args.max_seq_length,
        "max_length": args.max_seq_length,
        "packing": False,
    }
    cls_params = inspect.signature(config_cls.__init__).parameters
    if "eval_strategy" in cls_params:
        raw_train_args.pop("evaluation_strategy", None)
    if "max_length" in cls_params and "max_seq_length" in cls_params:
        raw_train_args.pop("max_seq_length", None)

    training_args = config_cls(**_filter_kwargs(config_cls.__init__, raw_train_args))

    trainer_kwargs: dict[str, Any] = {
        "model": model,
        "train_dataset": train_ds,
        "eval_dataset": eval_ds,
        "args": training_args,
    }
    trainer_params = inspect.signature(SFTTrainer.__init__).parameters
    if "processing_class" in trainer_params:
        trainer_kwargs["processing_class"] = tokenizer
    else:
        trainer_kwargs["tokenizer"] = tokenizer
    if SFTConfig is None or "dataset_text_field" not in cls_params:
        if "dataset_text_field" in trainer_params:
            trainer_kwargs["dataset_text_field"] = "text"
    if SFTConfig is None or ("max_seq_length" not in cls_params and "max_length" not in cls_params):
        if "max_seq_length" in trainer_params:
            trainer_kwargs["max_seq_length"] = args.max_seq_length
    if SFTConfig is None or "packing" not in cls_params:
        if "packing" in trainer_params:
            trainer_kwargs["packing"] = False

    trainer = SFTTrainer(**trainer_kwargs)

    train_result = trainer.train(resume_from_checkpoint=resume_ckpt)
    eval_metrics = trainer.evaluate()

    final_adapter_dir.mkdir(parents=True, exist_ok=True)
    trainer.model.save_pretrained(str(final_adapter_dir))
    tokenizer.save_pretrained(str(final_adapter_dir))
    saved_sizes = _verify_saved_adapter(final_adapter_dir)

    summary = {
        "base_model": args.base_model,
        "adapter_dir": str(final_adapter_dir),
        "trainable_params": trainable_params,
        "total_params": total_params,
        "trainable_percent": round((trainable_params / total_params) * 100.0, 4),
        "train_metrics": dict(train_result.metrics or {}),
        "eval_metrics": dict(eval_metrics or {}),
        "split_manifest": split_manifest,
        "resumed_from": resume_ckpt,
        "saved_artifacts": saved_sizes,
    }
    (out_dir / "training_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(f"Final QLoRA adapter & tokenizer saved to: {final_adapter_dir}")
    print(f"Saved artifacts (bytes): {saved_sizes}")
    print(f"Eval metrics: {eval_metrics}")

    if args.hf_repo:
        if not hf_token:
            print("Skipping Hugging Face upload: HF_TOKEN is not configured.")
            return
        try:
            hf_user = _validate_hf_token(hf_token)
            from huggingface_hub import HfApi

            api = HfApi(token=hf_token)
            api.create_repo(repo_id=args.hf_repo, repo_type="model", private=True, exist_ok=True)
            api.upload_folder(
                folder_path=str(final_adapter_dir),
                repo_id=args.hf_repo,
                repo_type="model",
                commit_message=f"Upload CodeSarthi QLoRA adapter ({args.base_model})",
            )
            print(f"Uploaded final_adapter/ as {hf_user} to private repo: https://huggingface.co/{args.hf_repo}")
        except Exception as exc:  # pragma: no cover - network dependent
            print(
                f"ERROR: Hugging Face upload failed ({exc}). Local adapter remains safely saved at {final_adapter_dir}.",
                file=sys.stderr,
            )


if __name__ == "__main__":
    main()
