"""Build the argument vector for the external weigh CLI."""

from pathlib import Path


def training_command(
    *,
    weigh_dir: Path,
    default_model: str,
    out_target: str,
    base_model_dir: str | None,
    train_jsonl: str,
    epochs: int,
    lr: float,
    calib_jsonl: str | None,
) -> list[str]:
    base = base_model_dir or default_model
    if base in ("weigh-2b-base", "weigh-4b-base", "models/weigh-2b-base", "models/weigh-4b-base"):
        source = ["--model", base.split("/")[-1]]
    elif base_model_dir:
        source = ["--base", base]
    else:
        source = ["--model", default_model]
    cmd = [
        "uv",
        "run",
        "--directory",
        str(weigh_dir),
        "weigh",
        "train",
        *source,
        "--data",
        train_jsonl,
        "--out",
        out_target,
        "--epochs",
        str(epochs),
        "--lr",
        str(lr),
    ]
    if calib_jsonl:
        cmd.extend(["--calib-data", calib_jsonl])

    return cmd
