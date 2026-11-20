[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$OutputPath = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $OutputPath = Join-Path (Split-Path -Parent $ProjectRoot) "advisor24-release-$stamp.zip"
}
$stage = Join-Path ([System.IO.Path]::GetTempPath()) "advisor24-release-$stamp"

$excludedDirectories = @(
    ".git", ".venv", ".vscode", "__pycache__", "runtime_data", "private_receipts",
    "private_media", "downloaded_images", "images", "build", "dist", ".pytest_cache"
)
$excludedFiles = @(
    ".env", "platform.local.db", "config.json", "users.jsonl", "messages.jsonl",
    "leads.jsonl", "share_cache.json", "property_image_cache.json", "runtime.worker.lock",
    "bot.lock"
)

function Test-ExcludedFile {
    param([System.IO.FileInfo]$File, [string]$RelativePath)
    $segments = $RelativePath -split '[\\/]'
    foreach ($segment in $segments) {
        if ($excludedDirectories -contains $segment) { return $true }
    }
    if ($excludedFiles -contains $File.Name) { return $true }
    if ($File.Name -like "*.db" -or $File.Name -like "*.log") { return $true }
    return $false
}

try {
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    $files = Get-ChildItem -LiteralPath $ProjectRoot -Recurse -File -Force
    foreach ($file in $files) {
        $relative = $file.FullName.Substring($ProjectRoot.Length).TrimStart('\', '/')
        if (Test-ExcludedFile -File $file -RelativePath $relative) { continue }
        $destination = Join-Path $stage $relative
        New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
        Copy-Item -LiteralPath $file.FullName -Destination $destination -Force
    }

    foreach ($required in @("requirements.txt", "web_server.py", "worker.py", "reporter_worker.py", "deploy\advisor24-reporter.service", "deploy\deploy.sh", "deploy\rollback.sh")) {
        if (-not (Test-Path -LiteralPath (Join-Path $stage $required))) {
            throw "Required release file is missing: $required"
        }
    }

    if (Test-Path -LiteralPath $OutputPath) {
        Remove-Item -LiteralPath $OutputPath -Force
    }
    Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $OutputPath -CompressionLevel Optimal
    $size = (Get-Item -LiteralPath $OutputPath).Length
    Write-Host "Release created: $OutputPath"
    Write-Host ("Size: {0:N0} bytes" -f $size)
    Write-Host "Excluded: .env, databases, runtime data, receipts, operational JSON, virtualenvs, caches, logs"
}
finally {
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
}
