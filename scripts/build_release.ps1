[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$OutputPath = "",
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"
$ProgressPreference = 'SilentlyContinue'
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$Version = if ([string]::IsNullOrWhiteSpace($Version)) { "advisor24-$stamp" } else { $Version }
if ($Version -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$') { throw "Invalid release version" }
if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $OutputPath = Join-Path (Split-Path -Parent $ProjectRoot) "advisor24-release-$stamp.zip"
}
$stage = Join-Path ([System.IO.Path]::GetTempPath()) "advisor24-release-$stamp"

$excludedDirectories = @(
    ".git", ".venv", ".vscode", ".ui-work", "__pycache__", "runtime_data", "private_receipts",
    "private_media", "downloaded_images", "images", "build", "dist", ".pytest_cache",
    "private_catalogs", "private_backups", "stories", "shared", "cache", "locks", "logs", "artifacts"
)
$excludedFiles = @(
    ".env", "platform.local.db", "config.json", "users.jsonl", "messages.jsonl",
    "leads.jsonl", "share_cache.json", "property_image_cache.json", "runtime.worker.lock",
    "publish.config.psd1",
    "bot.lock",
    "miniapp-auth-release-readiness.md"
)

function Test-ExcludedFile {
    param([System.IO.FileInfo]$File, [string]$RelativePath)
    $segments = $RelativePath -split '[\\/]'
    foreach ($segment in $segments) {
    if ($excludedDirectories -contains $segment -or
        $segment -match '(?i)^backup(?:[-_].*)?$') {
        return $true
    }
}
    if ($excludedFiles -contains $File.Name) { return $true }
    if ($File.Name -like "*.log" -or $File.Name -like "*.bak" -or $File.Name -match '(?i)\.(db|sqlite|sqlite3)(\..*)?$') { return $true }
    if ($File.Name -like "advisor24-*.zip" -or $File.Name -like "advisor24-*.zip.sha256") { return $true }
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

    foreach ($required in @("requirements.txt", "web_server.py", "worker.py", "reporter_worker.py", "deploy\advisor24-web@.service", "deploy\advisor24-worker@.service", "deploy\advisor24-reporter@.service", "deploy\release.py", "deploy\migrate.py", "deploy\rollback-release.sh")) {
        if (-not (Test-Path -LiteralPath (Join-Path $stage $required))) {
            throw "Required release file is missing: $required"
        }
    }

    $manifest = [ordered]@{
        protocol = "advisor24-release-protocol-1"
        version = $Version
        build_utc = (Get-Date).ToUniversalTime().ToString("o")
        source = "Advisor24 local release builder"
    }
    $manifestJson = $manifest | ConvertTo-Json -Depth 4
    $manifestPath = Join-Path $stage "release-manifest.json"
    $utf8NoBom = [System.Text.UTF8Encoding]::new($false)
    [System.IO.File]::WriteAllText($manifestPath, $manifestJson + [Environment]::NewLine, $utf8NoBom)

    if (Test-Path -LiteralPath $OutputPath) {
        Remove-Item -LiteralPath $OutputPath -Force
    }
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $bundle = [System.IO.Compression.ZipFile]::Open($OutputPath, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($file in (Get-ChildItem -LiteralPath $stage -Recurse -File -Force)) {
            $entryName = $file.FullName.Substring($stage.Length).TrimStart('\', '/').Replace('\', '/')
            [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $bundle, $file.FullName, $entryName, [System.IO.Compression.CompressionLevel]::Optimal)
        }
    }
    finally { $bundle.Dispose() }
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
