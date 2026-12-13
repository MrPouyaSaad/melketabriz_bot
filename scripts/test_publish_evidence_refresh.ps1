$ErrorActionPreference = 'Stop'
$tokens = $null; $errors = $null
$source = Join-Path $PSScriptRoot 'publish.ps1'
$ast = [System.Management.Automation.Language.Parser]::ParseFile($source, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'publish syntax failed' }
$names = @('BashQuote', 'Convert-RemoteJson', 'Update-RemoteAutomatedEvidence', 'Get-RemoteEvidencePlan')
foreach ($node in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
    if ($node.Name -in $names) { Invoke-Expression $node.Extent.Text }
}
function TryApply-StructuredHumanEvidence { return $false }
$script:requests = @()
$script:refreshFails = $false
$script:stillBlocked = $false
function Invoke-SshCapture($Port, $Remote, $Command) {
    $script:requests += $Command
    if ($Command -like 'python3 -B -c *') {
        if ($script:refreshFails) { return [pscustomobject]@{ExitCode=1; StdOut=@(); StdErr=@('refresh refused')} }
        return [pscustomobject]@{ExitCode=0; StdOut=@('{}'); StdErr=@()}
    }
    $blocked = $script:requests.Count -eq 1 -or $script:stillBlocked
    $status = if ($blocked) { 'BLOCK' } else { 'PASS' }
    $report = @{ready=$false; checks=@(@{check='automated_evidence'; status=$status}, @{check='bale_csp_verified'; status='BLOCK'})}
    return [pscustomobject]@{ExitCode=1; StdOut=@(($report | ConvertTo-Json -Depth 5 -Compress)); StdErr=@()}
}
$report = Get-RemoteEvidencePlan 'host' 22 '/installed/release.py' '/release.conf' 'FULL_RELEASE' '' -RefreshIfStale
if ($script:requests.Count -ne 3 -or $report.ready -or $report.checks[1].status -ne 'BLOCK') { throw 'Refresh must retain human blocker and recheck all gates' }
if ($script:requests[1] -notmatch 'bytes\(\[([0-9,]+)\]\)') { throw 'Encoded Python command missing' }
$decoded = [System.Text.Encoding]::UTF8.GetString([byte[]]($Matches[1] -split ','))
if ($decoded -notmatch 'controller.refresh_automated_evidence' -or $decoded -match 'attest.human') { throw 'Only official automatic refresh allowed' }
$script:requests = @(); $script:refreshFails = $true
try { Get-RemoteEvidencePlan 'host' 22 '/tool' '/conf' 'FULL_RELEASE' '' -RefreshIfStale; throw 'Failure accepted' }
catch { if ($_ -notmatch 'refresh failed') { throw } }
if ($script:requests.Count -ne 2) { throw 'Must stop on refresh failure' }
$script:requests = @(); $script:refreshFails = $false; $script:stillBlocked = $true
$report = Get-RemoteEvidencePlan 'host' 22 '/tool' '/conf' 'FULL_RELEASE' '' -RefreshIfStale
if ($script:requests.Count -ne 3 -or $report.checks[0].status -ne 'BLOCK') { throw 'Must not retry or mask unresolved automatic blockers' }
Write-Output 'PUBLISH_EVIDENCE_REFRESH: PASS (recheck, human blockers, refresh failure, bounded retries)'
