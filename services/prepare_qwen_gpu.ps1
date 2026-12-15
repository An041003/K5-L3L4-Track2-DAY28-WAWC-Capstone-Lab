# Optional local profile for a GPU with enough memory. Shares the base weights.
param(
    [string]$Ollama = 'ollama.exe',
    [string]$BaseModel = 'qwen3:4b-instruct-2507-q4_K_M',
    [string]$Profile = 'day28-qwen3:4b-instruct-gpu',
    [int]$GpuLayers = 99,
    [switch]$Warmup
)
$ErrorActionPreference = 'Stop'
& $Ollama show $BaseModel | Out-Null
if ($LASTEXITCODE) { throw 'Pull the base Qwen model first.' }
New-Item -ItemType Directory -Force .work | Out-Null
$definition = @"
FROM $BaseModel
PARAMETER num_ctx 32768
PARAMETER num_gpu $GpuLayers
"@
$path = Join-Path (Get-Location) '.work/QwenGpu.Modelfile'
[IO.File]::WriteAllText($path, $definition)
& $Ollama create $Profile -f $path
if ($LASTEXITCODE) { throw 'Could not prepare the GPU profile.' }
Write-Output "Created $Profile. Benchmark before using it on a different GPU."
if ($Warmup) {
    $body = @{ model = $Profile; prompt = ''; stream = $false; keep_alive = '30m' } | ConvertTo-Json
    $result = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/generate' -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 120
    Write-Output ("Model preloaded in {0:N2} seconds." -f ($result.load_duration / 1e9))
}
