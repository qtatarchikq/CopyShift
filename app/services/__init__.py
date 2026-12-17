"""CopyShift service layer: filesystem helpers, file queue and the central CopyShiftCore controller."""
from app.services.ai_ops import _AiOperationsMixin
from app.services.core import CopyShiftCore
from app.services.filesystem import (
    _COPYSHIFT_JOB_DIR_RE,
    NOBG_DIR,
    THUMBS_DIR,
    cleanup_old_output_jobs,
    cleanup_orphaned_temp_dirs,
    copy_artifact_to_dest,
    format_bytes,
    open_path_in_os,
    resolve_artifact_path,
    resolve_job_dir,
    reveal_in_explorer,
    run_startup_housekeeping,
    scan_old_output_jobs,
    sweep_stale_temp,
)
from app.services.queue import (
    MAX_INGEST_FILES,
    expand_local_paths,
    get_allowed_targets_dynamic,
    get_dynamic_output_matrix,
    ingest_probe_workers,
    probe_local_file,
)
from app.services.types import AiBatchResult, IdPhotoBundleResult, QueuedFile

__all__ = [
    "AiBatchResult",
    "CopyShiftCore",
    "IdPhotoBundleResult",
    "MAX_INGEST_FILES",
    "NOBG_DIR",
    "QueuedFile",
    "THUMBS_DIR",
    "_AiOperationsMixin",
    "_COPYSHIFT_JOB_DIR_RE",
    "cleanup_old_output_jobs",
    "cleanup_orphaned_temp_dirs",
    "copy_artifact_to_dest",
    "expand_local_paths",
    "format_bytes",
    "get_allowed_targets_dynamic",
    "get_dynamic_output_matrix",
    "ingest_probe_workers",
    "open_path_in_os",
    "probe_local_file",
    "resolve_artifact_path",
    "resolve_job_dir",
    "reveal_in_explorer",
    "run_startup_housekeeping",
    "scan_old_output_jobs",
    "sweep_stale_temp",
]
