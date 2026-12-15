# Run from the repository root with the isolated Agent Postgres running.
$ErrorActionPreference = 'Stop'
$env:PRISMA_USE_GLOBAL_NODE = 'true'
$python = '.work/litevenv/Scripts/python.exe'
if (-not (Test-Path $python)) {
    uv venv .work/litevenv --python 3.12
    if ($LASTEXITCODE) { throw 'Could not create gateway environment' }
}
uv pip install --python $python -r services/litellm/requirements-local.txt
if ($LASTEXITCODE) { throw 'Could not install LiteLLM' }
$env:Path = "$PWD/.work/litevenv/Scripts;$env:Path"
$schema = (Get-Content -Raw .work/litevenv/Lib/site-packages/litellm_proxy_extras/schema.prisma) -replace '(?m)^  binaryTargets = .*','  binaryTargets = ["native"]'
[System.IO.File]::WriteAllText("$PWD/.work/native.prisma", $schema, [System.Text.UTF8Encoding]::new($false))
$pw = (Get-Content .work/agent.env | Where-Object { $_.StartsWith('LITELLM_DB_PASSWORD=') }).Split('=')[1]
$previous = $env:DATABASE_URL
try {
    $env:DATABASE_URL = "postgresql://litellm:${pw}@127.0.0.1:25432/litellm"
    & $python -m prisma db push --schema .work/native.prisma
    if ($LASTEXITCODE) { throw 'Could not prepare LiteLLM database' }
} finally {
    $env:DATABASE_URL = $previous
}
