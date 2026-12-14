from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class ConversionOptions(BaseModel):
    target_format: str = "pdf"
    quality: int = Field(default=92, ge=10, le=100)
    # 0 disables the limit; useful for e-mail/upload caps (200/500/1000/2000 KB).
    target_kb: int = Field(default=0, ge=0, le=20480)
    dpi: int = Field(default=300, ge=72, le=600)
    color_mode: Literal["original", "grayscale", "bw_scan"] = "original"
    rotation: Literal[0, 90, 180, 270] = 0
    resize_preset: Literal["original", "a4_300", "photo_10x15", "max_2560", "max_1920", "custom"] = "original"
    custom_width: Optional[int] = Field(default=None, ge=16, le=16000)
    custom_height: Optional[int] = Field(default=None, ge=16, le=16000)
    page_size: Literal["original", "a4_auto", "a4_portrait", "a4_landscape", "a3_auto", "photo_10x15"] = "a4_auto"
    page_margin_mm: int = Field(default=6, ge=0, le=40)
    fit_mode: Literal["contain", "cover"] = "contain"
    sheet_layout: Literal["single", "passport_a4", "grid_2x2_a4", "grid_2x3_a4"] = "single"
    sheet_gap_mm: int = Field(default=6, ge=0, le=25)
    cut_lines: bool = False
    auto_rotate_layout: bool = True
    repeat_single_on_sheet: bool = True
    page_range: str = ""
    split_pdf_pages: bool = False
    pdf_compress: Literal["none", "light", "medium", "strong"] = "none"
    merge_to_single_pdf: bool = False
    merged_filename: str = "CopyShift_Merged"
    fit_excel_width: bool = True
    strip_metadata: bool = False
    multipage_tiff: bool = False
    use_deepseek_ocr: bool = False


class FileOverride(BaseModel):
    file_id: str
    target_format: Optional[str] = None
    rotation: Optional[Literal[0, 90, 180, 270]] = None
    page_range: Optional[str] = None


class ConvertBatchRequest(BaseModel):
    file_ids: List[str]
    options: ConversionOptions = Field(default_factory=ConversionOptions)
    overrides: Dict[str, FileOverride] = Field(default_factory=dict)
    preset_label: str = ""


class UploadedFileInfo(BaseModel):
    id: str
    original_name: str
    ext: str
    category: str
    size_bytes: int
    allowed_targets: List[str]
    width: Optional[int] = None
    height: Optional[int] = None
    page_count: Optional[int] = None
    has_thumbnail: bool = False
    thumbnail_url: Optional[str] = None


class OutputArtifact(BaseModel):
    name: str
    rel_path: str
    size_bytes: int
    ext: str
    download_url: str
    preview_url: Optional[str] = None


class FileConversionResult(BaseModel):
    file_id: str
    original_name: str
    status: Literal["pending", "processing", "done", "error"] = "pending"
    target_format: str
    original_size: int = 0
    output_size: int = 0
    duration_ms: int = 0
    engine: str = ""
    error: Optional[str] = None
    outputs: List[OutputArtifact] = Field(default_factory=list)


class JobStatus(BaseModel):
    job_id: str
    status: Literal["queued", "running", "done", "error", "cancelled"] = "queued"
    total_files: int = 0
    completed_files: int = 0
    failed_files: int = 0
    merged_mode: bool = False
    output_dir: str = ""
    zip_url: Optional[str] = None
    total_duration_ms: int = 0
    results: List[FileConversionResult] = Field(default_factory=list)
    merged_output: Optional[OutputArtifact] = None
    error: Optional[str] = None
    # Page-level progress of the file that is currently being converted (for long documents).
    current_file: str = ""
    page_done: int = 0
    page_total: int = 0


class CustomPresetCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=48)
    description: str = Field(default="", max_length=120)
    icon: str = Field(default="custom", max_length=32)
    settings: ConversionOptions = Field(default_factory=ConversionOptions)


class CustomPreset(BaseModel):
    id: str
    name: str
    description: str = ""
    icon: str = "custom"
    is_custom: bool = True
    settings: Dict[str, Any] = Field(default_factory=dict)


class HistoryEntry(BaseModel):
    job_id: str
    timestamp: str
    source: Literal["manual", "watch"] = "manual"
    title: str
    preset_label: str = ""
    total_files: int = 0
    completed_files: int = 0
    failed_files: int = 0
    output_count: int = 0
    total_output_bytes: int = 0
    duration_ms: int = 0
    output_dir: str = ""
    primary_artifact: Optional[OutputArtifact] = None
    zip_url: Optional[str] = None
    folder_exists: bool = True
    primary_exists: bool = True


class WatchFolderUpdateRequest(BaseModel):
    enabled: bool = False
    watch_dir: str = ""
    preset_id: str = "photos_to_a4_pdf"
    preset_name: str = ""
    options: Optional[ConversionOptions] = None
    auto_start: bool = False
    recursive: bool = False


