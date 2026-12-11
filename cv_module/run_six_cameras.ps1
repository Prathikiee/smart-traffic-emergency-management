param(
    [string]$BackendUrl = "http://127.0.0.1:8000",
    [string]$Weights = "cv_module/models/yolo11n.pt",
    [int]$SampleEvery = 3,
    [int]$VideoFrameEvery = 2,
    [int]$JpegQuality = 80,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$argsList = @(
    "-m", "cv_module.src.multi_runner",
    "--backend-url", $BackendUrl,
    "--weights", $Weights,
    "--sample-every", $SampleEvery,
    "--video-frame-every", $VideoFrameEvery,
    "--jpeg-quality", $JpegQuality
)

if ($DryRun) {
    $argsList += "--dry-run"
}

Write-Host "Starting 6-camera CV pipeline (INT-01 .. INT-06) -> $BackendUrl"
python @argsList
