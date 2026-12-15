# Run in a separate PowerShell window before starting the Agent stack.
param([string]$Models = 'E:\OllamaModels', [string]$Ollama = 'ollama.exe')
$ErrorActionPreference = 'Stop'
$env:OLLAMA_MODELS = $Models
$env:OLLAMA_NO_CLOUD = '1'
$env:OLLAMA_VULKAN = '1'
$env:OLLAMA_NUM_PARALLEL = '1'
$env:OLLAMA_KEEP_ALIVE = '30m'
$env:OLLAMA_CONTEXT_LENGTH = '32768'
$env:OLLAMA_FLASH_ATTENTION = '1'
$env:OLLAMA_KV_CACHE_TYPE = 'q4_0'
& $Ollama serve