class WatchFolderStatus(BaseModel):
    enabled: bool = False
    running: bool = False
    watch_dir: str = ""
    preset_id: str = "photos_to_a4_pdf"
    preset_name: str = ""
    auto_start: bool = False
    recursive: bool = False
    processed_count: int = 0
    error_count: int = 0
    last_file: str = ""
    last_time: str = ""
    last_error: str = ""


class InternalIngestRequest(BaseModel):
    paths: List[str] = Field(default_factory=list)
    focus: bool = True


class UpdatePrefsRequest(BaseModel):
    check_on_start: bool = True


class UpdateStatus(BaseModel):
    status: Literal[
        "idle",
        "checking",
        "up_to_date",
        "available",
        "downloading",
        "installing",
        "offline",
        "error",
    ] = "idle"
    current_version: str = ""
    latest_version: str = ""
    update_available: bool = False
    check_on_start: bool = True
    release_name: str = ""
    release_notes: str = ""
    published_at: str = ""
    html_url: str = ""
    asset_name: str = ""
    asset_size: int = 0
    can_auto_install: bool = False
    downloaded_bytes: int = 0
    total_bytes: int = 0
    progress_pct: int = 0
    message: str = ""
    checked_at: str = ""


AiBgModelId = Literal["birefnet_lite", "silueta", "u2netp", "u2net_human_seg", "isnet_general"]
AiScanModelId = Literal["docaligner_pro", "docaligner_fast"]
AiUpscaleModelId = Literal["realesrgan_4x", "span_2x"]


class AiBgRemoveRequest(BaseModel):
    file_id: str
    model_id: AiBgModelId = "birefnet_lite"


class AiModelDownloadRequest(BaseModel):
    model_id: str = "birefnet_lite"


class AiBgBatchOptions(BaseModel):
    model_id: AiBgModelId = "birefnet_lite"
    bg_mode: Literal["transparent", "solid"] = "transparent"
    bg_color: str = "#FFFFFF"
    output_format: Literal["png", "jpg", "webp"] = "png"
    auto_trim: bool = False
    padding_pct: float = Field(default=4.0, ge=0.0, le=25.0)
    edge_softness: float = Field(default=0.5, ge=0.0, le=1.0)
    quality: int = Field(default=92, ge=70, le=100)


class AiScanOptions(BaseModel):
    model_id: AiScanModelId = "docaligner_pro"
    auto_perspective: bool = True
    lock_a4: bool = False
    clean_mode: Literal["color_clean", "bw_scanner", "soft_shadow", "warp_only"] = "color_clean"
    strength: float = Field(default=0.85, ge=0.0, le=1.0)
    sharpen: bool = True
    output_format: Literal["pdf", "jpg", "png"] = "pdf"
    merge_pdf: bool = True
    quality: int = Field(default=92, ge=75, le=100)


class AiUpscaleOptions(BaseModel):
    model_id: AiUpscaleModelId = "realesrgan_4x"
    output_format: Literal["jpg", "png", "webp"] = "jpg"
    quality: int = Field(default=94, ge=75, le=100)
    sharpen_pct: int = Field(default=0, ge=0, le=150)
    tile_size: int = Field(default=256, ge=128, le=512)


class IdPhotoGenerateRequest(BaseModel):
    file_id: str
    preset_id: Literal["3x4", "35x45", "4x6", "5x5"] = "35x45"
    rotation_90: Literal[0, 90, 180, 270] = 0
    fine_angle: float = Field(default=0.0, ge=-15.0, le=15.0)
    zoom: float = Field(default=1.0, ge=0.5, le=6.0)
    pan_x: float = Field(default=0.0, ge=-2.0, le=2.0)
    pan_y: float = Field(default=0.0, ge=-2.0, le=2.0)
    brightness: float = Field(default=1.0, ge=0.6, le=1.5)
    contrast: float = Field(default=1.0, ge=0.6, le=1.5)
    color_mode: Literal["original", "grayscale"] = "original"
    corner_cut: Literal["none", "right", "left"] = "none"
    bg_replace: bool = False
    bg_color: str = "#FFFFFF"
    bg_model_id: AiBgModelId = "birefnet_lite"
    sheet_size: Literal["4x6", "10x15", "13x18", "a4"] = "4x6"
    count: Literal[4, 6, 8] = 6
    gap_mm: float = Field(default=2.0, ge=0.0, le=6.0)
    cut_lines: bool = True
    cut_style: Literal["corners", "grid"] = "corners"
    output_format: Literal["pdf", "jpg", "both"] = "pdf"
    dpi: Literal[300, 600] = 300
    include_single_digital: bool = False
    scale_x: float = Field(default=1.0, ge=0.88, le=1.12)
    scale_y: float = Field(default=1.0, ge=0.88, le=1.12)
    control_ruler: bool = False


class IdPhotoGenerateResponse(BaseModel):
    job_id: str
    title: str
    preset_label: str
    sheet_summary: str
    duration_ms: int
    output_dir: str
    primary: OutputArtifact
    outputs: List[OutputArtifact]
    zip_url: Optional[str] = None
