"""Task 4: QLoRA fine-tuning script for Qwen2.5-Coder-7B-Instruct outputting strict JSON.

Configured for a single 24 GB GPU by default (4096 context) with a ``--gpu-mode 16gb``
option (2048 context, gradient checkpointing, paged_adamw_8bit).
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import yaml
from loguru import logger


def load_config(config_path: str | Path) -> dict[str, Any]:
    with Path(config_path).open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def format_chat_example(example: dict[str, Any], tokenizer: Any) -> str:
    """Apply the base model's chat template to our messages array."""
    messages = example["messages"]
    if hasattr(tokenizer, "apply_chat_template"):
        return tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=False)
    parts = [f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>" for m in messages]
    return "\n".join(parts)


def train_qlora(
    config_path: str | Path = "config.yaml",
    dataset_path: str | Path | None = None,
    output_dir: str | Path | None = None,
    gpu_mode: str | None = None,
    dry_run: bool = False,
) -> None:
    """Launch 4-bit QLoRA supervised fine-tuning with PEFT and TRL SFTTrainer."""
    cfg = load_config(config_path)
    llm_cfg = cfg["llm"]
    train_cfg = cfg["training"]

    active_gpu_mode = gpu_mode or llm_cfg.get("gpu_mode", "24gb")
    max_seq_length = (
        int(train_cfg["max_seq_length_16gb"])
        if active_gpu_mode == "16gb"
        else int(train_cfg["max_seq_length_24gb"])
    )
    resolved_data = Path(dataset_path or train_cfg["dataset_cache"])
    resolved_out = Path(output_dir or train_cfg["output_dir"])
    base_model = llm_cfg["base_model"]

    logger.info(
        "QLoRA config: model={}, gpu_mode={}, max_seq_length={}, data={}, out={}",
        base_model,
        active_gpu_mode,
        max_seq_length,
        resolved_data,
        resolved_out,
    )

    if dry_run:
        logger.info("Dry-run enabled; validated training configuration without allocating GPU memory.")
        return

    if not resolved_data.exists():
        raise FileNotFoundError(
            f"Cleaned training JSONL not found at {resolved_data}. Run src/training/data_cleaner.py first."
        )

    import torch
    from datasets import load_dataset
    from peft import LoraConfig, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, TrainingArguments
    from trl import SFTTrainer

    compute_dtype = torch.bfloat16 if torch.cuda.is_available() and torch.cuda.is_bf16_supported() else torch.float16

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=compute_dtype,
    )

    tokenizer = AutoTokenizer.from_pretrained(base_model, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"

    model = AutoModelForCausalLM.from_pretrained(
        base_model,
        quantization_config=bnb_config,
        device_map="auto",
        trust_remote_code=True,
    )
    model.config.use_cache = False
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)

    lora_config = LoraConfig(
        r=int(train_cfg["lora_r"]),
        lora_alpha=int(train_cfg["lora_alpha"]),
        lora_dropout=float(train_cfg["lora_dropout"]),
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=[
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ],
    )

    raw_dataset = load_dataset("json", data_files=str(resolved_data), split="train")
    split = raw_dataset.train_test_split(test_size=0.05, seed=int(train_cfg.get("seed", 42)))

    batch_size = 1 if active_gpu_mode == "16gb" else int(train_cfg["per_device_train_batch_size"])
    grad_accum = 16 if active_gpu_mode == "16gb" else int(train_cfg["gradient_accumulation_steps"])

    resolved_out.mkdir(parents=True, exist_ok=True)

    training_args = TrainingArguments(
        output_dir=str(resolved_out),
        num_train_epochs=int(train_cfg["num_epochs"]),
        per_device_train_batch_size=batch_size,
        per_device_eval_batch_size=batch_size,
        gradient_accumulation_steps=grad_accum,
        learning_rate=float(train_cfg["learning_rate"]),
        lr_scheduler_type="cosine",
        warmup_ratio=0.05,
        optim="paged_adamw_8bit",
        bf16=(compute_dtype == torch.bfloat16),
        fp16=(compute_dtype == torch.float16),
        logging_steps=10,
        save_strategy="epoch",
        eval_strategy="epoch",
        gradient_checkpointing=True,
        report_to="none",
        seed=int(train_cfg.get("seed", 42)),
    )

    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=split["train"],
        eval_dataset=split["test"],
        peft_config=lora_config,
        formatting_func=lambda ex: format_chat_example(ex, tokenizer),
        max_seq_length=max_seq_length,
        args=training_args,
    )

    trainer.train()
    trainer.model.save_pretrained(str(resolved_out))
    tokenizer.save_pretrained(str(resolved_out))
    logger.info("Saved QLoRA adapter and tokenizer to {}", resolved_out)


if __name__ == "__main__":
    arg_parser = argparse.ArgumentParser(description="Fine-tune Qwen2.5-Coder-7B with QLoRA for CodeSarthi.")
    arg_parser.add_argument("--config", default="config.yaml")
    arg_parser.add_argument("--dataset", default=None)
    arg_parser.add_argument("--output-dir", default=None)
    arg_parser.add_argument("--gpu-mode", choices=["16gb", "24gb"], default=None)
    arg_parser.add_argument("--dry-run", action="store_true")
    args = arg_parser.parse_args()

    train_qlora(
        config_path=args.config,
        dataset_path=args.dataset,
        output_dir=args.output_dir,
        gpu_mode=args.gpu_mode,
        dry_run=args.dry_run,
    )
