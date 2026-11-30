"""Score the next tool or recommendation with a local HF causal language model.

The stdio connection permits the model and the A2M SDK to use different Python
environments. Constrained decoding compares single-token answer labels; no
network, inference endpoint or API key is used.
"""
import argparse
import json
import os
from pathlib import Path
import string
import sys


def emit(data):
    print(json.dumps(data, ensure_ascii=True, allow_nan=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    import torch
    from transformers import AutoModelForImageTextToText, AutoTokenizer
    if args.threads > 0:
        torch.set_num_threads(args.threads)
    tok = AutoTokenizer.from_pretrained(str(args.model), local_files_only=True)
    model = AutoModelForImageTextToText.from_pretrained(
        str(args.model), local_files_only=True, torch_dtype=torch.float32, attn_implementation="eager"
    ).eval()
    # Text-only review uses no image tensors. Dynamic qint8 projections keep
    # the language backbone practical on AVX2 CPUs and leave Isaac's GPU free.
    model.model.vision_model = None
    model.model.connector = None
    model.model.text_model = torch.ao.quantization.quantize_dynamic(
        model.model.text_model, {torch.nn.Linear}, dtype=torch.qint8, inplace=True)
    emit({"ready": True, "class": model.__class__.__name__, "checkpoint": args.model.name,
          "device": "cpu", "decoder": "greedy one-token choice", "text_linear_dtype": "qint8"})
    cache = {}
    with torch.inference_mode():
        for line in sys.stdin:
            request = json.loads(line)
            question, options = request["prompt"], request["options"]
            letters = string.ascii_uppercase[:len(options)]
            if len(letters) != len(options):
                raise ValueError("Too many choices")
            question += "\n" + "\n".join(f"{letter}. {value}" for letter, value in zip(letters, options))
            question += "\nReply with the single best letter."
            if question not in cache:
                prompt = f"<|im_start|>User: {question}<end_of_utterance>\nAssistant: The answer is"
                inputs = tok(prompt, add_special_tokens=False, return_tensors="pt")
                scores = model(**inputs, logits_to_keep=1, use_cache=False).logits[0, -1]
                # Use exactly the same continuation tokenization for each option.
                ids = [tok.encode(" " + x, add_special_tokens=False) for x in letters]
                if any(len(x) != 1 for x in ids):
                    raise ValueError("This tokenizer requires multi-token answer labels")
                logits = [float(scores[x[0]]) for x in ids]
                best = max(range(len(logits)), key=logits.__getitem__)
                cache[question] = {"index": best, "candidate_logits": logits}
            emit(cache[question])


if __name__ == "__main__":
    main()
