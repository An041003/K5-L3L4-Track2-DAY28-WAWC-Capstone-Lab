# Run from the repo root; install Ollama or pass its portable executable.
param(
    [string]$Models = (Join-Path (Split-Path $PSScriptRoot -Parent) '.work/ollama-models'),
    [string]$Ollama = 'ollama.exe',
    [switch]$Vulkan
)
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $Models | Out-Null
# Resolve Windows junctions before Ollama builds its manifest paths.
$resolvedModels = & python -c "from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve())" $Models
if ($LASTEXITCODE) { throw 'Cannot resolve model directory with Python.' }
$env:OLLAMA_MODELS = $resolvedModels.Trim()
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_NO_CLOUD = '1'
if ($Vulkan) { $env:OLLAMA_VULKAN = '1' }
$env:OLLAMA_NUM_PARALLEL = '1'
$env:OLLAMA_KEEP_ALIVE = '30m'
$env:OLLAMA_CONTEXT_LENGTH = '32768'
$env:OLLAMA_FLASH_ATTENTION = '1'
$env:OLLAMA_KV_CACHE_TYPE = 'q4_0'
& $Ollama serve
if ($LASTEXITCODE) { throw 'Ollama server exited unsuccessfully.' }
