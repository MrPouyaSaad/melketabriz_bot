[CmdletBinding()]
param(
    [string]$ProjectRoot = "",
    [string]$OutputPath = "",
    [string]$Version = "",
    [ValidateSet("FULL_RELEASE", "FEATURE_RELEASE")][string]$Scope = "FULL_RELEASE",
    [string]$FeatureModule = ""
)

$ErrorActionPreference = "Stop"
$ProgressPreference = 'SilentlyContinue'
if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
    $scriptPath = $MyInvocation.MyCommand.Path
    if ([string]::IsNullOrWhiteSpace($scriptPath)) {
        $scriptPath = (Get-Variable -Name MyInvocation -ValueOnly).MyCommand.Path
    }
    if ([string]::IsNullOrWhiteSpace($scriptPath)) {
        $scriptPath = $PSScriptRoot
    }
    $scriptDir = Split-Path -Parent $scriptPath
    $ProjectRoot = Join-Path $scriptDir ".."
    $ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
} else {
    $ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
}
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$Version = if ([string]::IsNullOrWhiteSpace($Version)) { "advisor24-$stamp" } else { $Version }
if ($Version -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$') { throw "Invalid release version" }
if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $OutputPath = Join-Path (Split-Path -Parent $ProjectRoot) "$Version.zip"
}
$stage = Join-Path ([System.IO.Path]::GetTempPath()) "advisor24-release-$stamp"

# Feature release module definitions (must match deploy/release.py)
$featureModules = @{
    "ai_chat" = @{
        requiredFiles = @(
            "apps\web\ai_chat_app.py",
            "apps\web\ai_chat_routes.py",
            "apps\web\templates\ai_chat.html",
            "apps\web\static\css\ai-chat.css",
            "apps\web\static\js\ai-chat.js",
            "core\ai_chat_provider.py",
            "core\ai_chat_store.py",
            "core\ai_provider.py",
            "requirements-ai-chat.txt",
            "deploy\advisor24-web@.service",
            "deploy\release.py",
            "scripts\deployment_preflight.py"
        )
        requiredPackages = @("httpx", "fastapi", "pydantic", "python-dotenv")
        affectedServices = @("WEB_UNIT")
    }
}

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
    
    if ($Scope -eq "FULL_RELEASE") {
        # Full release: copy all files except excluded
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
    } elseif ($Scope -eq "FEATURE_RELEASE") {
        # Feature release: only copy required files for the module
        if (-not $FeatureModule -or -not $featureModules.ContainsKey($FeatureModule)) {
            throw "Invalid or missing FeatureModule for FEATURE_RELEASE scope"
        }
        $module = $featureModules[$FeatureModule]
        
        # Copy required files for the feature module
        foreach ($relPath in $module.requiredFiles) {
            $source = Join-Path $ProjectRoot $relPath
            if (-not (Test-Path -LiteralPath $source)) {
                throw "Feature module file not found: $relPath"
            }
            $destination = Join-Path $stage $relPath
            New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
            Copy-Item -LiteralPath $source -Destination $destination -Force
        }
        
        # Feature dependencies are additive to the actual production baseline.
        $reqSource = Join-Path $ProjectRoot "requirements-ai-chat.txt"
        if (-not (Test-Path -LiteralPath $reqSource)) {
            throw "requirements.txt not found"
        }
        $reqDest = Join-Path $stage "requirements-ai-chat.txt"
        Copy-Item -LiteralPath $reqSource -Destination $reqDest -Force
        
        # Copy deploy/release.py
        $releasePySource = Join-Path $ProjectRoot "deploy/release.py"
        if (-not (Test-Path -LiteralPath $releasePySource)) {
            throw "deploy/release.py not found"
        }
        $releasePyDest = Join-Path $stage "deploy/release.py"
        New-Item -ItemType Directory -Path (Split-Path -Parent $releasePyDest) -Force | Out-Null
        Copy-Item -LiteralPath $releasePySource -Destination $releasePyDest -Force
        
        # Copy scripts/deployment_preflight.py
        $preflightPySource = Join-Path $ProjectRoot "scripts/deployment_preflight.py"
        if (-not (Test-Path -LiteralPath $preflightPySource)) {
            throw "scripts/deployment_preflight.py not found"
        }
        $preflightPyDest = Join-Path $stage "scripts/deployment_preflight.py"
        New-Item -ItemType Directory -Path (Split-Path -Parent $preflightPyDest) -Force | Out-Null
        Copy-Item -LiteralPath $preflightPySource -Destination $preflightPyDest -Force
        
        # Copy deploy systemd templates (only web for ai_chat)
        foreach ($svc in $module.affectedServices) {
            $serviceName = $svc -replace '_UNIT$',''
            $templateName = "deploy/advisor24-$($serviceName.ToLowerInvariant())@.service"
            $templateSource = Join-Path $ProjectRoot $templateName
            if (Test-Path -LiteralPath $templateSource) {
                $templateDest = Join-Path $stage $templateName
                New-Item -ItemType Directory -Path (Split-Path -Parent $templateDest) -Force | Out-Null
                Copy-Item -LiteralPath $templateSource -Destination $templateDest -Force
            } else {
                throw "Required feature systemd template is missing: $templateName"
            }
        }
        
        # Verify required packages are in requirements.txt
        $reqContent = Get-Content -LiteralPath $reqSource -Raw
        foreach ($pkg in @('httpx')) {
            if ($reqContent -notmatch "(?im)^$pkg") {
                throw "Required feature package '$pkg' not found"
            }
        }
    }
    
    $manifest = [ordered]@{
        protocol = "advisor24-release-protocol-1"
        version = $Version
        build_utc = (Get-Date).ToUniversalTime().ToString("o")
        source = "Advisor24 local release builder"
    }
    if ($Scope -eq "FEATURE_RELEASE") {
        $manifest.scope = $Scope
        $manifest.feature_module = $FeatureModule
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
    Write-Host "Scope: $Scope"
    if ($Scope -eq "FEATURE_RELEASE") {
        Write-Host "Feature Module: $FeatureModule"
    }
    Write-Host "Excluded: .env, databases, runtime data, receipts, operational JSON, virtualenvs, caches, logs"
}
finally {
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
}
