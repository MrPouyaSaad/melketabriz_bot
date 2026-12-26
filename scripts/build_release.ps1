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
$OutputPath = [System.IO.Path]::GetFullPath($OutputPath)
$checksumPath = "$OutputPath.sha256"
if (Test-Path -LiteralPath $OutputPath) { throw "Output already exists; choose a new path: $OutputPath" }
if (Test-Path -LiteralPath $checksumPath) { throw "Checksum already exists; choose a new path: $checksumPath" }
$outputDirectory = Split-Path -Parent $OutputPath
if (-not [string]::IsNullOrWhiteSpace($outputDirectory)) {
    New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null
}
$stage = Join-Path ([System.IO.Path]::GetTempPath()) "advisor24-release-$stamp-$([guid]::NewGuid().ToString('N'))"

# Feature release module definitions (must match deploy/release.py)
$featureModules = @{
    "ai_chat" = @{
        requiredFiles = @(
            "ai_chat\web\ai_chat_app.py",
            "ai_chat\web\ai_chat_routes.py",
            "ai_chat\web\pwa.py",
            "apps\web\main.py",
            "bot\share_api.py",
            "core\web_observability.py",
            "ai_chat\panels\pwa.js",
            "assets\images\web\media\ahmadi\story-frame.png",
            "assets\images\web\media\ahmadi\story-frame-fati.png",
            "ai_chat\web\static\icon-180.png",
            "ai_chat\web\static\icon-192.png",
            "ai_chat\web\static\icon-512.png",
            "ai_chat\core\story_photo\worker.py",
            "ai_chat\core\story_photo\m750.npz",
            "ai_chat\core\story_photo\m810.npz",
            "ai_chat\core\story_photo\model.npz",
            "ai_chat\web\templates\ai_chat.html",
            "ai_chat\web\static\css\ai-chat.css",
            "ai_chat\web\static\js\ai-chat.js",
            "assets\images\web\media\ahmadi\ahmadi.webp",
            "ai_chat\panels\sw.js",
            "ai_chat\core\ai_chat_provider.py",
            "ai_chat\core\ai_chat_store.py",
            "ai_chat\core\ai_chat_story_access.py",
            "ai_chat\core\ai_chat_story_links.py",
            "ai_chat\core\ai_chat_flow.py",
            "core\ai_provider.py",
            "requirements-ai-chat.txt",
            "deploy\advisor24-web@.service",
            "deploy\release.py",
            "scripts\deployment_preflight.py"
        )
        requiredPackages = @("httpx", "fastapi", "pydantic", "python-dotenv")
        affectedServices = @("WEB_UNIT")
        requirementsFile = "requirements-ai-chat.txt"
    }
    "ai_chat_crm" = @{
        requiredFiles = @(
            "ai_chat\__init__.py",
            "ai_chat\core\__init__.py",
            "ai_chat\core\ai_chat_advisors.py",
            "ai_chat\core\ai_chat_dashboard.py",
            "ai_chat\core\ai_chat_integrations.py",
            "ai_chat\core\ai_chat_manager.py",
            "ai_chat\core\ai_chat_prompt.py",
            "ai_chat\core\ai_chat_prompt_candidate.py",
            "ai_chat\core\ai_chat_provider.py",
            "ai_chat\core\ai_chat_reporting.py",
            "ai_chat\core\ai_chat_schema.py",
            "ai_chat\core\ai_chat_story_links.py",
            "ai_chat\core\ai_chat_migrations\001_crm.sql",
            "ai_chat\core\ai_chat_migrations\002_service_ownership.sql",
            "ai_chat\core\ai_chat_migrations\003_report_outbox.sql",
            "ai_chat\core\ai_chat_migrations\004_central_visit.sql",
            "ai_chat\core\ai_chat_migrations\005_central_visit_outbox.sql",
            "ai_chat\core\ai_chat_migrations\006_visit_worker_errors.sql",
            "ai_chat\core\ai_chat_migrations\007_dot_staging_visits.sql",
            "ai_chat\core\ai_chat_migrations\008_reporter_access.sql",
            "ai_chat\core\ai_chat_migrations\009_reporter_delivery_status.sql",
            "ai_chat\core\ai_chat_migrations\010_visit_report_routes.sql",
            "ai_chat\core\ai_chat_migrations\011_central_chat_contact.sql",
            "ai_chat\core\ai_chat_migrations\012_central_chat_state.sql",
            "ai_chat\core\ai_chat_migrations\013_central_visit_selection_groups.sql",
            "ai_chat\core\ai_chat_migrations\014_chat_history_title.sql",
            "ai_chat\core\ai_chat_migrations\015_chat_messages.sql",
            "ai_chat\core\ai_chat_migrations\016_chat_message_recovery.sql",
            "ai_chat\core\ai_chat_migrations\017_chat_messages_identity_fix.sql",
            "ai_chat\core\ai_chat_migrations\018_central_sale_requests.sql",
            "ai_chat\web\__init__.py",
            "ai_chat\web\ai_chat_app.py",
            "ai_chat\web\ai_chat_management.py",
            "ai_chat\web\templates\ai_chat_dashboard.html",
            "ai_chat\web\templates\ai_chat_management.html",
            "ai_chat\web\static\fonts\OFL.txt",
            "ai_chat\web\static\fonts\Vazirmatn.woff2",
            "ai_chat\web\static\js\html2canvas.min.js",
            "ai_chat\web\ai_chat_crm_auth_app.py",
            "ai_chat\web\ai_chat_tour_routes.py",
            "ai_chat\core\tour_jobs.py",
            "ai_chat\core\tour_stitch.py",
            "ai_chat\web\ai_chat_routes.py",
            "ai_chat\web\pwa.py",
            "ai_chat\panels\pwa.js",
            "assets\images\web\media\ahmadi\story-frame.png",
            "assets\images\web\media\ahmadi\story-frame-fati.png",
            "ai_chat\web\static\icon-180.png",
            "ai_chat\web\static\icon-192.png",
            "ai_chat\web\static\icon-512.png",
            "ai_chat\core\story_photo\worker.py",
            "ai_chat\core\story_photo\m750.npz",
            "ai_chat\core\story_photo\m810.npz",
            "ai_chat\core\story_photo\model.npz",
            "ai_chat\web\templates\campaign_public.html",
            "ai_chat\web\static\css\campaign-public.css",
            "ai_chat\web\static\js\campaign-public.js",
            "ai_chat\panels\campaigns\campaigns.css",
            "ai_chat\panels\campaigns\campaigns.js",
            "ai_chat\panels\advisor\activate.html",
            "assets\images\panels\advisor\icons\apple-touch-icon.png",
            "assets\images\panels\advisor\icons\favicon-32.png",
            "assets\images\panels\advisor\icons\icon-192.png",
            "assets\images\panels\advisor\icons\icon-512.png",
            "assets\images\panels\advisor\icons\icon-maskable-512.png",
            "assets\images\panels\advisor\logo.png",
            "ai_chat\panels\advisor\manifest.webmanifest",
            "ai_chat\panels\advisor\panel.css",
            "ai_chat\panels\advisor\panel.html",
            "ai_chat\panels\advisor\panel.js",
            "ai_chat\panels\fonts\YekanBakhFaNum-Bold.woff2",
            "ai_chat\panels\fonts\YekanBakhFaNum-ExtraBold.woff2",
            "ai_chat\panels\fonts\YekanBakhFaNum-Regular.woff2",
            "ai_chat\panels\fonts\YekanBakhFaNum-SemiBold.woff2",
            "ai_chat\panels\login.css",
            "ai_chat\panels\panel-feedback.css",
            "ai_chat\panels\panel-feedback.js",
            "ai_chat\panels\panel-base.css",
            "ai_chat\panels\panel-theme.css",
            "ai_chat\panels\lucide-icons.js",
            "ai_chat\panels\manager\SuperDesign-AI-Chat-CRM-reference.html",
            "ai_chat\panels\manager\advisors.html",
            "assets\images\panels\manager\icons\apple-touch-icon.png",
            "assets\images\panels\manager\icons\favicon-32.png",
            "assets\images\panels\manager\icons\icon-192.png",
            "assets\images\panels\manager\icons\icon-512.png",
            "assets\images\panels\manager\icons\icon-maskable-512.png",
            "assets\images\panels\manager\logo.png",
            "ai_chat\panels\manager\manifest.webmanifest",
            "ai_chat\panels\manager\panel.css",
            "ai_chat\panels\manager\panel.html",
            "ai_chat\panels\manager\panel.js",
            "ai_chat\panels\campaigns\campaigns.css",
            "ai_chat\panels\campaigns\campaigns.js",
            "assets\images\panels\superadmin\icons\apple-touch-icon.png",
            "assets\images\panels\superadmin\icons\favicon-32.png",
            "assets\images\panels\superadmin\icons\icon-192.png",
            "assets\images\panels\superadmin\icons\icon-512.png",
            "assets\images\panels\superadmin\icons\icon-maskable-512.png",
            "assets\images\panels\superadmin\logo.png",
            "ai_chat\panels\superadmin\manifest.webmanifest",
            "ai_chat\panels\superadmin\panel.css",
            "ai_chat\panels\superadmin\panel.html",
            "ai_chat\panels\superadmin\panel.js",
            "ai_chat\panels\campaigns\campaigns.css",
            "ai_chat\panels\campaigns\campaigns.js",
            "ai_chat\panels\sw.js",
            "apps\web\main.py",
            "apps\web\static\css\bot-pages.css",
            "apps\web\static\js\bot-pages.js",
            "apps\web\templates\admin_reporter.html",
            "apps\web\static\js\reporter-admin.js",
            "apps\web\static\js\reporter-recipients.js",
            "apps\web\static\css\reporter-recipients.css",
            "apps\web\static\fonts\YekanBakhFaNum-Bold.woff2",
            "apps\web\static\fonts\YekanBakhFaNum-Regular.woff2",
            "apps\web\static\fonts\YekanBakhFaNum-SemiBold.woff2",
            "core\reporter.py",
            "core\reporter_control.py",
            "reporter_worker.py",
            "deploy\migrations\20261216_0001_reporter_control.sql",
            "deploy\migrations\20261216_0002_ai_chat_crm_campaigns.sql",
            "deploy\migrations\20261216_0004_ai_chat_story_access.sql",
            "deploy\migrations\20261219_0001_ai_chat_crm_tours.sql",
            "deploy\migrations\20261223_0001_ai_chat_crm_campaign_menu.sql",
            "deploy\advisor24-web@.service",
            "deploy\advisor24-reporter@.service",
            "ai_chat\core\ai_chat_crm_auth.py",
            "ai_chat\core\ai_chat_crm_accounts.py",
            "ai_chat\core\ai_chat_crm_authorization.py",
            "ai_chat\core\ai_chat_crm_keycloak_admin.py",
            "ai_chat\core\ai_chat_crm_superadmin.py",
            "ai_chat\core\ai_chat_crm_advisors.py",
            "ai_chat\core\ai_chat_crm_advisor_work.py",
            "ai_chat\core\ai_chat_crm_tours.py",
            "ai_chat\core\ai_chat_crm_advisor_view.py",
            "ai_chat\core\ai_chat_crm_manager_view.py",
            "ai_chat\core\ai_chat_crm_superadmin_users.py",
            "ai_chat\core\ai_chat_crm_data.py",
            "ai_chat\core\ai_chat_crm_campaigns.py",
            "core\search_link_cache.py",
            "core\search_link_refresh.py",
            "ai_chat\core\ai_chat_crm_reporter.py",
            "ai_chat\core\ai_chat_story_access.py",
            "ai_chat\core\ai_chat_crm_bale.py",
            "ai_chat\core\ai_chat_crm_bale_link.py",
            "ai_chat\core\ai_chat_crm.py",
            "ai_chat\core\ai_chat_store.py",
            "ai_chat\core\ai_chat_flow.py",
            "core\central_customer.py",
            "ai_chat\web\templates\ai_chat.html",
            "ai_chat\web\static\css\ai-chat.css",
            "ai_chat\web\static\js\ai-chat.js",
            "assets\images\web\media\atlas\01-apartment.webp",
            "assets\images\web\media\atlas\02-villa-courtyard.webp",
            "assets\images\web\media\atlas\03-shop.webp",
            "assets\images\web\media\atlas\04-golden-listings.webp",
            "assets\images\web\media\atlas\05-tabriz-header.webp",
            "assets\images\web\media\atlas\06-budget-card-motif.webp",
            "ai_chat\core\ai_chat_reporter_access.py",
            "core\security.py",
            "core\db.py",
            "core\models.py",
            "core\app_logging.py",
            "ai_chat_reporter_worker.py",
            "bot\reporter_handler.py",
            "deploy\run_ai_chat_crm_panel.py",
            "deploy\advisor24-ai-chat-crm@.service",
            "deploy\advisor24-ai-chat-reporter@.service",
            "deploy\advisor24-ai-chat-visit@.service",
            "ai_chat\core\ai_chat_visit_worker.py",
            "core\central_visit_worker.py",
            "core\org_reporting.py",
            "deploy\release.py",
            "scripts\deployment_preflight.py",
            "requirements-ai-chat.txt",
            "deploy\keycloak\advisor24-ai-chat-crm-realm.json"
        )
        requiredPackages = @("fastapi", "uvicorn[standard]", "sqlalchemy", "cryptography", "requests", "argon2-cffi", "baleRobot")
        affectedServices = @("CRM_MANAGER_UNIT", "CRM_ADVISOR_UNIT", "CRM_SUPERADMIN_UNIT", "AI_CHAT_REPORTER_UNIT", "AI_CHAT_VISIT_UNIT", "WEB_UNIT", "REPORTER_UNIT")
        requirementsFile = "requirements-ai-chat.txt"
    }
    "search_pagination" = @{
        requiredFiles = @(
            "bot\api_client.py",
            "bot\areas.py",
            "bot\flows\search.py",
            "bot\share_links.py",
            "core\property_selection.py",
            "core\search_link_cache.py",
            "core\search_link_refresh.py",
            "deploy\advisor24-worker@.service",
            "deploy\advisor24-link-refresh.service",
            "deploy\advisor24-link-refresh.timer",
            "deploy\release.py",
            "scripts\deployment_preflight.py"
        )
        requiredPackages = @()
        affectedServices = @("WORKER_UNIT")
    }
}

