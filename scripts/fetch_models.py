"""Fetch and verify all preinstalled ONNX AI models into <repo>/models for local dev & release bundling."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.converters.ai_models import AI_MODELS, download_ai_model, resolve_model_id, verify_file_checksum

_BYTES_PER_MIB = 1024 * 1024


def main() -> int:
    parser = argparse.ArgumentParser(description="Download and verify all CopyShift preinstalled ONNX models.")
    parser.add_argument(
        "--dest",
        type=Path,
        default=ROOT / "models",
        help="Destination directory for bundled ONNX models (default: <repo>/models)",
    )
    parser.add_argument(
        "--models",
        nargs="*",
        default=None,
        help="Optional subset of model IDs to fetch (default: all models in AI_MODELS)",
    )
    args = parser.parse_args()

    dest_dir: Path = args.dest.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    if args.models:
        resolved: list[str] = []
        for raw_id in args.models:
            try:
                resolved.append(resolve_model_id(raw_id))
            except ValueError as exc:
                print(f"[CopyShift Models] ERROR: {exc}", file=sys.stderr)
                return 2
        target_ids = list(dict.fromkeys(resolved))
    else:
        target_ids = list(AI_MODELS.keys())

    print(f"[CopyShift Models] Target folder: {dest_dir}")
    total_mb = sum(float(AI_MODELS[m]["size_mb"]) for m in target_ids)
    print(f"[CopyShift Models] Ensuring {len(target_ids)} ONNX models (~{total_mb:.1f} MB total)...")

    t_all = time.perf_counter()
    for idx, mid in enumerate(target_ids, start=1):
        meta = AI_MODELS[mid]
        out_path = dest_dir / meta["filename"]
        if out_path.is_file() and out_path.stat().st_size >= int(meta.get("min_bytes", 500_000)):
            try:
                verify_file_checksum(out_path, sha256=meta.get("sha256"), md5=meta.get("md5"))
                mb = out_path.stat().st_size / _BYTES_PER_MIB
                print(f"  [{idx}/{len(target_ids)}] OK (cached)  {mid:<16} {mb:6.1f} MB  {meta['filename']}")
                continue
            except Exception as exc:
                print(f"  [{idx}/{len(target_ids)}] WARN checksum mismatch for {mid}: {exc} -> re-downloading")
                out_path.unlink(missing_ok=True)

        print(f"  [{idx}/{len(target_ids)}] Downloading  {mid:<16} (~{meta['size_mb']:.1f} MB)...", flush=True)
        t0 = time.perf_counter()
        last_bucket = [-1]

        def _prog(st: dict) -> None:
            pct = int(st.get("progress_pct", 0))
            b = pct // 25
            if b > last_bucket[0] and pct > 0:
                last_bucket[0] = b
                print(f"      ... {mid}: {pct}%", flush=True)

        saved = download_ai_model(mid, on_progress=_prog, dest_dir=dest_dir, force=True)
        mb = saved.stat().st_size / _BYTES_PER_MIB
        print(f"  [{idx}/{len(target_ids)}] DONE         {mid:<16} {mb:6.1f} MB  ({time.perf_counter() - t0:.1f}s)")

    elapsed = time.perf_counter() - t_all
    total_actual_mb = sum((dest_dir / AI_MODELS[m]["filename"]).stat().st_size for m in target_ids) / _BYTES_PER_MIB
    print(f"[CopyShift Models] All {len(target_ids)} models ready ({total_actual_mb:.1f} MB) in {elapsed:.1f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
