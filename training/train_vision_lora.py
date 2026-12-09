"""Fine-tunes the replay review's vision model on lessons from coaching videos.

Runs on a machine with an NVIDIA GPU of about 16 GB or more (your PC, or a
rented cloud GPU), not inside the coach. See training/README.md.

    pip install unsloth
    python training/train_vision_lora.py --data training-data --out dota-coach-lora

--data is the folder `py -m coach export-lessons` wrote (train.jsonl,
test.jsonl, images/). The result is a LoRA adapter in --out, plus a merged
16-bit model in --out/merged for converting to Ollama.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def rows(path: Path, root: Path) -> list[dict]:
    """The export's chat rows with images opened (Unsloth's vision format)."""
    from PIL import Image

    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        for message in row["messages"]:
            for part in message["content"]:
                if part.get("type") == "image":
                    part["image"] = Image.open(root / part["image"]).convert("RGB")
        out.append({"messages": row["messages"]})
    return out


# Eight 896-wide frames (up to about 1,000 tokens each), the prompt and the answer.
MAX_TOKENS = 12288


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("dota-coach-lora"))
    parser.add_argument("--base", default="unsloth/Qwen2.5-VL-7B-Instruct-bnb-4bit")
    parser.add_argument("--epochs", type=float, default=2)
    parser.add_argument("--rank", type=int, default=16)
    args = parser.parse_args()

    from trl import SFTConfig, SFTTrainer
    from unsloth import FastVisionModel
    from unsloth.trainer import UnslothVisionDataCollator

    model, tokenizer = FastVisionModel.from_pretrained(args.base, load_in_4bit=True)
    model = FastVisionModel.get_peft_model(
        model,
        finetune_vision_layers=False,  # the game's look is fine; teach the judgement
        finetune_language_layers=True,
        r=args.rank,
        lora_alpha=args.rank,
        lora_dropout=0,
    )
    train = rows(args.data / "train.jsonl", args.data)
    test = rows(args.data / "test.jsonl", args.data) if (args.data / "test.jsonl").is_file() else None
    print(f"{len(train)} training examples, {len(test or [])} test examples")

    # transformers 5 / TRL 1.x renamed these (warmup_steps takes a ratio
    # below 1); accept old and new versions.
    import inspect

    accepted = inspect.signature(SFTConfig.__init__).parameters
    renamed = {
        "warmup_ratio" if "warmup_ratio" in accepted else "warmup_steps": 0.05,
        "max_seq_length" if "max_seq_length" in accepted else "max_length": MAX_TOKENS,
    }
    takes = inspect.signature(SFTTrainer.__init__).parameters
    processor = {("tokenizer" if "tokenizer" in takes else "processing_class"): tokenizer}
    schedule = {
        "num_train_epochs": args.epochs,
        "eval_strategy": "epoch" if test else "no",
        "save_strategy": "epoch",
    }
    if "tokenizer" not in takes:
        # TRL 1.x only takes a datasets.Dataset or IterableDataset. An
        # IterableDataset keeps the opened PIL images as they are (a Dataset
        # would turn them into Arrow dicts); it has no length, so count steps.
        import math

        from datasets import IterableDataset

        batch = 8  # per_device_train_batch_size * gradient_accumulation_steps
        per_epoch = math.ceil(len(train) / batch)
        rows_train, rows_test = train, test
        train = IterableDataset.from_generator(lambda: iter(rows_train)).shuffle(seed=3407, buffer_size=len(rows_train))
        test = IterableDataset.from_generator(lambda: iter(rows_test)) if rows_test else None
        schedule = {
            "max_steps": math.ceil(per_epoch * args.epochs),
            "eval_strategy": "steps" if test else "no",
            "eval_steps": per_epoch,
            "save_strategy": "steps",
            "save_steps": per_epoch,
        }
    FastVisionModel.for_training(model)
    trainer = SFTTrainer(
        model=model,
        **processor,
        # Learn only the coach's answer: the system prompt and the question
        # are the same in every row and would swamp the loss.
        data_collator=UnslothVisionDataCollator(
            model,
            tokenizer,
            train_on_responses_only=True,
            instruction_part="<|im_start|>user\n",
            response_part="<|im_start|>assistant\n",
        ),
        train_dataset=train,
        eval_dataset=test,
        args=SFTConfig(
            output_dir=str(args.out / "checkpoints"),
            per_device_train_batch_size=1,
            gradient_accumulation_steps=8,
            learning_rate=2e-4,
            logging_steps=10,
            **schedule,
            remove_unused_columns=False,
            dataset_text_field="",
            dataset_kwargs={"skip_prepare_dataset": True},
            report_to="none",
            **renamed,
        ),
    )
    trainer.train()
    model.save_pretrained(str(args.out))
    tokenizer.save_pretrained(str(args.out))
    # A full 16-bit model, for llama.cpp's converter (training/README.md).
    model.save_pretrained_merged(str(args.out / "merged"), tokenizer, save_method="merged_16bit")
    print(f"Saved the adapter in {args.out} and the merged model in {args.out / 'merged'}")


if __name__ == "__main__":
    main()