$excludedDirectories = @(
    ".git", ".venv", ".vscode", ".ui-work", ".freebuff", ".ssh", ".gnupg", ".aws", "__pycache__", "runtime_data", "private_receipts",
    "private_media", "downloaded_images", "images", "build", "dist", ".pytest_cache",
    "private_catalogs", "private_backups", "stories", "shared", "cache", "locks", "logs", "artifacts",
    "credentials", "secrets"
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
        $segment -match '(?i)^backup(?:[-_].*)?$' -or
        $segment -match '(?i)^\.secrets?$') {
        return $true
    }
}
    if ($excludedFiles -contains $File.Name) { return $true }
    if ($File.Name -match '(?i)^\.env(?:\..*)?$' -or
        $File.Name -match '(?i)\.(?:pem|key|p8|p12|pfx|jks|keystore)$') { return $true }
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
        
        foreach ($required in @(
            "requirements.txt", "web_server.py", "worker.py", "reporter_worker.py", "ai_chat_reporter_worker.py",
            "deploy\advisor24-web@.service", "deploy\advisor24-worker@.service",
            "deploy\advisor24-reporter@.service", "deploy\advisor24-ai-chat-reporter@.service", "deploy\release.py", "deploy\migrate.py",
            "deploy\advisor24-ai-chat-visit@.service",
            "deploy\rollback-release.sh", "deploy\STAGING_RELEASE.md", "deploy\staging.env.example",
            "deploy\staging-migrate.env.example", "deploy\staging-bootstrap.env.example",
            "deploy\staging-pg-service.conf.example", "scripts\staging_smoke.py",
            "scripts\bootstrap_staging_postgres.py", "scripts\grant_staging_app_access.py",
            "scripts\staging_postgres_rehearsal.py",
            "deploy\org-sandbox\advisor24-staging-web.service.example",
            "deploy\org-sandbox\advisor24-ceo-autonomy.service.example",
            "deploy\org-sandbox\central-visit-worker.service.example",
            "deploy\org-sandbox\reporter-worker.service.example",
            "deploy\migrations\20261204_0001_org_core.sql", "deploy\migrations\20261206_0002_ai_chat_reporter.sql",
            "ai_chat\core\ai_chat_migrations\010_visit_report_routes.sql", "ai_chat\core\ai_chat_migrations\012_central_chat_state.sql",
            "ai_chat\core\ai_chat_migrations\013_central_visit_selection_groups.sql"
        )) {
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
        $reqSource = $null
        if ($module.requirementsFile) {
            $reqSource = Join-Path $ProjectRoot $module.requirementsFile
            if (-not (Test-Path -LiteralPath $reqSource)) {
                throw "Feature requirements file not found: $($module.requirementsFile)"
            }
            $reqDest = Join-Path $stage $module.requirementsFile
            New-Item -ItemType Directory -Path (Split-Path -Parent $reqDest) -Force | Out-Null
            Copy-Item -LiteralPath $reqSource -Destination $reqDest -Force
        }
        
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
        $templateNames = @()
        foreach ($svc in $module.affectedServices) {
            if ($svc -like 'CRM_*_UNIT') { if ($templateNames -notcontains 'ai-chat-crm') { $templateNames += 'ai-chat-crm' } }
            elseif ($svc -eq 'AI_CHAT_REPORTER_UNIT' -and $templateNames -notcontains 'ai-chat-reporter') { $templateNames += 'ai-chat-reporter' }
            elseif ($svc -eq 'AI_CHAT_VISIT_UNIT' -and $templateNames -notcontains 'ai-chat-visit') { $templateNames += 'ai-chat-visit' }
            else {
                $serviceName = $svc -replace '_UNIT$',''
                $derived = "deploy/advisor24-$($serviceName.ToLowerInvariant())@.service"
                if ($templateNames -notcontains $derived) { $templateNames += $derived }
            }
        }
        foreach ($templateName in $templateNames) {
            if ($templateName -notlike 'deploy/*') { $templateName = "deploy/advisor24-$templateName@.service" }
            $templateSource = Join-Path $ProjectRoot $templateName
            if (Test-Path -LiteralPath $templateSource) {
                $templateDest = Join-Path $stage $templateName
                New-Item -ItemType Directory -Path (Split-Path -Parent $templateDest) -Force | Out-Null
                Copy-Item -LiteralPath $templateSource -Destination $templateDest -Force
            } else {
                throw "Required feature systemd template is missing: $templateName"
            }
        }
        # Verify declared feature packages in the module's additive requirements.
        if ($module.requiredPackages.Count -gt 0) {
            $reqContent = Get-Content -LiteralPath (Join-Path $ProjectRoot "requirements.txt") -Raw
            if ($reqSource) { $reqContent += "`n" + (Get-Content -LiteralPath $reqSource -Raw) }
            foreach ($pkg in $module.requiredPackages) {
                if ($reqContent -notmatch "(?im)^$([regex]::Escape($pkg))([<=>!~;\s]|$)") {
                    throw "Required feature package '$pkg' not found"
                }
            }
        }
    }
    
    $buildUtc = "unspecified"
    if (-not [string]::IsNullOrWhiteSpace($env:SOURCE_DATE_EPOCH)) {
        $sourceEpoch = 0L
        if (-not [long]::TryParse($env:SOURCE_DATE_EPOCH, [ref]$sourceEpoch)) {
            throw "SOURCE_DATE_EPOCH must be an integer Unix timestamp"
        }
        $buildUtc = [DateTimeOffset]::FromUnixTimeSeconds($sourceEpoch).ToUniversalTime().ToString("o")
    }
    $manifest = [ordered]@{
        protocol = "advisor24-release-protocol-1"
        version = $Version
        build_utc = $buildUtc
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

    Add-Type -AssemblyName System.IO.Compression
    $outputCreated = $false
    $checksumCreated = $false
    $outputStream = $null
    $bundle = $null
    $checksumStream = $null
    try {
        $outputStream = [System.IO.File]::Open(
            $OutputPath, [System.IO.FileMode]::CreateNew,
            [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        $outputCreated = $true
        $bundle = [System.IO.Compression.ZipArchive]::new(
            $outputStream, [System.IO.Compression.ZipArchiveMode]::Create, $false)
        $fixedTimestamp = [DateTimeOffset]::new(2000, 1, 1, 0, 0, 0, [TimeSpan]::Zero)
        $files = @(Get-ChildItem -LiteralPath $stage -Recurse -File -Force |
            Sort-Object -Property { $_.FullName.ToUpperInvariant() }, FullName)
        foreach ($file in $files) {
            $entryName = $file.FullName.Substring($stage.Length).TrimStart('\', '/').Replace('\', '/')
            $entry = $bundle.CreateEntry($entryName, [System.IO.Compression.CompressionLevel]::Optimal)
            $entry.LastWriteTime = $fixedTimestamp
            $inputStream = [System.IO.File]::OpenRead($file.FullName)
            $entryStream = $entry.Open()
            try { $inputStream.CopyTo($entryStream) }
            finally {
                $entryStream.Dispose()
                $inputStream.Dispose()
            }
        }
        $bundle.Dispose()
        $bundle = $null
        $outputStream.Dispose()
        $outputStream = $null

        $sha = [System.Security.Cryptography.SHA256]::Create()
        $stream = [System.IO.File]::OpenRead($OutputPath)
        try {
            $digest = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace("-", "").ToLowerInvariant()
        } finally {
            $stream.Dispose()
            $sha.Dispose()
        }
        $checksumStream = [System.IO.File]::Open(
            $checksumPath, [System.IO.FileMode]::CreateNew,
            [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        $checksumCreated = $true
        try {
            $checksumBytes = [System.Text.UTF8Encoding]::new($false).GetBytes($digest + [Environment]::NewLine)
            $checksumStream.Write($checksumBytes, 0, $checksumBytes.Length)
            $checksumStream.Flush()
        }
        finally { $checksumStream.Dispose() }
        $checksumStream = $null
    }
    catch {
        if ($checksumStream) { $checksumStream.Dispose() }
        if ($bundle) { $bundle.Dispose() }
        if ($outputStream) { $outputStream.Dispose() }
        if ($outputCreated -and (Test-Path -LiteralPath $OutputPath)) {
            Remove-Item -LiteralPath $OutputPath -Force
        }
        if ($checksumCreated -and (Test-Path -LiteralPath $checksumPath)) {
            Remove-Item -LiteralPath $checksumPath -Force
        }
        throw
    }
    $size = (Get-Item -LiteralPath $OutputPath).Length
    Write-Host "Release created: $OutputPath"
    Write-Host ("Size: {0:N0} bytes" -f $size)
    Write-Host "SHA-256: $digest"
    Write-Host "Checksum: $checksumPath"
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
